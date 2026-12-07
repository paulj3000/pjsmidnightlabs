"""Notifications inbox: the platform's "needs attention" warnings, with per-account dismissal.

Notifications are computed on request from the same correlation logic that used to feed the
dashboard's "Needs attention" panel; nothing is stored for them except dismissals. A notification's
id is a stable hash of its subject (warning code + agent/repository/pull request/branch), so a
dismissed item stays hidden while the same condition persists, and a *different* problem about the
same object (a new code) shows up again. Dismissals expire after ``DISMISS_TTL_DAYS``.

Keys (pml-platform): ``pk = ACCT#<account_id>``, ``sk = DISMISS#<notification_id>``.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from boto3.dynamodb.conditions import Key

from correlation import service as correlation
from shared import db
from shared.errors import not_found
from shared.platform_keys import acct
from shared.timeutil import now, now_iso

NOTIFICATION_ID_RE = re.compile(r"^ntf_[0-9a-f]{24}$")
DISMISS_PREFIX = "DISMISS#"
DISMISS_TTL_DAYS = 90
MAX_DISMISSALS_LOADED = 2000


def notification_id(warning: dict[str, Any]) -> str:
    about_github = warning.get("pr_number") is not None or warning.get("code") == "branch_inactive"
    subject = [
        warning.get("code"),
        None if about_github else warning.get("agent_id"),
        warning.get("repo_id"),
        warning.get("pr_number"),
        warning.get("branch"),
    ]
    digest = hashlib.sha256(json.dumps(subject, default=str).encode("utf-8")).hexdigest()
    return "ntf_" + digest[:24]


def _dismissed(account_id: str) -> set[str]:
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(acct(account_id)) & Key("sk").begins_with(DISMISS_PREFIX),
        "ProjectionExpression": "sk",
    }
    ids: set[str] = set()
    while len(ids) < MAX_DISMISSALS_LOADED:
        resp = table.query(**kwargs)
        ids.update(item["sk"][len(DISMISS_PREFIX) :] for item in resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return ids


def _current(account_id: str, prefs: dict[str, Any]) -> list[dict[str, Any]]:
    attention = correlation.platform_dashboard(account_id, prefs, {}).get("attention", [])
    return [{**w, "notification_id": notification_id(w)} for w in attention]


# Computed warning severity (activity vocabulary) -> notification severity (v2 vocabulary).
COMPUTED_SEVERITY = {"debug": "info", "info": "info", "success": "info", "warning": "warning", "error": "critical"}


def _computed_public(warning: dict[str, Any]) -> dict[str, Any]:
    """v0.3 item, unchanged, plus the additive v2 fields (``source``, ``type``, ``unread`` …)."""
    return {
        **warning,
        "source": "computed",
        "type": warning.get("code"),
        "notification_severity": COMPUTED_SEVERITY.get(warning.get("severity") or "info", "info"),
        "unread": True,
    }


def list_notifications(account_id: str, prefs: dict[str, Any], params: dict[str, str] | None = None) -> dict[str, Any]:
    """Computed (v0.3) warnings merged with stored (v2) notifications.

    Backward compatible: ``items``/``count``/``dismissed_count`` keep their meaning for computed
    warnings; stored notifications are appended (newest first) with additive fields. ``count`` is the
    inbox badge: undismissed computed warnings + unread stored notifications.
    """
    from . import store

    filters = store.parse_filters(params)
    ntf_prefs = store.get_preferences(account_id)
    items = _current(account_id, prefs)
    dismissed = _dismissed(account_id)
    visible = [w for w in items if w["notification_id"] not in dismissed]
    computed = [_computed_public(w) for w in visible]
    # Computed warnings have no project; a project filter shows stored notifications only.
    computed = [c for c in computed if not filters["project_id"] and store.matches(c, filters, ntf_prefs)]
    stored = store.list_stored(account_id, filters, ntf_prefs)
    # Computed warnings are always on the first page; the cursor pages through stored notifications.
    merged = (computed if not filters["offset"] else []) + stored["items"]
    return {
        "items": merged,
        "count": len(computed) + stored["unread"],
        "dismissed_count": len(items) - len(visible),
        "unread_count": len(computed) + stored["unread"],
        "computed_count": len(computed),
        "stored_count": stored["total"],
        "next_cursor": stored["next_cursor"],
    }


def dismiss(account_id: str, notification: str, actor: str) -> dict[str, Any]:
    from . import store

    if store.is_stored_id(notification):
        return store.dismiss_stored(account_id, notification, actor)
    if not isinstance(notification, str) or not NOTIFICATION_ID_RE.match(notification):
        raise not_found("Notification not found.")
    at = now()
    db.platform_table().put_item(
        Item={
            "pk": acct(account_id),
            "sk": DISMISS_PREFIX + notification,
            "account_id": account_id,
            "dismissed_at": now_iso(),
            "dismissed_by": actor[:200],
            "expires_at": int(at.timestamp()) + DISMISS_TTL_DAYS * 86400,
        }
    )
    from realtime.service import publish

    publish(account_id, {"notifications"})  # other open tabs refresh their inbox
    return {"notification_id": notification, "dismissed": True}
