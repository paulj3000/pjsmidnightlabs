"""Read models for the dashboard API. Every query is scoped to one account's partition."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from boto3.dynamodb.conditions import Attr, Key

from shared import db
from shared.agent_status import (
    DEFAULT_HEARTBEAT_OFFLINE_MINUTES,
    DEFAULT_HEARTBEAT_WARNING_MINUTES,
    connectivity,
    effective_status,
    last_seen,
    normalize_status,
)
from shared.errors import bad_request, not_found
from shared.ids import AGENT_ID_RE, is_ulid, ulid_time_bound
from shared.pagination import decode_message_cursor, decode_offset_cursor, encode_cursor
from shared.report_context import public_report_context
from shared.timeutil import now, parse_iso

AGENT_INDEX = "agent-index"
MAX_AGENTS_LOADED = 10000
MAX_TEXT_QUERY = 200
MAX_PAGES_PER_REQUEST = 10
COUNT_PAGE_CAP = 20


def _data(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def public_agent(item: dict[str, Any], prefs: dict[str, Any] | None = None) -> dict[str, Any]:
    prefs = prefs or {}
    seen = last_seen(item)
    observed = connectivity(
        seen,
        int(prefs.get("heartbeat_warning_minutes", DEFAULT_HEARTBEAT_WARNING_MINUTES)),
        int(prefs.get("heartbeat_offline_minutes", DEFAULT_HEARTBEAT_OFFLINE_MINUTES)),
    )
    reported = item.get("agent_status") or normalize_status(item.get("latest_status"))
    git = {
        k: (_int(item.get(f"git_{k}")) if k in ("pull_request", "issue") else item.get(f"git_{k}"))
        for k in ("repository", "branch", "commit_sha", "pull_request", "issue")
        if item.get(f"git_{k}") is not None
    }
    host = {k: item.get(a) for k, a in (("hostname", "hostname"), ("os", "os")) if item.get(a)}
    ai = {k: item.get(f"ai_{k}") for k in ("provider", "model") if item.get(f"ai_{k}")}
    execution = {k: item.get(f"execution_{k}") for k in ("started_at", "completed_at") if item.get(f"execution_{k}")}
    return {
        **_legacy_agent(item),
        "agent_status": reported,
        "connectivity": observed,
        "effective_status": effective_status(reported, observed),
        "last_heartbeat_at": item.get("last_heartbeat_at"),
        "last_seen_at": seen,
        "project_id": item.get("project_id"),
        "assignment": item.get("assignment"),
        "session_id": item.get("session_id"),
        "host": host or None,
        "ai": ai or None,
        "git": git or None,
        "execution": execution or None,
        "metadata": _data(item.get("metadata_json")),
        "report_context": public_report_context(_data(item.get("report_context_json"))),
    }


def _legacy_agent(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "agent_id": item["agent_id"],
        "agent_name": item.get("agent_name"),
        "first_reported_at": item.get("first_reported_at"),
        "last_reported_at": item.get("last_reported_at"),
        "latest_message": item.get("latest_message"),
        "latest_message_id": item.get("latest_message_id"),
        "latest_data": _data(item.get("latest_data_json")),
        "latest_status": item.get("latest_status"),
        "latest_project": item.get("latest_project"),
        "message_count": int(item.get("message_count", 0)),
    }


def public_message(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "message_id": item["message_id"],
        "agent_id": item.get("agent_id"),
        "agent_name": item.get("agent_name"),
        "api_key_id": item.get("api_key_id"),
        "received_at": item.get("received_at"),
        "processed_at": item.get("processed_at"),
        "message": item.get("message"),
        "data": _data(item.get("data_json")),
        "project": item.get("project"),
        "status": item.get("status"),
        "source": item.get("source", "api"),
        "session_id": item.get("session_id"),
        "git": {
            k: item.get(f"git_{k}")
            for k in ("repository", "branch", "commit_sha", "pull_request")
            if item.get(f"git_{k}") is not None
        }
        or None,
        "report_context": public_report_context(_data(item.get("report_context_json"))),
    }


# ---------------------------------------------------------------- agents


def load_agents(account_id: str, prefs: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    table = db.agents_table()
    kwargs: dict[str, Any] = {"KeyConditionExpression": Key("account_id").eq(account_id)}
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp or len(items) >= MAX_AGENTS_LOADED:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return [public_agent(i, prefs) for i in items if i.get("account_id") == account_id]


SORTS = {
    "last_reported": lambda a: a.get("last_reported_at") or "",
    "message_count": lambda a: a.get("message_count") or 0,
    "name": lambda a: (a.get("agent_name") or "").lower(),
    "first_reported": lambda a: a.get("first_reported_at") or "",
    "last_seen": lambda a: a.get("last_seen_at") or "",
    "status": lambda a: a.get("effective_status") or "",
}


def list_agents(
    account_id: str, params: dict[str, str], limit: int, prefs: dict[str, Any] | None = None
) -> tuple[list, dict, dict]:
    agents = load_agents(account_id, prefs)
    projects = sorted({a["latest_project"] for a in agents if a.get("latest_project")}, key=str.lower)
    statuses = sorted({a["latest_status"] for a in agents if a.get("latest_status")}, key=str.lower)
    effective_facet = sorted({a["effective_status"] for a in agents})

    q = (params.get("q") or "").strip().lower()[:MAX_TEXT_QUERY]
    project = params.get("project")
    status = params.get("status")
    if q:
        agents = [a for a in agents if q in (a.get("agent_name") or "").lower()]
    if project:
        agents = [a for a in agents if a.get("latest_project") == project]
    if status:
        agents = [a for a in agents if a.get("latest_status") == status]
    effective = params.get("effective_status")
    if effective:
        wanted = set(effective.split(","))
        agents = [a for a in agents if a["effective_status"] in wanted]
    if params.get("connectivity"):
        agents = [a for a in agents if a["connectivity"] == params["connectivity"]]
    if params.get("project_id"):
        agents = [a for a in agents if a.get("project_id") == params["project_id"]]
    if params.get("repository"):
        repo = params["repository"].lower()
        agents = [a for a in agents if ((a.get("git") or {}).get("repository") or "").lower() == repo]

    sort = params.get("sort") or "last_reported"
    if sort not in SORTS:
        raise bad_request(f"sort must be one of: {', '.join(SORTS)}.", "invalid_sort")
    order = params.get("order") or ("asc" if sort == "name" else "desc")
    if order not in ("asc", "desc"):
        raise bad_request("order must be 'asc' or 'desc'.", "invalid_order")
    agents.sort(key=SORTS[sort], reverse=order == "desc")

    total = len(agents)
    offset = decode_offset_cursor(params.get("cursor"), MAX_AGENTS_LOADED)
    page = agents[offset : offset + limit]
    next_offset = offset + limit
    pagination = {
        "limit": limit,
        "total": total,
        "next_cursor": encode_cursor("off", next_offset) if next_offset < total else None,
    }
    return page, pagination, {"projects": projects, "statuses": statuses, "effective_statuses": effective_facet}


def get_agent(account_id: str, agent_id: str, prefs: dict[str, Any] | None = None) -> dict[str, Any]:
    if not AGENT_ID_RE.match(agent_id or ""):
        raise not_found("Agent not found.")
    item = db.agents_table().get_item(Key={"account_id": account_id, "agent_id": agent_id}).get("Item")
    if not item:
        raise not_found("Agent not found.")
    return public_agent(item, prefs)


# ---------------------------------------------------------------- messages


def _parse_range(params: dict[str, str]) -> tuple[datetime | None, datetime | None]:
    def parse(name: str) -> datetime | None:
        raw = params.get(name)
        if not raw:
            return None
        try:
            return parse_iso(raw)
        except ValueError as exc:
            raise bad_request(f"{name} must be an ISO-8601 timestamp.", "invalid_date") from exc

    start, end = parse("from"), parse("to")
    if start and end and start > end:
        raise bad_request("'from' must be earlier than 'to'.", "invalid_date")
    return start, end


def query_messages(
    account_id: str,
    params: dict[str, str],
    limit: int,
    agent_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Query messages newest-first (or oldest-first) with optional server-side filters.

    Text search (``q``) is evaluated by DynamoDB across the *entire* history of
    the selected scope, page by page; each request reads a bounded number of
    pages and returns a cursor to continue.
    """
    start, end = _parse_range(params)
    order = params.get("order") or "desc"
    if order not in ("asc", "desc"):
        raise bad_request("order must be 'asc' or 'desc'.", "invalid_order")
    q = (params.get("q") or "").strip().lower()
    if len(q) > MAX_TEXT_QUERY:
        raise bad_request(f"q must be at most {MAX_TEXT_QUERY} characters.", "invalid_query")
    project = (params.get("project") or "").strip()
    status = (params.get("status") or "").strip()
    cursor_mid = decode_message_cursor(params.get("cursor"))

    if agent_id is None and params.get("agent_id"):
        agent_id = params["agent_id"]
    if agent_id is not None and not AGENT_ID_RE.match(agent_id):
        raise bad_request("agent_id is invalid.", "invalid_agent_id")

    lower = ulid_time_bound(start, upper=False) if start else None
    upper = ulid_time_bound(end, upper=True) if end else None
    if agent_id:
        pk_name, pk_value, index = "agent_key", f"{account_id}#{agent_id}", AGENT_INDEX
    else:
        pk_name, pk_value, index = "account_id", account_id, None
    key_cond = Key(pk_name).eq(pk_value)
    if lower and upper:
        key_cond = key_cond & Key("message_id").between(lower, upper)
    elif lower:
        key_cond = key_cond & Key("message_id").gte(lower)
    elif upper:
        key_cond = key_cond & Key("message_id").lte(upper)

    filt = None
    for cond in (
        Attr("message_lc").contains(q) if q else None,
        Attr("project").eq(project) if project else None,
        Attr("status").eq(status) if status else None,
    ):
        if cond is not None:
            filt = cond if filt is None else filt & cond

    kwargs: dict[str, Any] = {
        "KeyConditionExpression": key_cond,
        "ScanIndexForward": order == "asc",
        "Limit": max(limit, 50) if filt is not None else limit + 1,
    }
    if index:
        kwargs["IndexName"] = index
    if filt is not None:
        kwargs["FilterExpression"] = filt
    if cursor_mid:
        start_key = {"account_id": account_id, "message_id": cursor_mid}
        if index:
            start_key["agent_key"] = pk_value
        kwargs["ExclusiveStartKey"] = start_key

    table = db.messages_table()
    results: list[dict[str, Any]] = []
    next_cursor: str | None = None
    pages = 0
    exhausted = False
    while True:
        resp = table.query(**kwargs)
        pages += 1
        for item in resp.get("Items", []):
            if item.get("account_id") != account_id:
                continue  # defence in depth
            if len(results) == limit:
                next_cursor = encode_cursor("msg", results[-1]["message_id"])
                break
            results.append(item)
        if next_cursor:
            break
        last = resp.get("LastEvaluatedKey")
        if not last:
            exhausted = True
            break
        if len(results) == limit:
            next_cursor = encode_cursor("msg", results[-1]["message_id"])
            break
        if pages >= MAX_PAGES_PER_REQUEST:
            # Bounded work per request: continue from the last evaluated position.
            next_cursor = encode_cursor("msg", last["message_id"])
            break
        kwargs["ExclusiveStartKey"] = last

    pagination = {
        "limit": limit,
        "next_cursor": next_cursor,
        "search_scope": "server" if filt is not None else None,
        "scan_complete": exhausted,
    }
    return [public_message(i) for i in results], pagination


def list_executions(account_id: str, agent_id: str, limit: int = 50) -> list[dict[str, Any]]:
    from shared.platform_keys import agent_partition

    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(agent_partition(account_id, agent_id)) & Key("sk").begins_with("EXEC#"),
    )
    items = [i for i in resp.get("Items", []) if i.get("account_id") == account_id]
    items.sort(key=lambda i: i.get("updated_at") or "", reverse=True)
    out = []
    for i in items[:limit]:
        out.append(
            {
                "execution_key": i["sk"][5:],
                "session_id": i.get("session_id"),
                "assignment": i.get("assignment"),
                "status": i.get("status"),
                "reported_status": i.get("reported_status"),
                "started_at": i.get("started_at"),
                "completed_at": i.get("completed_at"),
                "updated_at": i.get("updated_at"),
                "last_message": i.get("last_message"),
                "hostname": i.get("hostname"),
                "project_ids": sorted(i.get("project_ids") or []),
                "git": _data(i.get("git_json")),
                "ai": _data(i.get("ai_json")),
            }
        )
    return out


def get_message(account_id: str, message_id: str) -> dict[str, Any]:
    if not is_ulid(message_id):
        raise not_found("Message not found.")
    item = db.messages_table().get_item(Key={"account_id": account_id, "message_id": message_id}).get("Item")
    if not item:
        raise not_found("Message not found.")
    return public_message(item)


def count_messages_since(account_id: str, since: datetime) -> tuple[int, bool]:
    """Exact count of messages since ``since`` (bounded; returns capped flag)."""
    table = db.messages_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("account_id").eq(account_id)
        & Key("message_id").gte(ulid_time_bound(since, upper=False)),
        "Select": "COUNT",
    }
    total = 0
    for _ in range(COUNT_PAGE_CAP):
        resp = table.query(**kwargs)
        total += resp.get("Count", 0)
        if "LastEvaluatedKey" not in resp:
            return total, False
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return total, True


def dashboard_summary(
    account_id: str,
    freshness_minutes: int,
    today_start: datetime | None,
    active_keys: int,
    prefs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    current = now()
    agents = load_agents(account_id, prefs)
    threshold = current - timedelta(minutes=freshness_minutes)
    recent, stale = 0, 0
    for agent in agents:
        last = agent.get("last_reported_at")
        if last and parse_iso(last) >= threshold:
            agent["freshness"] = "recent"
            recent += 1
        else:
            agent["freshness"] = "stale"
            stale += 1
    if today_start is None or today_start > current or today_start < current - timedelta(hours=48):
        today_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    today, today_capped = count_messages_since(account_id, today_start)
    last24, last24_capped = count_messages_since(account_id, current - timedelta(hours=24))
    recent_messages, _ = query_messages(account_id, {}, 10)
    agents.sort(key=lambda a: a.get("last_reported_at") or "", reverse=True)
    return {
        "generated_at": current.isoformat(),
        "freshness_minutes": freshness_minutes,
        "totals": {
            "agents": len(agents),
            "recently_reporting": recent,
            "not_recently_reporting": stale,
            "messages_today": today,
            "messages_today_capped": today_capped,
            "messages_last_24h": last24,
            "messages_last_24h_capped": last24_capped,
            "active_api_keys": active_keys,
        },
        "today_start": today_start.isoformat(),
        "recent_messages": recent_messages,
        "agents": agents[:500],
        "agents_truncated": len(agents) > 500,
    }
