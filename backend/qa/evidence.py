"""QA Manager: evidence attachments (screenshots, videos, logs, …) in a private S3 bucket.

Flow:

1. ``POST .../evidence/uploads`` validates the declared file (safe filename,
   content-type allow-list, extension matching the type, size limit, optional
   references to a run/case/step/defect of the same project), stores an
   ``EVID#`` item with status ``pending`` and returns a pre-signed S3 POST
   (10 minutes) that enforces the content type, a size range and SSE.
2. The browser uploads directly to S3.
3. ``POST .../evidence/{id}/complete`` checks the object: exact declared size,
   magic bytes for binary types (PNG/JPEG/GIF/WebP/MP4/WebM/PDF/ZIP/GZIP) and,
   for text types, no NUL bytes and nothing that looks like HTML/SVG/script.
   JSON up to 1 MiB must parse. Failures delete the object and mark the item
   ``rejected`` with a reason. Success marks it ``available`` and links it to
   the defect (``evidence_ids``) when one was given. Execution steps reference
   evidence ids themselves (runs module).
4. Downloads are pre-signed GETs (5 minutes) that force
   ``Content-Disposition: attachment`` and the stored content type (text types
   as ``text/plain; charset=utf-8``), so nothing is ever rendered inline.

SVG is never accepted (it can carry script). Object keys are built only from
the authenticated account, the project and the server-generated evidence id
(``acct/<account>/projects/<project>/evidence/<evidence_id>``), never from the
user's filename. Items carry ``expires_at`` (DynamoDB TTL) from the project's
``evidence_retention_days``; objects are removed by the bucket's S3 lifecycle
rule on the ``acct/`` prefix (global retention), and immediately on delete.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_audit
from shared import db
from shared.config import get_settings
from shared.errors import conflict, unavailable
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import iso, now

from . import common as c
from .defects import qa_settings
from .keys import CASE, DEFECT, DEFHIST, EVID, RUN

UPLOAD_EXPIRY_SECONDS = 600
DOWNLOAD_EXPIRY_SECONDS = 300
JSON_PARSE_MAX = 1024 * 1024
SNIFF_BYTES = 512
KINDS = ("screenshot", "video", "log", "console", "json", "artifact", "other")
FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")

# declared content type -> (stored content type, allowed extensions, default kind)
CONTENT_TYPES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "image/png": ("image/png", ("png",), "screenshot"),
    "image/jpeg": ("image/jpeg", ("jpg", "jpeg"), "screenshot"),
    "image/gif": ("image/gif", ("gif",), "screenshot"),
    "image/webp": ("image/webp", ("webp",), "screenshot"),
    "video/mp4": ("video/mp4", ("mp4",), "video"),
    "video/webm": ("video/webm", ("webm",), "video"),
    "text/plain": ("text/plain", ("txt", "log"), "log"),
    "text/x-log": ("text/plain", ("log", "txt"), "log"),
    "application/json": ("application/json", ("json",), "json"),
    "text/csv": ("text/csv", ("csv",), "other"),
    "application/zip": ("application/zip", ("zip",), "artifact"),
    "application/gzip": ("application/gzip", ("gz", "gzip", "tgz"), "artifact"),
    "application/x-ndjson": ("application/x-ndjson", ("ndjson", "jsonl"), "log"),
    "application/pdf": ("application/pdf", ("pdf",), "other"),
}
TEXT_TYPES = frozenset({"text/plain", "application/json", "text/csv", "application/x-ndjson"})
_MARKUP_PREFIXES = (b"<html", b"<script", b"<svg", b"<!doctype html", b"<?xml", b"<!--", b"<body", b"<iframe")


def object_key(account_id: str, project_id: str, evidence_id: str) -> str:
    return f"acct/{account_id}/projects/{project_id}/evidence/{evidence_id}"


def _bucket() -> str:
    bucket = get_settings().qa_evidence_bucket
    if not bucket:
        raise unavailable("Evidence storage is not configured.")
    return bucket


def safe_filename(value: Any) -> str | None:
    """Basename with only ``[A-Za-z0-9._-]`` (other characters become ``_``), or None when unusable."""
    if not isinstance(value, str):
        return None
    base = re.split(r"[\\/]", value.strip())[-1]
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")
    if not base or len(base) > 120 or not FILENAME_RE.match(base) or "." not in base:
        return None
    return base


def public_evidence(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        k: item.get(k)
        for k in (
            "evidence_id",
            "project_id",
            "filename",
            "content_type",
            "size",
            "kind",
            "status",
            "rejection_reason",
            "run_id",
            "case_id",
            "step_index",
            "defect_id",
            "description",
            "uploaded_by",
            "created_at",
            "expires_at_iso",
        )
        if item.get(k) is not None
    }
    for name in ("size", "step_index"):
        if name in out:
            out[name] = int(out[name])
    return out


# ---------------------------------------------------------------- upload request


def request_upload(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    payload = c.body_object(payload)
    settings = get_settings()
    issues = c.Issues()
    allowed = {
        "filename",
        "content_type",
        "size",
        "kind",
        "run_id",
        "case_id",
        "step_index",
        "defect_id",
        "description",
    }
    for key in payload:
        if key not in allowed:
            issues.add(key, "unknown field")
    filename = safe_filename(payload.get("filename"))
    if filename is None:
        issues.add("filename", "must be a file name of at most 120 characters with an extension")
    raw_type = payload.get("content_type")
    declared = raw_type.split(";")[0].strip().lower() if isinstance(raw_type, str) else ""
    spec = CONTENT_TYPES.get(declared)
    if spec is None:
        issues.add("content_type", "is not an allowed evidence type (SVG and HTML are never accepted)")
    elif filename is not None:
        ext = filename.rsplit(".", 1)[-1].lower()
        if ext not in spec[1]:
            issues.add("filename", f"extension must be one of: {', '.join(spec[1])} for {declared}")
    size = payload.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size < 1 or size > settings.qa_evidence_max_bytes:
        issues.add("size", f"must be between 1 and {settings.qa_evidence_max_bytes} bytes")
    kind = c.choice(payload, "kind", KINDS, issues)
    description = c.text(payload, "description", 1000, issues, multiline=True)
    refs: dict[str, Any] = {}
    for name, id_kind, prefix in (("run_id", "run", RUN), ("case_id", "case", CASE), ("defect_id", "defect", DEFECT)):
        value = payload.get(name)
        if value in (None, ""):
            continue
        if not c.is_id(id_kind, value) or not c.get_item(pk, f"{prefix}{value}"):
            issues.add(name, f"{id_kind} not found in this project")
        else:
            refs[name] = value
    step_index = c.integer(payload, "step_index", issues, minimum=1, maximum=500)
    if step_index is not None:
        if not payload.get("case_id"):
            issues.add("step_index", "requires case_id")
        refs["step_index"] = step_index
    issues.raise_if_any()
    stored_type, _, default_kind = spec  # type: ignore[misc]
    policy = qa_settings(account_id, project_id)
    retention = int(policy.get("evidence_retention_days") or settings.qa_evidence_retention_days)
    at = now()
    evidence_id = c.new_id("evidence")
    expires = at + timedelta(days=retention)
    item: dict[str, Any] = {
        "pk": pk,
        "sk": f"{EVID}{evidence_id}",
        "account_id": account_id,
        "project_id": project_id,
        "evidence_id": evidence_id,
        "filename": filename,
        "content_type": stored_type,
        "size": size,
        "kind": kind or default_kind,
        "status": "pending",
        "uploaded_by": actor[:200],
        "created_at": iso(at),
        "expires_at": int(expires.timestamp()),
        "expires_at_iso": iso(expires),
        **refs,
    }
    if description:
        item["description"] = description
    key = object_key(account_id, project_id, evidence_id)
    post = db.s3_client().generate_presigned_post(
        Bucket=_bucket(),
        Key=key,
        Fields={"Content-Type": stored_type, "x-amz-server-side-encryption": "AES256"},
        Conditions=[
            ["content-length-range", 1, size],
            {"Content-Type": stored_type},
            {"x-amz-server-side-encryption": "AES256"},
        ],
        ExpiresIn=UPLOAD_EXPIRY_SECONDS,
    )
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    return {
        "evidence": public_evidence(item),
        "upload": {
            "url": post["url"],
            "fields": {k: str(v) for k, v in post["fields"].items()},
            "expires_at": iso(at + timedelta(seconds=UPLOAD_EXPIRY_SECONDS)),
        },
    }


# ---------------------------------------------------------------- completion


def _sniff(content_type: str, head: bytes, full: bytes | None) -> str | None:
    """Returns a rejection reason, or None when the content matches its declared type."""
    if content_type == "image/png":
        return None if head.startswith(b"\x89PNG\r\n\x1a\n") else "content is not a PNG image"
    if content_type == "image/jpeg":
        return None if head.startswith(b"\xff\xd8\xff") else "content is not a JPEG image"
    if content_type == "image/gif":
        return None if head[:6] in (b"GIF87a", b"GIF89a") else "content is not a GIF image"
    if content_type == "image/webp":
        return None if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else "content is not a WebP image"
    if content_type == "video/mp4":
        return None if head[4:8] == b"ftyp" else "content is not an MP4 video"
    if content_type == "video/webm":
        return None if head.startswith(b"\x1a\x45\xdf\xa3") else "content is not a WebM video"
    if content_type == "application/pdf":
        return None if head.startswith(b"%PDF-") else "content is not a PDF document"
    if content_type == "application/zip":
        return None if head[:4] in (b"PK\x03\x04", b"PK\x05\x06") else "content is not a ZIP archive"
    if content_type == "application/gzip":
        return None if head.startswith(b"\x1f\x8b") else "content is not a gzip archive"
    if content_type in TEXT_TYPES:
        if b"\x00" in head:
            return "text content contains binary (NUL) bytes"
        start = head.lstrip(b"\xef\xbb\xbf").lstrip().lower()
        if start.startswith(_MARKUP_PREFIXES):
            return "text content looks like HTML, SVG or script markup"
        if content_type == "application/json" and full is not None:
            if b"\x00" in full:
                return "text content contains binary (NUL) bytes"
            try:
                json.loads(full.decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError):
                return "content is not valid JSON"
        return None
    return "content type is not allowed"


def _get_evidence(pk: str, evidence_id: str, *, consistent: bool = False) -> dict[str, Any]:
    c.check_id("evidence", evidence_id, "Evidence")
    return c.must_get(pk, f"{EVID}{evidence_id}", "Evidence", consistent=consistent)


def _set_status(pk: str, sk: str, status: str, reason: str | None = None) -> None:
    expression = "SET #st = :st"
    vals: dict[str, Any] = {":st": status, ":pending": "pending"}
    if reason:
        expression += ", rejection_reason = :r"
        vals[":r"] = reason[:300]
    db.platform_table().update_item(
        Key={"pk": pk, "sk": sk},
        UpdateExpression=expression,
        ConditionExpression="attribute_exists(sk) AND #st = :pending",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues=vals,
    )


def _link_defect(pk: str, account_id: str, project_id: str, defect_id: str, evidence_id: str, actor: str) -> None:
    try:
        db.platform_table().update_item(
            Key={"pk": pk, "sk": f"{DEFECT}{defect_id}"},
            UpdateExpression="SET evidence_ids = list_append(if_not_exists(evidence_ids, :empty), :new)",
            ConditionExpression="attribute_exists(sk) AND NOT contains(evidence_ids, :id)",
            ExpressionAttributeValues={":empty": [], ":new": [evidence_id], ":id": evidence_id},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return  # defect gone or already linked
        raise
    from shared.ids import ulid

    db.platform_table().put_item(
        Item={
            "pk": pk,
            "sk": f"{DEFHIST}{defect_id}#{ulid()}",
            "account_id": account_id,
            "project_id": project_id,
            "defect_id": defect_id,
            "at": iso(now()),
            "actor": actor[:200],
            "action": "linked",
            "fields": ["evidence_ids"],
            "note": f"Evidence {evidence_id} attached",
        }
    )


def complete_upload(account_id: str, project_id: str, evidence_id: str, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    item = _get_evidence(pk, evidence_id, consistent=True)
    if item.get("status") == "available":
        return public_evidence(item)
    if item.get("status") != "pending":
        raise conflict("This evidence upload was rejected. Upload the file again.", "evidence_rejected")
    s3 = db.s3_client()
    bucket = _bucket()
    key = object_key(account_id, project_id, evidence_id)
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code"))
        if code in ("404", "NoSuchKey", "NotFound"):
            raise conflict("The file has not been uploaded yet.", "upload_missing") from exc
        raise
    declared = int(item["size"])
    actual = int(head.get("ContentLength", -1))
    reason = None
    if actual != declared or actual > get_settings().qa_evidence_max_bytes:
        reason = f"uploaded size {actual} does not match the declared size {declared}"
    else:
        ctype = item["content_type"]
        full = None
        if ctype == "application/json" and actual <= JSON_PARSE_MAX:
            full = s3.get_object(Bucket=bucket, Key=key)["Body"].read(JSON_PARSE_MAX + 1)
            sniff = full[:SNIFF_BYTES]
        else:
            sniff = s3.get_object(Bucket=bucket, Key=key, Range=f"bytes=0-{SNIFF_BYTES - 1}")["Body"].read(SNIFF_BYTES)
        reason = _sniff(ctype, sniff, full)
    if reason:
        s3.delete_object(Bucket=bucket, Key=key)
        _set_status(pk, item["sk"], "rejected", reason)
        record_audit(account_id, actor, "qa.evidence_rejected", "evidence", evidence_id, {"reason": reason})
        item.update({"status": "rejected", "rejection_reason": reason})
        return public_evidence(item)
    _set_status(pk, item["sk"], "available")
    item["status"] = "available"
    if item.get("defect_id"):
        _link_defect(pk, account_id, project_id, item["defect_id"], evidence_id, actor)
    return public_evidence(item)


# ---------------------------------------------------------------- download / delete / list


def download_url(account_id: str, project_id: str, evidence_id: str, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    item = _get_evidence(pk, evidence_id)
    if item.get("status") != "available":
        raise conflict("This evidence is not available for download.", "evidence_unavailable")
    ctype = item.get("content_type") or "application/octet-stream"
    response_type = "text/plain; charset=utf-8" if ctype in TEXT_TYPES else ctype
    filename = safe_filename(item.get("filename")) or f"{evidence_id}.bin"
    url = db.s3_client().generate_presigned_url(
        "get_object",
        Params={
            "Bucket": _bucket(),
            "Key": object_key(account_id, project_id, evidence_id),
            "ResponseContentDisposition": f'attachment; filename="{filename}"',
            "ResponseContentType": response_type,
        },
        ExpiresIn=DOWNLOAD_EXPIRY_SECONDS,
    )
    return {"url": url, "expires_at": iso(now() + timedelta(seconds=DOWNLOAD_EXPIRY_SECONDS))}


def _unlink_defect(pk: str, defect_id: str, evidence_id: str) -> None:
    defect = c.get_item(pk, f"{DEFECT}{defect_id}", consistent=True)
    if not defect:
        return
    ids = list(defect.get("evidence_ids") or [])
    if evidence_id not in ids:
        return
    idx = ids.index(evidence_id)
    try:
        db.platform_table().update_item(
            Key={"pk": pk, "sk": f"{DEFECT}{defect_id}"},
            UpdateExpression=f"REMOVE evidence_ids[{idx}]",
            ConditionExpression=f"evidence_ids[{idx}] = :id",
            ExpressionAttributeValues={":id": evidence_id},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def delete_evidence(account_id: str, project_id: str, evidence_id: str, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    item = _get_evidence(pk, evidence_id, consistent=True)
    db.s3_client().delete_object(Bucket=_bucket(), Key=object_key(account_id, project_id, evidence_id))
    for defect_id in {item.get("defect_id"), *_defects_referencing(pk, evidence_id)} - {None}:
        _unlink_defect(pk, defect_id, evidence_id)
    db.platform_table().delete_item(Key={"pk": pk, "sk": item["sk"]})
    record_audit(
        account_id,
        actor,
        "qa.evidence_deleted",
        "evidence",
        evidence_id,
        {"project_id": project_id, "filename": item.get("filename"), "defect_id": item.get("defect_id")},
    )
    return {"deleted": True}


def _defects_referencing(pk: str, evidence_id: str) -> list[str]:
    return [d["defect_id"] for d in c.load_all(pk, DEFECT) if evidence_id in (d.get("evidence_ids") or [])]


def list_evidence(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    pk = c.project_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=50, maximum=200)
    items = c.load_all(pk, EVID, forward=False)  # evidence ids are time ordered: newest first
    for name in ("run_id", "case_id", "defect_id"):
        if params.get(name):
            items = [i for i in items if i.get(name) == params[name]]
    offset = decode_offset_cursor(params.get("cursor"), c.MAX_ITEMS_LOADED)
    page = items[offset : offset + limit]
    nxt = offset + limit
    return [public_evidence(i) for i in page], {
        "limit": limit,
        "next_cursor": encode_cursor("off", nxt) if nxt < len(items) else None,
    }


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_evidence(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def upload_route(ctx):
    ctx.require_active()
    return ok(request_upload(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor), status=201)


def complete_route(ctx):
    ctx.require_active()
    return ok(complete_upload(ctx.account_id, ctx.path("projectId"), ctx.path("evidenceId"), ctx.actor))


def download_route(ctx):
    return ok(download_url(ctx.account_id, ctx.path("projectId"), ctx.path("evidenceId"), ctx.actor))


def delete_route(ctx):
    ctx.require_active()
    return ok(delete_evidence(ctx.account_id, ctx.path("projectId"), ctx.path("evidenceId"), ctx.actor))


ROUTES = {
    "GET /v1/qa/projects/{projectId}/evidence": list_route,
    "POST /v1/qa/projects/{projectId}/evidence/uploads": upload_route,
    "POST /v1/qa/projects/{projectId}/evidence/{evidenceId}/complete": complete_route,
    "POST /v1/qa/projects/{projectId}/evidence/{evidenceId}/download": download_route,
    "DELETE /v1/qa/projects/{projectId}/evidence/{evidenceId}": delete_route,
}
