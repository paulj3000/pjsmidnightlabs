"""Email notification dashboard routes (merged through ``notifications.api.ROUTES``).

The recipient is never read from the request: it is the signed-in owner's verified address (see ``email``).
"""

from __future__ import annotations

from activity.service import record_audit
from shared.auth import claims_from_event
from shared.pagination import parse_limit
from shared.responses import ok

from . import email


def _recipient(ctx):
    return email.verified_recipient(claims_from_event(ctx.event), ctx.account, ctx.principal.sub)


def get_email_route(ctx):
    return ok(email.public_settings(ctx.account_id))


def put_email_route(ctx):
    ctx.require_active()
    settings = email.update_settings(ctx.account_id, ctx.json_body(), ctx.actor, _recipient(ctx))
    record_audit(
        ctx.account_id,
        ctx.actor,
        "notifications.email_updated",
        "notification_email",
        None,
        {
            "enabled": settings["enabled"],
            "mode": settings["mode"],
            "min_severity": settings["min_severity"],
            "types": settings["types"][:20],
            "recipient_source": settings.get("recipient_source"),
        },
    )
    return ok(settings)


def put_email_project_route(ctx):
    ctx.require_active()
    project_id = ctx.path("projectId")
    settings = email.update_project(ctx.account_id, project_id, ctx.json_body(), ctx.actor)
    record_audit(
        ctx.account_id,
        ctx.actor,
        "notifications.email_project_updated",
        "project",
        project_id,
        settings["projects"].get(project_id) or {},
    )
    return ok(settings)


def delete_email_project_route(ctx):
    ctx.require_active()
    project_id = ctx.path("projectId")
    settings = email.delete_project(ctx.account_id, project_id, ctx.actor)
    record_audit(ctx.account_id, ctx.actor, "notifications.email_project_reset", "project", project_id)
    return ok(settings)


def deliveries_route(ctx):
    limit = parse_limit(ctx.params.get("limit"), default=50, maximum=100)
    items, next_cursor = email.list_deliveries(ctx.account_id, ctx.params, limit)
    return ok({"items": items}, pagination={"limit": limit, "next_cursor": next_cursor})


def test_email_route(ctx):
    ctx.require_active()
    result = email.enqueue_test(ctx.account_id, ctx.actor)
    record_audit(ctx.account_id, ctx.actor, "notifications.email_test_requested", "notification_email")
    return ok(result, status=202)


ROUTES: dict = {
    "GET /v1/notifications/email": get_email_route,
    "PUT /v1/notifications/email": put_email_route,
    "PUT /v1/notifications/email/projects/{projectId}": put_email_project_route,
    "DELETE /v1/notifications/email/projects/{projectId}": delete_email_project_route,
    "GET /v1/notifications/email/deliveries": deliveries_route,
    "POST /v1/notifications/email/test": test_email_route,
}
