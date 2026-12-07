"""Optional email notifications through Amazon SES: owner configuration, account settings, queueing, history.

Email is **disabled by default** and stays unavailable until the platform owner configures an SES identity
(``PML_EMAIL_SENDER`` + ``PML_EMAIL_IDENTITY_ARN``; see docs/notifications/email.md). Without it the status is
``not_configured`` and nothing is queued or sent. Nothing here assumes SES production access or a verified
identity: the owner verifies the identity and requests production access in the AWS console.

Recipient: only the account owner's own email address, captured server-side when the owner saves the email
settings: the ``email`` claim of the Cognito token when ``email_verified`` is true, otherwise the address stored
on the account at confirmed sign-up (Cognito PostConfirmation). A client can never supply an address.

Keys (pml-platform, partition ``ACCT#<account_id>#NTF``, next to the stored notifications)::

    sk = EMAILCFG                         EmailSettings (versioned)
    sk = EMAILQ#<ulid>                    immediate delivery queued in the notification's transaction (TTL 7 d)
                                          gsi1pk = EMAILDUE#<shard>, gsi1sk = <due_at>#<account_id>#<ulid>
    sk = EMAILSUMITEM#<YYYYMMDD>#<ulid>   entry of the daily summary (TTL 7 d)
    sk = EMAILSUMDAY#<YYYYMMDD>           daily summary marker; gsi1pk = EMAILSUM#<shard>, gsi1sk = <YYYYMMDD>#<account>
    sk = EMAILKEY#<sha256>                duplicate-suppression window (TTL)
    sk = EMAILRATE#H#<YYYYMMDDHH> / EMAILRATE#D#<YYYYMMDD>   rate-limit counters (TTL)
    sk = EMAILLOG#<ulid>                  delivery history (TTL ``PML_EMAIL_HISTORY_DAYS``, default 30)

Sending happens only in the email worker (``email_worker``), the one function with ``ses:SendEmail``.
"""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from shared import db
from shared.errors import ApiError, conflict, validation_error
from shared.ids import ulid
from shared.pagination import decode_cursor, encode_cursor
from shared.timeutil import iso, now, now_iso

# Notification types that can be emailed (the owner-approved list; everything else is in-app only).
EMAIL_TYPES = (
    "agent.failed",
    "agent.heartbeat_lost",
    "host.offline",
    "job.failed",
    "job.recovery_required",
    "job.awaiting_approval",
    "task.blocked",
    "task.ready_for_qa",
    "defect.critical",
    "github.check_failed",
    "github.merge_conflict",
    "budget.warning",
    "budget.exhausted",
    "sync.failed",
    "rule.failed",
    "ai.report_ready",
)
EMAIL_TYPE_LABELS = {
    "agent.failed": "Agent failure",
    "agent.heartbeat_lost": "Agent heartbeat lost",
    "host.offline": "Host offline",
    "job.failed": "Job failure",
    "job.recovery_required": "Job recovery required",
    "job.awaiting_approval": "Job awaiting approval",
    "task.blocked": "Task blocked",
    "task.ready_for_qa": "Task ready for QA",
    "defect.critical": "Critical QA defect",
    "github.check_failed": "GitHub build failure",
    "github.merge_conflict": "Merge conflict",
    "budget.warning": "Budget threshold exceeded",
    "budget.exhausted": "Budget exhausted",
    "sync.failed": "External sync failure",
    "rule.failed": "Workflow rule failure",
    "ai.report_ready": "AI report ready",
}
SEVERITIES = ("info", "warning", "critical")
SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
MODES = ("immediate", "daily_summary")
DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "min_severity": "warning",
    "types": list(EMAIL_TYPES),
    "mode": "immediate",
    "projects": {},
}
SETTINGS_FIELDS = {"enabled", "min_severity", "types", "mode", "expected_version"}
PROJECT_FIELDS = {"enabled", "min_severity", "mode"}
MAX_PROJECT_OVERRIDES = 100
DUE_SHARDS = 4
QUEUE_TTL_SECONDS = 7 * 86400
DUPLICATE_WINDOW_SECONDS = 6 * 3600
EMAIL_RE = re.compile(r"^[^@\s<>\"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")
IDENTITY_ARN_RE = re.compile(r"^arn:aws[a-z-]*:ses:[a-z0-9-]+:\d{12}:identity/[^\s]{3,320}$")
CFG_SK = "EMAILCFG"
QUEUE_PREFIX = "EMAILQ#"
SUM_ITEM_PREFIX = "EMAILSUMITEM#"
SUM_DAY_PREFIX = "EMAILSUMDAY#"
LOG_PREFIX = "EMAILLOG#"
CONFLICT_MESSAGE = "The email settings were changed elsewhere. Reload and try again."


def partition(account_id: str) -> str:
    return f"ACCT#{account_id}#NTF"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:40]


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int((os.environ.get(name) or "").strip() or default)
    except ValueError:
        return default
    return max(low, min(high, value))


# ---------------------------------------------------------------- owner configuration (environment)


def owner_config() -> dict[str, Any]:
    """The platform owner's SES configuration. ``configured`` is False unless sender and identity ARN are set."""
    sender = (os.environ.get("PML_EMAIL_SENDER") or "").strip()
    arn = (os.environ.get("PML_EMAIL_IDENTITY_ARN") or "").strip()
    address = sender.rsplit("<", 1)[-1].rstrip(">").strip() if sender else ""
    configured = bool(sender and arn and EMAIL_RE.match(address) and IDENTITY_ARN_RE.match(arn))
    return {
        "configured": configured,
        "sender": sender if configured else None,
        "sender_address": address if configured else None,
        "identity_arn": arn if configured else None,
        "app_base_url": (os.environ.get("PML_APP_BASE_URL") or "").strip().rstrip("/") or None,
        "hourly_limit": _int_env("PML_EMAIL_HOURLY_LIMIT", 20, 1, 1000),
        "daily_limit": _int_env("PML_EMAIL_DAILY_LIMIT", 100, 1, 10000),
        "history_days": _int_env("PML_EMAIL_HISTORY_DAYS", 30, 1, 365),
    }


def mask(address: str | None) -> str | None:
    if not address or "@" not in address:
        return None
    local, domain = address.split("@", 1)
    return (local[:1] + "***@" + domain) if local else "***@" + domain


# ---------------------------------------------------------------- account settings


def _load(account_id: str) -> dict[str, Any] | None:
    return (
        db.platform_table().get_item(Key={"pk": partition(account_id), "sk": CFG_SK}, ConsistentRead=True).get("Item")
    )


def _settings_from(item: dict[str, Any] | None) -> dict[str, Any]:
    out = {
        k: (list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v))
        for k, v in DEFAULT_SETTINGS.items()
    }
    if item:
        for key in ("enabled", "min_severity", "types", "mode", "projects"):
            if key in item:
                out[key] = item[key]
        out["types"] = [t for t in out["types"] if t in EMAIL_TYPES]
        out["recipient"] = item.get("recipient")
        out["recipient_source"] = item.get("recipient_source")
        out["recipient_set_at"] = item.get("recipient_set_at")
        out["updated_at"] = item.get("updated_at")
    out["version"] = int(item.get("version", 0)) if item else 0
    return out


def status_of(settings: dict[str, Any], config: dict[str, Any] | None = None) -> str:
    config = config or owner_config()
    if not config["configured"]:
        return "not_configured"
    if not settings.get("enabled"):
        return "disabled"
    if not settings.get("recipient"):
        return "recipient_missing"
    return "enabled"


def public_settings(account_id: str, item: dict[str, Any] | None = None, *, loaded: bool = False) -> dict[str, Any]:
    settings = _settings_from(item if loaded else _load(account_id))
    config = owner_config()
    recipient = settings.pop("recipient", None)
    return {
        **settings,
        "status": status_of({**settings, "recipient": recipient}, config),
        "configured": config["configured"],
        "sender": config["sender_address"],
        "recipient_masked": mask(recipient),
        "recipient": recipient,
        "available_types": [{"type": t, "label": EMAIL_TYPE_LABELS[t]} for t in EMAIL_TYPES],
        "limits": {"per_hour": config["hourly_limit"], "per_day": config["daily_limit"]},
        "history_days": config["history_days"],
    }


def verified_recipient(claims: dict[str, Any], account: dict[str, Any], sub: str) -> tuple[str, str] | None:
    """The owner's verified address: never taken from the request body."""
    email = claims.get("email")
    if (
        isinstance(email, str)
        and EMAIL_RE.match(email)
        and (claims.get("email_verified") is True or str(claims.get("email_verified")).lower() == "true")
    ):
        return email, "cognito_verified_claim"
    stored = account.get("email")
    if isinstance(stored, str) and EMAIL_RE.match(stored) and account.get("cognito_sub") == sub:
        # Written by the Cognito PostConfirmation trigger after Cognito verified the address at sign-up.
        return stored, "cognito_signup"
    return None


def _check_severity(value: Any, field: str, issues: list[dict[str, str]], *, nullable: bool = False) -> None:
    if value is None and nullable:
        return
    if value not in SEVERITIES:
        issues.append({"field": field, "issue": "must be one of: " + ", ".join(SEVERITIES)})


def _check_mode(value: Any, field: str, issues: list[dict[str, str]], *, nullable: bool = False) -> None:
    if value is None and nullable:
        return
    if value not in MODES:
        issues.append({"field": field, "issue": "must be one of: " + ", ".join(MODES)})


def _write(account_id: str, item: dict[str, Any], version: int) -> None:
    try:
        db.platform_table().put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(sk) OR version = :v",
            ExpressionAttributeValues={":v": version},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                "The email settings were changed elsewhere. Reload and try again.", "version_conflict"
            ) from exc
        raise


def update_settings(account_id: str, payload: Any, actor: str, recipient: tuple[str, str] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    issues: list[dict[str, str]] = []
    for key in payload:
        if key in ("recipient", "to", "email", "address"):
            issues.append({"field": str(key), "issue": "the recipient is always your verified account email"})
        elif key not in SETTINGS_FIELDS:
            issues.append({"field": str(key)[:64], "issue": "unknown field"})
    current_item = _load(account_id)
    current = _settings_from(current_item)
    enabled = payload.get("enabled", current["enabled"])
    if not isinstance(enabled, bool):
        issues.append({"field": "enabled", "issue": "must be a boolean"})
    min_severity = payload.get("min_severity", current["min_severity"])
    _check_severity(min_severity, "min_severity", issues)
    mode = payload.get("mode", current["mode"])
    _check_mode(mode, "mode", issues)
    types = payload.get("types", current["types"])
    if not isinstance(types, list) or len(types) > len(EMAIL_TYPES):
        issues.append({"field": "types", "issue": "must be a list of email notification types"})
        types = []
    else:
        for idx, entry in enumerate(types):
            if entry not in EMAIL_TYPES:
                issues.append({"field": f"types[{idx}]", "issue": "must be one of: " + ", ".join(EMAIL_TYPES)})
        types = [t for t in EMAIL_TYPES if t in types]
    expected = payload.get("expected_version")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int) or expected < 0):
        issues.append({"field": "expected_version", "issue": "must be a non-negative integer"})
    if issues:
        raise validation_error(issues[:50])
    config = owner_config()
    if enabled and not config["configured"]:
        raise ApiError(
            409,
            "email_not_configured",
            "Email delivery is not configured for this platform. The owner must configure an Amazon SES identity.",
        )
    if enabled and recipient is None:
        raise ApiError(
            409,
            "recipient_not_verified",
            "Your account has no verified email address. Sign in again after verifying your email.",
        )
    version = current["version"]
    if expected is not None and expected != version:
        raise conflict(CONFLICT_MESSAGE, "version_conflict")
    at = now_iso()
    item: dict[str, Any] = {
        "pk": partition(account_id),
        "sk": CFG_SK,
        "account_id": account_id,
        "enabled": enabled,
        "min_severity": min_severity,
        "types": types,
        "mode": mode,
        "projects": current["projects"],
        "updated_at": at,
        "updated_by": actor[:200],
        "version": version + 1,
    }
    if recipient is not None:
        # Re-captured on every save so a changed (and re-verified) Cognito address is picked up.
        item.update({"recipient": recipient[0], "recipient_source": recipient[1], "recipient_set_at": at})
    elif current_item and current_item.get("recipient"):
        for key in ("recipient", "recipient_source", "recipient_set_at"):
            if current_item.get(key):
                item[key] = current_item[key]
    _write(account_id, item, version)
    return public_settings(account_id, item, loaded=True)


def update_project(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    from qa.common import require_project

    require_project(account_id, project_id)  # foreign / malformed -> 404
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    issues: list[dict[str, str]] = []
    for key in payload:
        if key not in PROJECT_FIELDS and key != "expected_version":
            issues.append({"field": str(key)[:64], "issue": "unknown field"})
    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        issues.append({"field": "enabled", "issue": "must be a boolean"})
    _check_severity(payload.get("min_severity"), "min_severity", issues, nullable=True)
    _check_mode(payload.get("mode"), "mode", issues, nullable=True)
    if issues:
        raise validation_error(issues[:50])
    item = _load(account_id)
    current = _settings_from(item)
    expected = payload.get("expected_version")
    if expected is not None and expected != current["version"]:
        raise conflict(CONFLICT_MESSAGE, "version_conflict")
    projects = dict(current["projects"] or {})
    if project_id not in projects and len(projects) >= MAX_PROJECT_OVERRIDES:
        raise ApiError(409, "too_many_overrides", f"At most {MAX_PROJECT_OVERRIDES} project overrides.")
    override: dict[str, Any] = {"enabled": enabled}
    if payload.get("min_severity"):
        override["min_severity"] = payload["min_severity"]
    if payload.get("mode"):
        override["mode"] = payload["mode"]
    projects[project_id] = override
    return _save_projects(account_id, item, current, projects, actor)


def delete_project(account_id: str, project_id: str, actor: str) -> dict[str, Any]:
    from qa.common import require_project

    require_project(account_id, project_id)
    item = _load(account_id)
    current = _settings_from(item)
    projects = dict(current["projects"] or {})
    projects.pop(project_id, None)
    return _save_projects(account_id, item, current, projects, actor)


def _save_projects(account_id, item, current, projects, actor) -> dict[str, Any]:
    new_item = dict(item) if item else {"pk": partition(account_id), "sk": CFG_SK, "account_id": account_id}
    for key in ("enabled", "min_severity", "types", "mode"):
        new_item.setdefault(key, current[key])
    new_item.update(
        {"projects": projects, "updated_at": now_iso(), "updated_by": actor[:200], "version": current["version"] + 1}
    )
    _write(account_id, new_item, current["version"])
    return public_settings(account_id, new_item, loaded=True)


# ---------------------------------------------------------------- planning (called inside notification creation)


def effective(settings: dict[str, Any], project_id: str | None) -> dict[str, Any] | None:
    """Effective account + project preferences, or None when email is off for this project."""
    override = (settings.get("projects") or {}).get(project_id) if project_id else None
    if override and not override.get("enabled", True):
        return None
    return {
        "min_severity": (override or {}).get("min_severity") or settings.get("min_severity") or "warning",
        "mode": (override or {}).get("mode") or settings.get("mode") or "immediate",
    }


def plan_delivery(account_id: str, notification: dict[str, Any]) -> list[dict[str, Any]]:
    """Items to write in the notification's transaction. Empty unless configured, enabled and wanted."""
    if not owner_config()["configured"]:
        return []  # zero cost when the owner has not configured SES
    ntype = notification.get("type")
    if ntype not in EMAIL_TYPES:
        return []
    settings = _settings_from(_load(account_id))
    if status_of(settings) != "enabled" or ntype not in settings["types"]:
        return []
    eff = effective(settings, notification.get("project_id"))
    if eff is None:
        return []
    if SEVERITY_RANK.get(notification.get("severity") or "info", 0) < SEVERITY_RANK.get(eff["min_severity"], 1):
        return []
    at = now()
    at_epoch = int(at.timestamp())
    entry_id = ulid(at)
    payload = {
        "account_id": account_id,
        "notification_id": notification.get("notification_id"),
        "type": ntype,
        "severity": notification.get("severity"),
        "title": notification.get("title"),
        "body": notification.get("body"),
        "link": notification.get("link"),
        "project_id": notification.get("project_id"),
        "dedupe_hash": notification.get("dedupe_hash"),
        "created_at": iso(at),
        "expires_at": at_epoch + QUEUE_TTL_SECONDS,
    }
    if eff["mode"] == "daily_summary":
        day = at.strftime("%Y%m%d")
        return [
            {**payload, "pk": partition(account_id), "sk": f"{SUM_ITEM_PREFIX}{day}#{entry_id}"},
            {
                # One marker per account and day (written unconditionally: the daily job finds it in gsi1).
                "pk": partition(account_id),
                "sk": f"{SUM_DAY_PREFIX}{day}",
                "account_id": account_id,
                "day": day,
                "gsi1pk": f"EMAILSUM#{_shard(account_id)}",
                "gsi1sk": f"{day}#{account_id}",
                "expires_at": at_epoch + QUEUE_TTL_SECONDS,
                "_put_always": True,
            },
        ]
    return [
        {
            **payload,
            "pk": partition(account_id),
            "sk": QUEUE_PREFIX + entry_id,
            "kind": "immediate",
            "attempts": 0,
            "gsi1pk": f"EMAILDUE#{_shard(account_id)}",
            "gsi1sk": f"{iso(at)}#{account_id}#{entry_id}",
        }
    ]


def _shard(account_id: str) -> int:
    return sum(account_id.encode()) % DUE_SHARDS


def enqueue_test(account_id: str, actor: str) -> dict[str, Any]:
    settings = _settings_from(_load(account_id))
    status = status_of(settings)
    if status != "enabled":
        raise ApiError(409, "email_" + status, "Enable email notifications first (status: " + status + ").")
    at = now()
    entry_id = ulid(at)
    db.platform_table().put_item(
        Item={
            "pk": partition(account_id),
            "sk": QUEUE_PREFIX + entry_id,
            "account_id": account_id,
            "kind": "test",
            "type": "test",
            "severity": "info",
            "title": "Test email from PJS Midnight Labs",
            "body": "Email notifications are working for your account.",
            "requested_by": actor[:200],
            "attempts": 0,
            "created_at": iso(at),
            "gsi1pk": f"EMAILDUE#{_shard(account_id)}",
            "gsi1sk": f"{iso(at)}#{account_id}#{entry_id}",
            "expires_at": int(at.timestamp()) + QUEUE_TTL_SECONDS,
        },
        ConditionExpression="attribute_not_exists(sk)",
    )
    return {"queued": True, "delivery": "within about a minute (the email worker runs every minute)"}


# ---------------------------------------------------------------- delivery history


def record_delivery(
    account_id: str,
    *,
    kind: str,
    status: str,
    subject: str | None,
    recipient: str | None,
    reason: str | None = None,
    entry: dict[str, Any] | None = None,
    message_id: str | None = None,
    count: int | None = None,
) -> None:
    config = owner_config()
    at = now()
    delivery_id = ulid(at)
    item = {
        "pk": partition(account_id),
        "sk": LOG_PREFIX + delivery_id,
        "account_id": account_id,
        "delivery_id": "eml_" + delivery_id.lower(),
        "at": iso(at),
        "kind": kind,
        "status": status,
        "reason": reason,
        "subject": (subject or "")[:200] or None,
        "recipient_masked": mask(recipient),
        "type": (entry or {}).get("type"),
        "severity": (entry or {}).get("severity"),
        "project_id": (entry or {}).get("project_id"),
        "notification_id": (entry or {}).get("notification_id"),
        "message_id": message_id,
        "count": count,
        "expires_at": int(at.timestamp()) + config["history_days"] * 86400,
    }
    db.platform_table().put_item(Item={k: v for k, v in item.items() if v is not None})


def list_deliveries(account_id: str, params: dict[str, str], limit: int) -> tuple[list[dict[str, Any]], str | None]:
    position = decode_cursor(params.get("cursor"), "eml")
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(partition(account_id)) & Key("sk").begins_with(LOG_PREFIX),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if position is not None:
        if not isinstance(position, str) or not position.startswith(LOG_PREFIX) or len(position) > 80:
            raise ApiError(400, "invalid_cursor", "Invalid pagination cursor.")
        kwargs["ExclusiveStartKey"] = {"pk": partition(account_id), "sk": position}
    resp = db.platform_table().query(**kwargs)
    cutoff = int(now().timestamp())
    items = [
        {k: v for k, v in i.items() if k not in {"pk", "sk", "account_id", "expires_at"}}
        for i in resp.get("Items", [])
        if i.get("account_id") == account_id and int(i.get("expires_at", cutoff + 1)) > cutoff
    ]
    next_cursor = (
        encode_cursor("eml", resp["Items"][-1]["sk"]) if resp.get("LastEvaluatedKey") and resp.get("Items") else None
    )
    return items, next_cursor


# ---------------------------------------------------------------- safeguards used by the worker


def claim_duplicate_window(account_id: str, key: str, at_epoch: int) -> bool:
    """False when the same email (type + subject/dedupe key) was already sent inside the window."""
    try:
        db.platform_table().put_item(
            Item={
                "pk": partition(account_id),
                "sk": "EMAILKEY#" + _hash(key),
                "account_id": account_id,
                "window_ends": at_epoch + DUPLICATE_WINDOW_SECONDS,
                "expires_at": at_epoch + DUPLICATE_WINDOW_SECONDS + 60,
            },
            ConditionExpression="attribute_not_exists(sk) OR window_ends <= :now",
            ExpressionAttributeValues={":now": at_epoch},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


def claim_rate_slot(account_id: str) -> str | None:
    """Atomic hourly and daily counters. Returns None when allowed, else the limit that was hit."""
    config = owner_config()
    at = now()
    epoch = int(at.timestamp())
    for sk, cap, ttl, name in (
        (f"EMAILRATE#H#{at.strftime('%Y%m%d%H')}", config["hourly_limit"], 7200, "hourly_limit"),
        (f"EMAILRATE#D#{at.strftime('%Y%m%d')}", config["daily_limit"], 2 * 86400, "daily_limit"),
    ):
        try:
            db.platform_table().update_item(
                Key={"pk": partition(account_id), "sk": sk},
                UpdateExpression="ADD n :one SET expires_at = :exp, account_id = :a",
                ConditionExpression="attribute_not_exists(n) OR n < :cap",
                ExpressionAttributeValues={":one": 1, ":cap": cap, ":exp": epoch + ttl, ":a": account_id},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return name
            raise
    return None


def settings_for_send(account_id: str) -> dict[str, Any]:
    return _settings_from(_load(account_id))


def get_queue_item(account_id: str, sk: str) -> dict[str, Any] | None:
    item = db.platform_table().get_item(Key={"pk": partition(account_id), "sk": sk}, ConsistentRead=True).get("Item")
    if not item or item.get("account_id") != account_id:
        return None
    return item
