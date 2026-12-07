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


def list_notifications(account_id: str, prefs: dict[str, Any]) -> dict[str, Any]:
    items = _current(account_id, prefs)
    dismissed = _dismissed(account_id)
    visible = [w for w in items if w["notification_id"] not in dismissed]
    return {"items": visible, "count": len(visible), "dismissed_count": len(items) - len(visible)}


def dismiss(account_id: str, notification: str, actor: str) -> dict[str, Any]:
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
