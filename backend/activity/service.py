"""Unified development activity timeline and audit log.

``ActivityEvent`` is the extensible event model shared by every subsystem
(agents, GitHub, projects today; QA, deployments, AI recommendations and
Trello later). An event has a dotted ``type`` whose first segment is its
``category`` (``agent.status_changed``, ``github.pull_request.merged``,
``project.created`` …), a ``severity``, a short title/summary, optional links to
projects, a repository and an agent, and a free-form ``details`` object with
its own ``schema_version``. New producers only need a new ``type`` prefix.

Event ids are ULIDs (time ordered). Producers that may run more than once for
the same fact (webhook redelivery, SQS retries) pass a ``dedupe_key``: the
event is written in a transaction with a ``DEDUPE#<hash>`` guard item, so the
timeline never shows the same fact twice.

Heartbeats would drown real activity, so they are only recorded when an agent
reconnects, and they are excluded from queries unless asked for explicitly.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from boto3.dynamodb.conditions import Attr, Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from shared import db
from shared.config import get_settings
from shared.errors import bad_request
from shared.ids import is_ulid, ulid, ulid_time_bound
from shared.pagination import decode_cursor, encode_cursor
from shared.platform_keys import activity_partition, audit_partition
from shared.timeutil import iso, now, parse_iso

SEVERITIES = ("debug", "info", "success", "warning", "error")
CATEGORIES = ("agent", "github", "project", "system", "qa", "deployment", "ai", "trello")
HEARTBEAT_TYPE = "agent.heartbeat"
MAX_TITLE = 300
MAX_SUMMARY = 2000
MAX_DETAILS_BYTES = 8192
MAX_PAGES = 10
MAX_QUERY = 200
DETAILS_SCHEMA_VERSION = 1


def _clip(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _details_json(details: dict[str, Any] | None) -> str | None:
    if not details:
        return None
    payload = {"schema_version": DETAILS_SCHEMA_VERSION, **details}
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
    if len(text.encode("utf-8")) > MAX_DETAILS_BYTES:
        text = json.dumps({"schema_version": DETAILS_SCHEMA_VERSION, "truncated": True}, separators=(",", ":"))
    return text


def record_activity(
    account_id: str,
    *,
    type: str,
    title: str,
    severity: str = "info",
    summary: str | None = None,
    project_ids: list[str] | None = None,
    repo_id: int | str | None = None,
    repo_name: str | None = None,
    agent_id: str | None = None,
    agent_name: str | None = None,
    actor: str | None = None,
    url: str | None = None,
    details: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
    dedupe_key: str | None = None,
    origin: str | None = None,
) -> str | None:
    """Write one activity event. Returns its id, or None when it was a duplicate.

    ``origin="rule"`` marks events caused by a workflow rule: they never trigger rules (loop prevention).
    """
    if severity not in SEVERITIES:
        severity = "info"
    at = occurred_at or now()
    event_id = ulid(at)
    settings = get_settings()
    item: dict[str, Any] = {
        "pk": activity_partition(account_id),
        "sk": f"EVT#{event_id}",
        "account_id": account_id,
        "event_id": event_id,
        "occurred_at": iso(at),
        "recorded_at": iso(now()),
        "type": type[:100],
        "category": type.split(".", 1)[0][:32],
        "severity": severity,
        "title": _clip(title, MAX_TITLE) or type,
        "expires_at": int(at.timestamp()) + settings.activity_retention_days * 86400,
    }
    optional = {
        "summary": _clip(summary, MAX_SUMMARY),
        "project_ids": sorted({p for p in (project_ids or []) if p})[:50] or None,
        "repo_id": str(repo_id) if repo_id is not None else None,
        "repo_name": _clip(repo_name, 200),
        "agent_id": agent_id,
        "agent_name": _clip(agent_name, 200),
        "actor": _clip(actor, 200),
        "url": url if isinstance(url, str) and url.startswith("https://") and len(url) <= 2048 else None,
        "details_json": _details_json(details),
        "origin": origin if origin in ("rule", "system") else None,
    }
    item.update({k: v for k, v in optional.items() if v is not None})
    item["search_lc"] = " ".join(
        str(item.get(f) or "") for f in ("title", "summary", "agent_name", "repo_name", "actor")
    ).lower()[:2000]
    outbox = _rule_outbox(account_id, item)
    if not dedupe_key and outbox is None:
        db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
        _after_write(account_id, item)
        return event_id
    puts: list[dict[str, Any]] = []
    if dedupe_key:
        guard = {
            "pk": item["pk"],
            "sk": "DEDUPE#" + hashlib.sha256(dedupe_key.encode("utf-8")).hexdigest()[:40],
            "account_id": account_id,
            "event_id": event_id,
            "expires_at": item["expires_at"],
        }
        puts.append(
            {
                "Put": {
                    "TableName": settings.platform_table,
                    "Item": _attr(guard),
                    "ConditionExpression": "attribute_not_exists(sk)",
                }
            }
        )
    puts.append(
        {
            "Put": {
                "TableName": settings.platform_table,
                "Item": _attr(item),
                "ConditionExpression": "attribute_not_exists(sk)",
            }
        }
    )
    if outbox is not None:
        # Transactional outbox: the event and its pending rule work commit together (see rules.runner).
        puts.append(
            {
                "Put": {
                    "TableName": settings.platform_table,
                    "Item": _attr(outbox),
                    "ConditionExpression": "attribute_not_exists(sk)",
                }
            }
        )
    try:
        db.dynamodb_client().transact_write_items(TransactItems=puts)
    except ClientError as exc:
        if dedupe_key and exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            from processor.store import _cancellation_codes

            codes = _cancellation_codes(exc)
            if codes and codes[0] == "ConditionalCheckFailed":
                return None
        raise
    _after_write(account_id, item)
    return event_id


def _after_write(account_id: str, item: dict[str, Any]) -> None:
    _notify(account_id, item["type"])
    _derived_notifications(account_id, item)
    _evaluate_rules(account_id, item)


def _rule_outbox(account_id: str, item: dict[str, Any]) -> dict[str, Any] | None:
    """The rule outbox entry to commit with this event, or None. Never raises."""
    if item.get("origin") == "rule":
        return None
    try:
        from rules import runner

        return runner.outbox_item(account_id, item) if runner.needs_outbox(account_id, item) else None
    except Exception:  # fall back to inline evaluation only
        import logging

        logging.getLogger("pml.activity").exception("rule outbox check failed")
        return None


def _derived_notifications(account_id: str, item: dict[str, Any]) -> None:
    """Stored notifications derived from a few activity types (see ``notifications.from_activity``)."""
    try:
        from notifications.from_activity import notify_for

        notify_for(account_id, item)
    except Exception:
        import logging

        logging.getLogger("pml.activity").exception("derived notification failed")


def _evaluate_rules(account_id: str, item: dict[str, Any]) -> None:
    """Hand the event to the workflow rules engine. Fail-safe: never raises, never blocks the write.

    Events caused by a rule (``origin == "rule"``) are skipped here (loop prevention, depth 1).
    """
    if item.get("origin") == "rule":
        return
    try:
        from rules import engine

        engine.on_activity(account_id, item)
    except Exception:  # the original request must never fail because of a rule
        import logging

        logging.getLogger("pml.activity").exception("rules evaluation failed")


def _notify(account_id: str, activity_type: str) -> None:
    """Push a change hint to the account's open dashboards (best-effort, see realtime.service)."""
    from realtime.service import publish_for_activity

    publish_for_activity(account_id, activity_type)


_ser = TypeSerializer()


def _attr(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in item.items() if v is not None}


def public_event(item: dict[str, Any]) -> dict[str, Any]:
    details = None
    if item.get("details_json"):
        try:
            details = json.loads(item["details_json"])
        except ValueError:
            details = None
    return {
        "event_id": item["event_id"],
        "occurred_at": item.get("occurred_at"),
        "type": item.get("type"),
        "category": item.get("category"),
        "severity": item.get("severity", "info"),
        "title": item.get("title"),
        "summary": item.get("summary"),
        "project_ids": sorted(item.get("project_ids") or []),
        "repo_id": item.get("repo_id"),
        "repo_name": item.get("repo_name"),
        "agent_id": item.get("agent_id"),
        "agent_name": item.get("agent_name"),
        "actor": item.get("actor"),
        "url": item.get("url"),
        "details": details,
        "origin": item.get("origin"),
    }


def _parse_date(params: dict[str, str], name: str) -> datetime | None:
    raw = params.get(name)
    if not raw:
        return None
    try:
        return parse_iso(raw)
    except ValueError as exc:
        raise bad_request(f"{name} must be an ISO-8601 timestamp.", "invalid_date") from exc


def _csv(params: dict[str, str], name: str, allowed: tuple[str, ...] | None = None) -> list[str]:
    raw = (params.get(name) or "").strip()
    if not raw:
        return []
    values = [v.strip() for v in raw.split(",") if v.strip()][:10]
    if allowed is not None:
        bad = [v for v in values if v not in allowed]
        if bad:
            raise bad_request(f"{name} must be one of: {', '.join(allowed)}.", f"invalid_{name}")
    return values


def query_activity(
    account_id: str,
    params: dict[str, str],
    limit: int,
    *,
    project_id: str | None = None,
    repo_ids: list[str] | None = None,
    agent_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Newest-first timeline with server-side filters; bounded work per request."""
    start, end = _parse_date(params, "from"), _parse_date(params, "to")
    if start and end and start > end:
        raise bad_request("'from' must be earlier than 'to'.", "invalid_date")
    q = (params.get("q") or "").strip().lower()
    if len(q) > MAX_QUERY:
        raise bad_request(f"q must be at most {MAX_QUERY} characters.", "invalid_query")
    types = _csv(params, "type")
    categories = _csv(params, "category", CATEGORIES)
    severities = _csv(params, "severity", SEVERITIES)
    project_id = project_id or (params.get("project_id") or "").strip() or None
    agent_id = agent_id or (params.get("agent_id") or "").strip() or None
    repo_filter = repo_ids if repo_ids is not None else ([params["repo_id"].strip()] if params.get("repo_id") else [])
    include_heartbeats = params.get("include_heartbeats") in ("1", "true") or HEARTBEAT_TYPE in types

    cursor = decode_cursor(params.get("cursor"), "act")
    if cursor is not None and not is_ulid(cursor):
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")

    key = Key("pk").eq(activity_partition(account_id))
    lower = f"EVT#{ulid_time_bound(start, upper=False)}" if start else "EVT#"
    upper = f"EVT#{ulid_time_bound(end, upper=True)}" if end else "EVT#~"
    key = key & Key("sk").between(lower, upper)

    conditions = []
    if q:
        conditions.append(Attr("search_lc").contains(q))
    if types:
        cond = None
        for t in types:
            c = Attr("type").begins_with(t[:100])
            cond = c if cond is None else cond | c
        conditions.append(cond)
    if categories:
        conditions.append(Attr("category").is_in(categories))
    if severities:
        conditions.append(Attr("severity").is_in(severities))
    if project_id:
        conditions.append(Attr("project_ids").contains(project_id))
    if repo_filter:
        conditions.append(Attr("repo_id").is_in([str(r) for r in repo_filter][:50]))
    if agent_id:
        conditions.append(Attr("agent_id").eq(agent_id))
    if not include_heartbeats:
        conditions.append(Attr("type").ne(HEARTBEAT_TYPE))
    filt = None
    for cond in conditions:
        filt = cond if filt is None else filt & cond

    kwargs: dict[str, Any] = {
        "KeyConditionExpression": key,
        "ScanIndexForward": False,
        "Limit": max(limit, 50) if filt is not None else limit + 1,
    }
    if filt is not None:
        kwargs["FilterExpression"] = filt
    if cursor:
        kwargs["ExclusiveStartKey"] = {"pk": activity_partition(account_id), "sk": f"EVT#{cursor}"}

    table = db.platform_table()
    results: list[dict[str, Any]] = []
    next_cursor = None
    pages = 0
    complete = False
    while True:
        resp = table.query(**kwargs)
        pages += 1
        for item in resp.get("Items", []):
            if item.get("account_id") != account_id:
                continue  # defence in depth
            if len(results) == limit:
                next_cursor = encode_cursor("act", results[-1]["event_id"])
                break
            results.append(item)
        if next_cursor:
            break
        last = resp.get("LastEvaluatedKey")
        if not last:
            complete = True
            break
        if len(results) == limit:
            next_cursor = encode_cursor("act", results[-1]["event_id"])
            break
        if pages >= MAX_PAGES:
            next_cursor = encode_cursor("act", last["sk"][4:])
            break
        kwargs["ExclusiveStartKey"] = last
    return [public_event(i) for i in results], {"limit": limit, "next_cursor": next_cursor, "scan_complete": complete}


# ---------------------------------------------------------------- audit log


def record_audit(
    account_id: str,
    actor: str,
    action: str,
    target_type: str,
    target_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> str:
    """Append-only record of a security-relevant change made by a user."""
    at = now()
    event_id = ulid(at)
    settings = get_settings()
    item = {
        "pk": audit_partition(account_id),
        "sk": f"EVT#{event_id}",
        "account_id": account_id,
        "event_id": event_id,
        "occurred_at": iso(at),
        "actor": actor[:200],
        "action": action[:100],
        "target_type": target_type[:50],
        "expires_at": int(at.timestamp()) + settings.audit_retention_days * 86400,
    }
    if target_id:
        item["target_id"] = str(target_id)[:200]
    if details:
        item["details_json"] = _details_json(details)
    db.platform_table().put_item(Item=item)
    return event_id


def list_audit(account_id: str, limit: int, cursor: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    position = decode_cursor(cursor, "aud")
    if position is not None and not is_ulid(position):
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(audit_partition(account_id)),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if position:
        kwargs["ExclusiveStartKey"] = {"pk": audit_partition(account_id), "sk": f"EVT#{position}"}
    resp = db.platform_table().query(**kwargs)
    items = [i for i in resp.get("Items", []) if i.get("account_id") == account_id]
    out = []
    for item in items:
        details = json.loads(item["details_json"]) if item.get("details_json") else None
        out.append(
            {
                "event_id": item["event_id"],
                "occurred_at": item.get("occurred_at"),
                "actor": item.get("actor"),
                "action": item.get("action"),
                "target_type": item.get("target_type"),
                "target_id": item.get("target_id"),
                "details": details,
            }
        )
    next_cursor = encode_cursor("aud", items[-1]["event_id"]) if resp.get("LastEvaluatedKey") and items else None
    return out, {"limit": limit, "next_cursor": next_cursor}


def since(days: int) -> datetime:
    return now() - timedelta(days=days)
