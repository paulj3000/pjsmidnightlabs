"""Stored notifications (Notification Manager v2).

v0.3 notifications are *computed* "needs attention" warnings (see ``service``). v0.5 adds *stored*
notifications that subsystems create through :func:`notify` (job started/failed, host offline,
rule notifications …). Both kinds are merged into ``GET /v1/notifications``.

Keys (pml-platform), one partition per account::

    pk = ACCT#<account_id>#NTF
    sk = N#<ulid>               stored notification (TTL 90 days)
    sk = NTFKEY#<sha256>        dedupe guard: one notification per key per 1-hour window (TTL)
    sk = NTFRATE#<YYYYMMDDHH>   flood counter: at most FLOOD_CAP stored per account per hour (TTL)
    sk = NTFIDEM#<sha256>       idempotency guard (TTL 90 days): written in one transaction with the
                                notification, so a retried producer gets the same notification back
    sk = PREFS                  NotificationPreferences
    sk = EMAIL*                 optional email delivery (settings, queue, history: see ``email``)

Safeguards:

* Preferences (muted types, minimum severity) are applied when a notification is created (it is not
  stored at all) and again when the inbox is read (so a later mute also hides older items).
* Duplicate suppression: a ``dedupe_key`` is hashed into an ``NTFKEY#`` guard written with a
  conditional put; a second notification with the same key inside the window is dropped.
* Flood control: an atomic, conditional per-hour counter; above the cap new notifications are dropped.
* Idempotency: producers that may run more than once for the same fact (workflow-rule retries) pass an
  ``idempotency_key``; the notification and its guard are written in one transaction.
* All reads are bounded (``MAX_LOADED`` newest items); nothing scans.
* Email: when the owner configured Amazon SES and the account enabled email, the email queue entry is
  written in the same transaction as the notification (see ``email``); nothing is sent from here.

:func:`notify` is fail-safe: it never raises into the caller (a notification must never break the
write that triggered it) and returns the created notification or ``None`` when suppressed.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError

from shared import db
from shared.config import get_settings
from shared.errors import conflict, not_found, validation_error
from shared.ids import ulid
from shared.logs import get_logger, log
from shared.pagination import decode_offset_cursor, encode_cursor
from shared.timeutil import now, now_iso

logger = get_logger("notifications")

# Contract types (docs/orchestrator/api-contract.md, "Notifications v2") plus ``rule.notify``, the type
# used by a workflow rule's ``notify`` action when no more specific type applies. v0.5.1 adds
# ``agent.failed``, ``budget.warning``/``budget.exhausted`` (emitted by the budget workstream) and
# ``rule.failed`` (a workflow-rule execution was dead-lettered).
NOTIFICATION_TYPES = (
    "job.started",
    "job.completed",
    "job.failed",
    "agent.heartbeat_lost",
    "host.offline",
    "job.awaiting_approval",
    "job.recovery_required",
    "task.blocked",
    "task.ready_for_qa",
    "qa.failed",
    "defect.critical",
    "github.check_failed",
    "github.merge_conflict",
    "sync.failed",
    "milestone.at_risk",
    "rule.notify",
    "agent.failed",
    "budget.warning",  # v0.5.1 budgets: a warning threshold was crossed
    "budget.exhausted",  # v0.5.1 budgets: a budget is exhausted or a job was cancelled for a limit
    "rule.failed",
    "ai.report_ready",  # v0.6 AI Project Manager: a scheduled AI report was generated (opt-in schedules only)
    "ai.recommendation",  # v0.6: an AI report/recommendation an owner policy chose to notify about
)
SEVERITIES = ("info", "warning", "critical")
SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
# Accepted aliases (activity severities) -> stored severity.
SEVERITY_ALIASES = {"debug": "info", "success": "info", "info": "info", "warning": "warning", "error": "critical"}
# Stored severity -> the v0.3 ``Warning.severity`` vocabulary (keeps the frontend type compatible).
WARNING_SEVERITY = {"info": "info", "warning": "warning", "critical": "error"}
DEFAULT_PREFERENCES: dict[str, Any] = {"muted_types": [], "min_severity": "info", "email": False}

TTL_DAYS = 90
DEDUPE_WINDOW_SECONDS = 3600
FLOOD_CAP = 100  # stored notifications per account per hour
MAX_LOADED = 500  # newest stored notifications considered by any read
MAX_TITLE = 300
MAX_BODY = 2000
MAX_MUTED = 50
STORED_ID_RE = re.compile(r"^ntf_[0-9a-z]{26}$")
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TYPE_CODE_RE = re.compile(r"^[a-z][a-z0-9_.]{0,63}$")
STATUSES = ("all", "unread")
PREFS_SK = "PREFS"
ITEM_PREFIX = "N#"


def partition(account_id: str) -> str:
    return f"ACCT#{account_id}#NTF"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:40]


def _clip(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = "".join(ch for ch in str(value) if ch in "\n\t" or ord(ch) >= 32).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _safe_link(link: Any) -> str | None:
    """Only in-app paths (``/…``, never ``//host``) or https URLs; anything else is dropped."""
    if not isinstance(link, str) or not link or len(link) > 2048 or any(ord(c) < 33 for c in link):
        return None
    if link.startswith("/") and not link.startswith("//"):
        return link
    if link.startswith("https://"):
        return link
    return None


def normalize_severity(value: Any) -> str | None:
    return SEVERITY_ALIASES.get(value) if isinstance(value, str) else None


# ---------------------------------------------------------------- preferences


def get_preferences(account_id: str) -> dict[str, Any]:
    item = db.platform_table().get_item(Key={"pk": partition(account_id), "sk": PREFS_SK}).get("Item")
    prefs = dict(DEFAULT_PREFERENCES)
    if item:
        prefs.update(
            {
                "muted_types": list(item.get("muted_types") or []),
                "min_severity": item.get("min_severity") or "info",
                "email": bool(item.get("email", False)),
            }
        )
    prefs["version"] = int(item.get("version", 0)) if item else 0
    return prefs


def update_preferences(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    issues: list[dict[str, str]] = []
    allowed = {"muted_types", "min_severity", "email", "expected_version", "version"}
    for key in payload:
        if key not in allowed:
            issues.append({"field": str(key)[:64], "issue": "unknown field"})
    current = get_preferences(account_id)
    muted = payload.get("muted_types", current["muted_types"])
    if not isinstance(muted, list) or len(muted) > MAX_MUTED:
        issues.append({"field": "muted_types", "issue": f"must be a list of at most {MAX_MUTED} types"})
        muted = []
    else:
        for idx, entry in enumerate(muted):
            if not isinstance(entry, str) or not TYPE_CODE_RE.match(entry):
                issues.append({"field": f"muted_types[{idx}]", "issue": "must be a notification type"})
        muted = sorted({m for m in muted if isinstance(m, str)})
    min_severity = payload.get("min_severity", current["min_severity"])
    if min_severity not in SEVERITIES:
        issues.append({"field": "min_severity", "issue": "must be one of: " + ", ".join(SEVERITIES)})
    email = payload.get("email", False)
    if not isinstance(email, bool):
        issues.append({"field": "email", "issue": "must be a boolean"})
    elif email:
        issues.append({"field": "email", "issue": "email is configured separately: PUT /v1/notifications/email"})
    expected = payload.get("expected_version")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int) or expected < 0):
        issues.append({"field": "expected_version", "issue": "must be a non-negative integer"})
    if issues:
        raise validation_error(issues[:50])
    version = current["version"]
    if expected is not None and expected != version:
        raise conflict("The notification preferences were changed elsewhere. Reload and try again.", "version_conflict")
    item = {
        "pk": partition(account_id),
        "sk": PREFS_SK,
        "account_id": account_id,
        "muted_types": muted,
        "min_severity": min_severity,
        "email": False,
        "updated_at": now_iso(),
        "updated_by": actor[:200],
        "version": version + 1,
    }
    try:
        db.platform_table().put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(sk) OR version = :v",
            ExpressionAttributeValues={":v": version},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                "The notification preferences were changed elsewhere. Reload and try again.", "version_conflict"
            ) from exc
        raise
    _publish(account_id)
    return get_preferences(account_id)


def allowed_by_preferences(prefs: dict[str, Any], type_: str | None, severity: str | None) -> bool:
    if type_ and type_ in (prefs.get("muted_types") or []):
        return False
    minimum = SEVERITY_RANK.get(prefs.get("min_severity") or "info", 0)
    return SEVERITY_RANK.get(severity or "info", 0) >= minimum


# ---------------------------------------------------------------- creation


def _claim_dedupe(account_id: str, dedupe_key: str, at_epoch: int) -> bool:
    try:
        db.platform_table().put_item(
            Item={
                "pk": partition(account_id),
                "sk": "NTFKEY#" + _hash(dedupe_key),
                "account_id": account_id,
                "window_ends": at_epoch + DEDUPE_WINDOW_SECONDS,
                "expires_at": at_epoch + DEDUPE_WINDOW_SECONDS + 60,
            },
            ConditionExpression="attribute_not_exists(sk) OR window_ends <= :now",
            ExpressionAttributeValues={":now": at_epoch},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


def _claim_flood_slot(account_id: str, hour: str, at_epoch: int) -> bool:
    try:
        db.platform_table().update_item(
            Key={"pk": partition(account_id), "sk": f"NTFRATE#{hour}"},
            UpdateExpression="ADD n :one SET expires_at = :exp, account_id = :a",
            ConditionExpression="attribute_not_exists(n) OR n < :cap",
            ExpressionAttributeValues={":one": 1, ":cap": FLOOD_CAP, ":exp": at_epoch + 7200, ":a": account_id},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


def create_notification(
    account_id: str,
    type: str,
    severity: str,
    title: str,
    body: str | None = None,
    project_id: str | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
    *,
    origin: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any] | None:
    """Store one notification. Raises ``ValueError`` on bad input; returns None when suppressed.

    With ``idempotency_key`` a repeated call returns the notification the first call stored.
    """
    if not account_id:
        raise ValueError("account_id required")
    if type not in NOTIFICATION_TYPES:
        raise ValueError(f"unknown notification type {type!r}")
    level = normalize_severity(severity) or (severity if severity in SEVERITIES else None)
    if level is None:
        raise ValueError(f"unknown severity {severity!r}")
    clean_title = _clip(title, MAX_TITLE)
    if not clean_title:
        raise ValueError("title required")
    if project_id is not None and (not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id)):
        project_id = None
    prefs = get_preferences(account_id)
    if not allowed_by_preferences(prefs, type, level):
        return None
    if idempotency_key:
        existing = _idempotent_existing(account_id, idempotency_key)
        if existing is not None:
            return existing
    at = now()
    at_epoch = int(at.timestamp())
    if dedupe_key and not _claim_dedupe(account_id, f"{type}|{dedupe_key}", at_epoch):
        return None
    if not _claim_flood_slot(account_id, at.strftime("%Y%m%d%H"), at_epoch):
        log(logger, logging.WARNING, "notification flood cap reached", type=type)
        return None
    event_ulid = ulid(at)
    item: dict[str, Any] = {
        "pk": partition(account_id),
        "sk": ITEM_PREFIX + event_ulid,
        "account_id": account_id,
        "notification_id": "ntf_" + event_ulid.lower(),
        "type": type,
        "severity": level,
        "title": clean_title,
        "created_at": now_iso(),
        "read": False,
        "dismissed": False,
        "expires_at": at_epoch + TTL_DAYS * 86400,
    }
    optional = {
        "body": _clip(body, MAX_BODY),
        "project_id": project_id,
        "link": _safe_link(link),
        "dedupe_hash": _hash(dedupe_key) if dedupe_key else None,
        "origin": origin if origin in ("rule", "system") else None,
    }
    item.update({k: v for k, v in optional.items() if v is not None})
    extra: list[dict[str, Any]] = []
    if idempotency_key:
        extra.append(
            {
                "pk": partition(account_id),
                "sk": IDEM_PREFIX + _hash(idempotency_key),
                "account_id": account_id,
                "notification_sk": item["sk"],
                "expires_at": at_epoch + TTL_DAYS * 86400,
            }
        )
    extra.extend(_email_items(account_id, item))
    if not extra:
        db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    else:
        try:
            _transact_put([*extra, item])
        except ClientError as exc:
            if idempotency_key and exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                existing = _idempotent_existing(account_id, idempotency_key)
                if existing is not None:
                    return existing  # a concurrent producer with the same key won
            raise
    _publish(account_id)
    return public_notification(item)


IDEM_PREFIX = "NTFIDEM#"
_ser = TypeSerializer()


def _transact_put(items: list[dict[str, Any]]) -> None:
    table = get_settings().platform_table
    db.dynamodb_client().transact_write_items(TransactItems=[{"Put": _put(table, item)} for item in items])


def _put(table: str, item: dict[str, Any]) -> dict[str, Any]:
    always = item.get("_put_always")
    put: dict[str, Any] = {
        "TableName": table,
        "Item": {k: _ser.serialize(v) for k, v in item.items() if v is not None and k != "_put_always"},
    }
    if not always:
        put["ConditionExpression"] = "attribute_not_exists(sk)"
    return put


def _idempotent_existing(account_id: str, idempotency_key: str) -> dict[str, Any] | None:
    table = db.platform_table()
    guard = table.get_item(
        Key={"pk": partition(account_id), "sk": IDEM_PREFIX + _hash(idempotency_key)}, ConsistentRead=True
    ).get("Item")
    if not guard or guard.get("account_id") != account_id:
        return None
    item = table.get_item(Key={"pk": partition(account_id), "sk": guard["notification_sk"]}).get("Item")
    return public_notification(item) if item else {"notification_id": None, "duplicate": True}


def _email_items(account_id: str, item: dict[str, Any]) -> list[dict[str, Any]]:
    """Email queue/summary entries for this notification (empty unless SES is configured and enabled)."""
    try:
        from . import email

        return email.plan_delivery(account_id, item)
    except Exception:  # email is optional: never block the in-app notification
        logger.warning("email planning failed", exc_info=True)
        return []


def notify(
    account_id: str,
    type: str,
    severity: str,
    title: str,
    body: str | None = None,
    project_id: str | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
    **kwargs: Any,
) -> dict[str, Any] | None:
    """Create a stored notification. Never raises; returns the notification or None (suppressed/failed)."""
    try:
        return create_notification(
            account_id,
            type,
            severity,
            title,
            body=body,
            project_id=project_id,
            link=link,
            dedupe_key=dedupe_key,
            origin=kwargs.get("origin"),
            idempotency_key=kwargs.get("idempotency_key"),
        )
    except ValueError as exc:
        log(logger, logging.WARNING, "notification rejected", reason=str(exc)[:200])
    except (ClientError, BotoCoreError) as exc:
        log(logger, logging.WARNING, "notification store failed", error=type_name(exc))
    except Exception:  # never let a notification break the caller
        logger.exception("unexpected notification failure")
    return None


def type_name(exc: BaseException) -> str:
    return type(exc).__name__


def _publish(account_id: str) -> None:
    try:
        from realtime.service import publish

        publish(account_id, {"notifications"})
    except Exception:  # best-effort hint only
        logger.debug("realtime hint failed", exc_info=True)


# ---------------------------------------------------------------- reading


def public_notification(item: dict[str, Any]) -> dict[str, Any]:
    level = item.get("severity") or "info"
    link = item.get("link")
    return {
        "notification_id": item["notification_id"],
        "source": "stored",
        "type": item.get("type"),
        "code": item.get("type"),
        "severity": WARNING_SEVERITY.get(level, "info"),
        "notification_severity": level,
        "title": item.get("title"),
        "message": item.get("title"),
        "body": item.get("body"),
        "project_id": item.get("project_id"),
        "link": link,
        "url": link if isinstance(link, str) and link.startswith("https://") else None,
        "unread": not item.get("read", False),
        "read_at": item.get("read_at"),
        "created_at": item.get("created_at"),
    }


def _load(account_id: str) -> list[dict[str, Any]]:
    """Newest ``MAX_LOADED`` stored notifications (bounded; expired-but-not-yet-deleted ones dropped)."""
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(partition(account_id)) & Key("sk").begins_with(ITEM_PREFIX),
        "ScanIndexForward": False,
        "Limit": 100,
    }
    items: list[dict[str, Any]] = []
    cutoff = int(now().timestamp())
    while len(items) < MAX_LOADED:
        resp = table.query(**kwargs)
        for item in resp.get("Items", []):
            if item.get("account_id") == account_id and int(item.get("expires_at", cutoff + 1)) > cutoff:
                items.append(item)
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return items[:MAX_LOADED]


def parse_filters(params: dict[str, str] | None) -> dict[str, Any]:
    params = params or {}
    issues: list[dict[str, str]] = []
    project_id = (params.get("project_id") or "").strip() or None
    if project_id and not PROJECT_ID_RE.match(project_id):
        issues.append({"field": "project_id", "issue": "invalid project id"})
    severities: list[str] = []
    raw = (params.get("severity") or "").strip()
    if raw:
        for value in [v.strip() for v in raw.split(",") if v.strip()][:5]:
            if value not in SEVERITIES:
                issues.append({"field": "severity", "issue": "must be one of: " + ", ".join(SEVERITIES)})
                break
            severities.append(value)
    status = (params.get("status") or "all").strip() or "all"
    if status not in STATUSES:
        issues.append({"field": "status", "issue": "must be one of: " + ", ".join(STATUSES)})
    type_ = (params.get("type") or "").strip() or None
    if type_ and not TYPE_CODE_RE.match(type_):
        issues.append({"field": "type", "issue": "invalid type"})
    limit_raw = params.get("limit")
    limit = 100
    if limit_raw not in (None, ""):
        try:
            limit = int(limit_raw)
        except ValueError:
            limit = -1
        if not 1 <= limit <= 100:
            issues.append({"field": "limit", "issue": "must be an integer between 1 and 100"})
    if issues:
        raise validation_error(issues)
    offset = decode_offset_cursor(params.get("cursor"), MAX_LOADED)
    return {
        "project_id": project_id,
        "severities": severities,
        "status": status,
        "type": type_,
        "limit": limit,
        "offset": offset,
    }


def matches(public: dict[str, Any], filters: dict[str, Any], prefs: dict[str, Any]) -> bool:
    if not allowed_by_preferences(prefs, public.get("type"), public.get("notification_severity")):
        return False
    if filters["project_id"] and public.get("project_id") != filters["project_id"]:
        return False
    if filters["severities"] and public.get("notification_severity") not in filters["severities"]:
        return False
    if filters["status"] == "unread" and not public.get("unread"):
        return False
    return not (filters["type"] and public.get("type") != filters["type"])


def list_stored(account_id: str, filters: dict[str, Any], prefs: dict[str, Any]) -> dict[str, Any]:
    """Filtered stored notifications (dismissed ones hidden) + the unread count after preferences."""
    visible: list[dict[str, Any]] = []
    unread = 0
    for item in _load(account_id):
        if item.get("dismissed"):
            continue
        public = public_notification(item)
        counted = public["unread"] and allowed_by_preferences(prefs, public["type"], public["notification_severity"])
        if counted and (not filters["project_id"] or public.get("project_id") == filters["project_id"]):
            unread += 1
        if matches(public, filters, prefs):
            visible.append(public)
    start = filters["offset"]
    page = visible[start : start + filters["limit"]]
    next_cursor = encode_cursor("off", start + len(page)) if start + len(page) < len(visible) else None
    return {"items": page, "unread": unread, "total": len(visible), "next_cursor": next_cursor}


def _find(account_id: str, notification_id: str) -> dict[str, Any]:
    if not isinstance(notification_id, str) or not STORED_ID_RE.match(notification_id):
        raise not_found("Notification not found.")
    sk = ITEM_PREFIX + notification_id[4:].upper()
    item = db.platform_table().get_item(Key={"pk": partition(account_id), "sk": sk}).get("Item")
    if not item or item.get("account_id") != account_id:
        raise not_found("Notification not found.")
    return item


def _set_flags(account_id: str, sk: str, sets: dict[str, Any]) -> None:
    names = {f"#f{i}": k for i, k in enumerate(sets)}
    vals = {f":v{i}": v for i, v in enumerate(sets.values())}
    db.platform_table().update_item(
        Key={"pk": partition(account_id), "sk": sk},
        UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(sets))),
        ConditionExpression="attribute_exists(sk)",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=vals,
    )


def mark_read(account_id: str, notification_id: str, actor: str) -> dict[str, Any]:
    item = _find(account_id, notification_id)
    if not item.get("read"):
        at = now_iso()
        _set_flags(account_id, item["sk"], {"read": True, "read_at": at, "read_by": actor[:200]})
        item.update({"read": True, "read_at": at})
        _publish(account_id)
    return public_notification(item)


def mark_all_read(account_id: str, actor: str) -> dict[str, Any]:
    updated = 0
    at = now_iso()
    for item in _load(account_id):
        if item.get("read") or item.get("dismissed"):
            continue
        _set_flags(account_id, item["sk"], {"read": True, "read_at": at, "read_by": actor[:200]})
        updated += 1
    if updated:
        _publish(account_id)
    return {"updated": updated}


def dismiss_stored(account_id: str, notification_id: str, actor: str) -> dict[str, Any]:
    item = _find(account_id, notification_id)
    at = now_iso()
    _set_flags(
        account_id,
        item["sk"],
        {"dismissed": True, "dismissed_at": at, "read": True, "read_at": item.get("read_at") or at},
    )
    _publish(account_id)
    return {"notification_id": notification_id, "dismissed": True}


def is_stored_id(value: Any) -> bool:
    return isinstance(value, str) and bool(STORED_ID_RE.match(value))
