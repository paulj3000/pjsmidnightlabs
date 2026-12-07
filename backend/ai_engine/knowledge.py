"""Project knowledge base (v0.6): owner-added documents with keyword retrieval.

Storage (platform table only; no S3, no vector index — see docs/ai/context-and-knowledge.md for the extension point):

``pk = ACCT#<account_id>#AIKB#<project_id>``, ``sk = DOC#<doc_id>``: title, kind, content (secret-masked at ingest,
max 48 KB), source reference (upload | github repo/path/commit SHA), version, content hash, keyword index (``terms``,
the 200 most frequent keywords, rebuilt on every change = reindexing), status (active | archived), optional
``expires_at`` (retention), audit fields. At most 200 documents per project.

Retrieval scores documents by keyword overlap with the query (title matches weigh more), loads at most 5, and returns
bounded excerpts. Every document is untrusted reference material: it is delivered to models inside data blocks and
can never change instructions or permissions.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from shared import db
from shared.errors import bad_request, conflict, not_found, validation_error
from shared.ids import is_ulid, ulid
from shared.pagination import decode_cursor, encode_cursor
from shared.timeutil import now, now_iso

MAX_CONTENT = 48 * 1024
MAX_TITLE = 200
MAX_DOCS = 200
MAX_TERMS = 200
EXCERPT = 1500
KINDS = (
    "readme",
    "architecture",
    "adr",
    "requirements",
    "standards",
    "api",
    "qa",
    "runbook",
    "deployment",
    "conventions",
    "ai_instructions",
    "other",
)
DOC_ID_RE = re.compile(r"^kdoc_[0-9a-z]{26}$")
PROJECT_RE = re.compile(r"^prj_[0-9a-z]{26}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
WORD_RE = re.compile(r"[a-z0-9][a-z0-9_\-]{2,40}")
STOPWORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "will",
        "not",
        "but",
        "you",
        "your",
        "have",
        "has",
        "had",
        "can",
        "all",
        "any",
        "our",
        "its",
        "into",
        "use",
        "used",
        "using",
        "should",
        "must",
        "may",
        "also",
        "when",
        "then",
        "than",
        "there",
        "their",
        "them",
        "they",
        "which",
        "what",
        "who",
        "how",
        "why",
        "where",
        "each",
        "per",
        "via",
        "one",
        "two",
        "more",
        "most",
        "other",
        "such",
        "only",
        "over",
        "under",
        "about",
        "after",
        "before",
        "been",
        "being",
    ]
)
SUMMARY_FIELDS = ("doc_id", "title", "kind", "status", "version", "source", "content_hash", "size", "updated_at")
SUMMARY_FIELDS += ("updated_by", "created_at", "created_by", "expires_at")


def partition(account_id: str, project_id: str) -> str:
    return f"ACCT#{account_id}#AIKB#{project_id}"


def _project(account_id: str, project_id: str) -> None:
    if not isinstance(project_id, str) or not PROJECT_RE.match(project_id):
        raise not_found("Project not found.")
    from projects.service import get_project

    get_project(account_id, project_id)  # 404 for unknown and foreign projects alike


def terms(text: str) -> list[str]:
    counts = Counter(w for w in WORD_RE.findall(text.lower()) if w not in STOPWORDS and not w.isdigit())
    return [w for w, _ in counts.most_common(MAX_TERMS)]


def _redact(text: str) -> str:
    from execution.redaction import redact_text

    return redact_text(text)


def _source(value: Any, issues: list) -> dict[str, Any]:
    if value is None:
        return {"type": "upload"}
    if not isinstance(value, dict) or set(value) - {"type", "repository", "path", "commit_sha", "url"}:
        issues.append({"field": "source", "message": "fields: type, repository, path, commit_sha, url"})
        return {}
    kind = value.get("type", "upload")
    if kind not in ("upload", "github"):
        issues.append({"field": "source.type", "message": "upload or github"})
    out: dict[str, Any] = {"type": kind}
    for key, limit in (("repository", 200), ("path", 500), ("url", 500)):
        if value.get(key) is not None:
            if not isinstance(value[key], str) or len(value[key]) > limit:
                issues.append({"field": f"source.{key}", "message": f"text up to {limit} characters"})
            else:
                out[key] = value[key]
    if out.get("url") and not str(out["url"]).startswith("https://"):
        issues.append({"field": "source.url", "message": "must be an https URL (shown as plain text, never fetched)"})
    sha = value.get("commit_sha")
    if sha is not None:
        if not isinstance(sha, str) or not SHA_RE.match(sha):
            issues.append({"field": "source.commit_sha", "message": "7-40 lower-case hex characters"})
        else:
            out["commit_sha"] = sha
    return out


def _validate(payload: Any, *, creating: bool) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise bad_request("The request body must be a JSON object.")
    allowed = {"title", "kind", "content", "source", "status", "retention_days", "version"}
    issues: list[dict[str, str]] = [
        {"field": str(k)[:64], "message": "unknown field"} for k in payload if k not in allowed
    ]
    out: dict[str, Any] = {}
    if creating or "title" in payload:
        title = payload.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
            issues.append({"field": "title", "message": f"required, up to {MAX_TITLE} characters"})
        else:
            out["title"] = title.strip()
    if creating or "kind" in payload:
        kind = payload.get("kind", "other")
        if kind not in KINDS:
            issues.append({"field": "kind", "message": f"one of {', '.join(KINDS)}"})
        out["kind"] = kind
    if creating or "content" in payload:
        content = payload.get("content")
        if not isinstance(content, str) or not content.strip():
            issues.append({"field": "content", "message": "required text"})
        elif len(content.encode("utf-8")) > MAX_CONTENT:
            issues.append({"field": "content", "message": f"at most {MAX_CONTENT // 1024} KB (split larger documents)"})
        else:
            out["content"] = content.replace("\x00", "")
    if "source" in payload or creating:
        out["source"] = _source(payload.get("source"), issues)
    if "status" in payload:
        if payload["status"] not in ("active", "archived"):
            issues.append({"field": "status", "message": "active or archived"})
        out["status"] = payload["status"]
    if "retention_days" in payload:
        days = payload["retention_days"]
        if days is not None and (not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650):
            issues.append({"field": "retention_days", "message": "null or 1..3650"})
        out["retention_days"] = days
    if issues:
        raise validation_error(issues)
    return out


def _summary(item: dict[str, Any]) -> dict[str, Any]:
    out = {k: item.get(k) for k in SUMMARY_FIELDS if item.get(k) is not None}
    out["version"] = int(item.get("version") or 1)
    out["size"] = int(item.get("size") or 0)
    out["untrusted"] = True
    return out


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {**_summary(item), "content": item.get("content", "")}


def _apply_content(item: dict[str, Any], values: dict[str, Any]) -> None:
    if "content" in values:
        content = _redact(values["content"])
        item["content"] = content
        item["size"] = len(content.encode("utf-8"))
        item["content_hash"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
    title = values.get("title", item.get("title", ""))
    item["terms"] = terms(f"{title} {title} {item.get('content', '')}")  # reindex on every change
    if "retention_days" in values:
        days = values["retention_days"]
        item["expires_at"] = int(now().timestamp()) + days * 86400 if days else None


def _count(account_id: str, project_id: str) -> int:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(partition(account_id, project_id)) & Key("sk").begins_with("DOC#"),
        Select="COUNT",
        Limit=MAX_DOCS + 1,
    )
    return int(resp.get("Count", 0))


def create(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    _project(account_id, project_id)
    values = _validate(payload, creating=True)
    if _count(account_id, project_id) >= MAX_DOCS:
        raise conflict(f"A project can have at most {MAX_DOCS} knowledge documents.", "ai_knowledge_limit")
    doc_id = "kdoc_" + ulid().lower()
    at = now_iso()
    item: dict[str, Any] = {
        "pk": partition(account_id, project_id),
        "sk": f"DOC#{doc_id}",
        "item_type": "ai_knowledge_doc",
        "account_id": account_id,
        "project_id": project_id,
        "doc_id": doc_id,
        "title": values["title"],
        "kind": values["kind"],
        "source": values["source"],
        "status": values.get("status", "active"),
        "version": 1,
        "created_at": at,
        "created_by": str(actor)[:200],
        "updated_at": at,
        "updated_by": str(actor)[:200],
    }
    _apply_content(item, values)
    db.platform_table().put_item(
        Item={k: v for k, v in item.items() if v is not None}, ConditionExpression="attribute_not_exists(sk)"
    )
    from activity.service import record_audit

    record_audit(account_id, actor, "ai.knowledge.created", "ai_knowledge_doc", doc_id, {"project_id": project_id})
    return _public(item)


def _get(account_id: str, project_id: str, doc_id: str) -> dict[str, Any]:
    _project(account_id, project_id)
    if not isinstance(doc_id, str) or not DOC_ID_RE.match(doc_id):
        raise not_found("Document not found.")
    item = (
        db.platform_table().get_item(Key={"pk": partition(account_id, project_id), "sk": f"DOC#{doc_id}"}).get("Item")
    )
    if not item or item.get("account_id") != account_id or item.get("project_id") != project_id:
        raise not_found("Document not found.")
    if item.get("expires_at") and int(item["expires_at"]) < int(now().timestamp()):
        raise not_found("Document not found.")
    return item


def get(account_id: str, project_id: str, doc_id: str) -> dict[str, Any]:
    return _public(_get(account_id, project_id, doc_id))


def update(account_id: str, project_id: str, doc_id: str, payload: Any, actor: str) -> dict[str, Any]:
    item = _get(account_id, project_id, doc_id)
    values = _validate(payload, creating=False)
    version = int(item.get("version") or 1)
    if isinstance(payload, dict) and "version" in payload and payload["version"] != version:
        raise conflict("The document changed since you loaded it. Reload and retry.", "version_conflict")
    new = dict(item)
    for key in ("title", "kind", "source", "status"):
        if key in values:
            new[key] = values[key]
    _apply_content(new, values)
    if new.get("content_hash") != item.get("content_hash"):
        new["previous_content_hash"] = item.get("content_hash")
    new.update(version=version + 1, updated_at=now_iso(), updated_by=str(actor)[:200])
    try:
        db.platform_table().put_item(
            Item={k: v for k, v in new.items() if v is not None},
            ConditionExpression="#v = :v",
            ExpressionAttributeNames={"#v": "version"},
            ExpressionAttributeValues={":v": version},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict("The document changed concurrently. Reload and retry.", "version_conflict") from exc
        raise
    from activity.service import record_audit

    record_audit(account_id, actor, "ai.knowledge.updated", "ai_knowledge_doc", doc_id, {"project_id": project_id})
    return _public(new)


def delete(account_id: str, project_id: str, doc_id: str, actor: str) -> dict[str, Any]:
    _get(account_id, project_id, doc_id)
    db.platform_table().delete_item(Key={"pk": partition(account_id, project_id), "sk": f"DOC#{doc_id}"})
    from activity.service import record_audit

    record_audit(account_id, actor, "ai.knowledge.deleted", "ai_knowledge_doc", doc_id, {"project_id": project_id})
    return {"doc_id": doc_id, "deleted": True}


INDEX_FIELDS = (
    "account_id",
    "project_id",
    "doc_id",
    "title",
    "kind",
    "status",
    "version",
    "source",
    "content_hash",
    "size",
    "updated_at",
    "updated_by",
    "created_at",
    "created_by",
    "expires_at",
    "terms",
)


def _index(account_id: str, project_id: str) -> list[dict[str, Any]]:
    """Summaries + keyword index of every document (no content), bounded."""
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(partition(account_id, project_id)) & Key("sk").begins_with("DOC#"),
        "ProjectionExpression": ", ".join(f"#p{i}" for i in range(len(INDEX_FIELDS))),
        "ExpressionAttributeNames": {f"#p{i}": name for i, name in enumerate(INDEX_FIELDS)},
    }
    while len(items) <= MAX_DOCS:
        resp = db.platform_table().query(**kwargs)
        items.extend(resp.get("Items", []))
        if not resp.get("LastEvaluatedKey"):
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    stamp = int(now().timestamp())
    return [
        i
        for i in items[: MAX_DOCS + 1]
        if i.get("account_id") == account_id
        and i.get("project_id") == project_id
        and not (i.get("expires_at") and int(i["expires_at"]) < stamp)
    ]


def list_docs(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    _project(account_id, project_id)
    query = (params.get("q") or "").strip()[:200]
    include_archived = params.get("status") == "all"
    docs = [d for d in _index(account_id, project_id) if include_archived or d.get("status") == "active"]
    if query:
        ranked = search(account_id, project_id, query, limit=20, _checked=True, include_content=False)
        return ranked, {"limit": 20, "next_cursor": None, "query": query}
    docs.sort(key=lambda d: str(d.get("updated_at") or ""), reverse=True)
    position = decode_cursor(params.get("cursor"), "kdoc")
    start = 0
    if position is not None:
        if not isinstance(position, str) or not is_ulid(position.upper()):
            raise bad_request("Invalid pagination cursor.", "invalid_cursor")
        ids = [d["doc_id"] for d in docs]
        start = ids.index(f"kdoc_{position.lower()}") + 1 if f"kdoc_{position.lower()}" in ids else len(ids)
    page = docs[start : start + 50]
    more = start + 50 < len(docs)
    cursor = encode_cursor("kdoc", page[-1]["doc_id"][5:]) if more and page else None
    return [_summary(d) for d in page], {"limit": 50, "next_cursor": cursor}


def search(
    account_id: str,
    project_id: str,
    query: str,
    *,
    limit: int = 3,
    _checked: bool = False,
    include_content: bool = True,
) -> list[dict[str, Any]]:
    """Keyword-ranked active documents of the project, with bounded excerpts."""
    if not _checked:
        _project(account_id, project_id)
    wanted = set(terms(query))
    if not wanted:
        return []
    scored = []
    for doc in _index(account_id, project_id):
        if doc.get("status") != "active":
            continue
        doc_terms = set(doc.get("terms") or [])
        title_terms = set(terms(str(doc.get("title") or "")))
        score = len(wanted & doc_terms) + 2 * len(wanted & title_terms)
        if score:
            scored.append((score, str(doc.get("updated_at") or ""), doc))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    out = []
    for score, _, doc in scored[: max(1, min(limit, 20))]:
        row = {**_summary(doc), "score": score}
        if include_content:
            full = (
                db.platform_table()
                .get_item(Key={"pk": partition(account_id, project_id), "sk": f"DOC#{doc['doc_id']}"})
                .get("Item")
            )
            if not full or full.get("account_id") != account_id:
                continue
            row["excerpt"] = excerpt(str(full.get("content") or ""), wanted)
        out.append(row)
    return out


def excerpt(content: str, wanted: set[str]) -> str:
    lower = content.lower()
    positions = [lower.find(w) for w in wanted if lower.find(w) >= 0]
    start = max(0, min(positions) - 200) if positions else 0
    text = content[start : start + EXCERPT]
    return ("…" if start else "") + text + ("…" if start + EXCERPT < len(content) else "")
