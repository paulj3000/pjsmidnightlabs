"""Notification Manager v2 dashboard routes (merged through ``rules.api.ROUTES``).

``GET /v1/notifications`` and ``POST /v1/notifications/{notificationId}/dismiss`` stay in
``dashboard.handler`` (v0.3) and now include stored notifications (see ``service``).
"""

from __future__ import annotations

from activity.service import record_audit
from shared.responses import ok

from . import store
from .email_api import ROUTES as EMAIL_ROUTES


def read_route(ctx):
    return ok(store.mark_read(ctx.account_id, ctx.path("notificationId"), ctx.actor))


def read_all_route(ctx):
    return ok(store.mark_all_read(ctx.account_id, ctx.actor))


def get_preferences_route(ctx):
    return ok(store.get_preferences(ctx.account_id))


def put_preferences_route(ctx):
    ctx.require_active()
    prefs = store.update_preferences(ctx.account_id, ctx.json_body(), ctx.actor)
    record_audit(
        ctx.account_id,
        ctx.actor,
        "notifications.preferences_updated",
        "notification_preferences",
        None,
        {"muted_types": prefs["muted_types"][:20], "min_severity": prefs["min_severity"]},
    )
    return ok(prefs)


ROUTES: dict = {
    "POST /v1/notifications/{notificationId}/read": read_route,
    "POST /v1/notifications/read-all": read_all_route,
    "GET /v1/notifications/preferences": get_preferences_route,
    "PUT /v1/notifications/preferences": put_preferences_route,
    **EMAIL_ROUTES,
}
