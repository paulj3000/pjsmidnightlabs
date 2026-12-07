"""Workflow rules and recommendations dashboard routes (+ Notification Manager v2 routes).

Every route takes the account from the verified token only; malformed or foreign ids are 404.
"""

from __future__ import annotations

from notifications.api import ROUTES as NOTIFICATION_ROUTES
from shared.pagination import parse_limit
from shared.responses import ok

from . import catalogue, engine, runner, store

RULE_BODY_BYTES = 8192


def list_rules_route(ctx):
    return ok({"items": store.list_rules(ctx.account_id, ctx.params)})


def create_rule_route(ctx):
    ctx.require_active()
    return ok(store.create_rule(ctx.account_id, ctx.json_body(max_bytes=RULE_BODY_BYTES), ctx.actor), status=201)


def get_rule_route(ctx):
    return ok(store.public_rule(store.get_rule_item(ctx.account_id, ctx.path("ruleId"))))


def update_rule_route(ctx):
    ctx.require_active()
    return ok(
        store.update_rule(ctx.account_id, ctx.path("ruleId"), ctx.json_body(max_bytes=RULE_BODY_BYTES), ctx.actor)
    )


def dry_run_route(ctx):
    return ok(engine.dry_run(ctx.account_id, ctx.path("ruleId"), ctx.json_body()))


def executions_route(ctx):
    limit = parse_limit(ctx.params.get("limit"), default=25, maximum=100)
    items, next_cursor = store.list_executions(ctx.account_id, ctx.path("ruleId"), limit, ctx.params.get("cursor"))
    return ok({"items": items}, pagination={"limit": limit, "next_cursor": next_cursor})


def all_executions_route(ctx):
    limit = parse_limit(ctx.params.get("limit"), default=25, maximum=100)
    data = store.list_all_executions(ctx.account_id, ctx.params, limit)
    return ok(
        {"items": data["items"], "counts": data["counts"]},
        pagination={"limit": limit, "next_cursor": data["next_cursor"]},
    )


def retry_execution_route(ctx):
    ctx.require_active()
    return ok(runner.retry_execution(ctx.account_id, ctx.path("ruleId"), ctx.path("executionId"), ctx.actor))


def catalogue_route(ctx):
    return ok(catalogue.describe())


def list_recommendations_route(ctx):
    limit = parse_limit(ctx.params.get("limit"), default=25, maximum=100)
    items, next_cursor = store.list_recommendations(ctx.account_id, ctx.params, limit)
    return ok({"items": items}, pagination={"limit": limit, "next_cursor": next_cursor})


def apply_recommendation_route(ctx):
    ctx.require_active()
    return ok(engine.apply_recommendation(ctx.account_id, ctx.path("recommendationId"), ctx.actor))


def dismiss_recommendation_route(ctx):
    return ok(engine.dismiss_recommendation(ctx.account_id, ctx.path("recommendationId"), ctx.actor))


ROUTES: dict = {
    "GET /v1/rules": list_rules_route,
    "POST /v1/rules": create_rule_route,
    "GET /v1/rules/catalogue": catalogue_route,
    "GET /v1/rules/{ruleId}": get_rule_route,
    "PATCH /v1/rules/{ruleId}": update_rule_route,
    "POST /v1/rules/{ruleId}/dry-run": dry_run_route,
    "GET /v1/rules/{ruleId}/executions": executions_route,
    "GET /v1/rules/executions": all_executions_route,
    "POST /v1/rules/{ruleId}/executions/{executionId}/retry": retry_execution_route,
    "GET /v1/recommendations": list_recommendations_route,
    "POST /v1/recommendations/{recommendationId}/apply": apply_recommendation_route,
    "POST /v1/recommendations/{recommendationId}/dismiss": dismiss_recommendation_route,
    **NOTIFICATION_ROUTES,
}
