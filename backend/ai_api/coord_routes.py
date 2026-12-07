"""AI API routes of the Recommendation Center, AI operating policy and Command Center (v0.6, PML03).

Every route is Cognito-JWT authorized (``ai_api.handler``) and account-scoped: the account comes from the verified
token (``ctx.account_id``), never from the path, query or body. See docs/api/openapi.yaml (tag ``AI``) and
docs/ai/recommendations.md, operating-modes.md, command-center.md.

Approving and applying a recommendation run in this Lambda (in-process, through the platform's existing code paths
with the signed-in user as the actor); nothing here dispatches or approves an execution job.
"""

from __future__ import annotations

from typing import Any

from ai_features import command_center, executors, modes
from ai_features import recommendations as recs
from shared.errors import bad_request, not_found
from shared.responses import ok

DECISIONS = ("approve", "reject", "apply", "dismiss", "expire")


def _rec_id(ctx) -> str:
    rec_id = ctx.path("recommendationId")
    if not recs.REC_ID_RE.match(rec_id or ""):
        raise not_found("Recommendation not found.")
    return rec_id


def preview(account_id: str, item: dict[str, Any], *, mode: str | None = None) -> dict[str, Any]:
    """What will change, affected resources, evidence, required permissions, costs, risks and expected outcome."""
    from ai_features import targets as target_store

    described = executors.describe(item)
    affected = []
    for t in item.get("targets") or []:
        current = target_store.current_version(account_id, item.get("project_id"), t)
        affected.append(
            {
                "type": t.get("type"),
                "id": t.get("id"),
                "label": t.get("label"),
                "version_at_proposal": t.get("version"),
                "current_version": current,
                "changed_since_proposal": t.get("version") is not None and current != t.get("version"),
            }
        )
    costs = recs.plain(item.get("costs")) if item.get("costs") is not None else None
    return {
        "what_changes": described["what_changes"],
        "affected_resources": affected,
        "evidence": recs.plain(item.get("evidence") or []),
        "required_permissions": described["required_permissions"],
        "potential_cost": {
            "estimate": costs,
            "note": "AI analysis cost is already incurred and shown on the source run. Applying this recommendation "
            "calls no AI provider; any execution job it creates is budgeted by the Orchestrator when it runs.",
        },
        "risks": list(item.get("risks") or []),
        "expected_outcome": item.get("expected_outcome"),
        "executor": described["executor"],
        "requires_confirmation": recs.requires_confirmation(item),
        "confirmation_phrase": recs.CONFIRMATION_PHRASE if recs.requires_confirmation(item) else None,
        "capabilities": modes.capabilities(account_id, item, mode=mode),
        "operation": _operation(item),
    }


def _operation(item: dict[str, Any]) -> str:
    """How the UI labels it (spec section 49): never implies execution that did not happen."""
    status = item.get("status")
    if item.get("kind") == "report":
        return "read_only_analysis"
    if status in ("draft", "proposed"):
        return "draft_recommendation"
    if status == "awaiting_approval":
        return "awaiting_approval"
    if status == "executed":
        return "authorized_execution_job" if item.get("kind") == "execution_job" else "authorized_platform_change"
    return status or "unknown"


# ---------------------------------------------------------------- recommendations


def list_recommendations_route(ctx) -> dict:
    items, pagination = recs.list_recommendations(ctx.account_id, ctx.params)
    mode = modes.account_mode(ctx.account_id)
    for item in items:
        item["operation"] = _operation(item)
        item["capabilities"] = modes.capabilities(ctx.account_id, item, mode=mode)
    return ok({"items": items, "mode": mode}, pagination=pagination)


def get_recommendation_route(ctx) -> dict:
    item = recs.get_item(ctx.account_id, _rec_id(ctx))
    if item is None:
        raise not_found("Recommendation not found.")
    return ok({**recs.public(item), "preview": preview(ctx.account_id, item)})


def _decision_route(decision: str):
    def route(ctx) -> dict:
        ctx.require_active()
        body = ctx.json_body(max_bytes=8192)
        if not isinstance(body, dict):
            raise bad_request("The request body must be a JSON object.")
        out = recs.decide(ctx.account_id, _rec_id(ctx), decision, body, ctx.actor)
        item = recs.get_item(ctx.account_id, out["recommendation_id"]) or {}
        return ok({**out, "preview": preview(ctx.account_id, item)})

    route.__name__ = f"{decision}_recommendation_route"
    return route


# ---------------------------------------------------------------- operating policy


def get_policy_route(ctx) -> dict:
    return ok({**modes.get_policy(ctx.account_id), "mode": modes.account_mode(ctx.account_id)})


def put_policy_route(ctx) -> dict:
    ctx.require_active()
    out = modes.update_policy(ctx.account_id, ctx.json_body(max_bytes=4096), ctx.actor)
    return ok({**out, "mode": modes.account_mode(ctx.account_id)})


# ---------------------------------------------------------------- command center


def command_route(ctx) -> dict:
    ctx.require_active()
    out = command_center.ask(ctx.account_id, ctx.actor, ctx.json_body(max_bytes=8192))
    return ok(out, status=202 if out.get("run") else 200)


def list_conversations_route(ctx) -> dict:
    items, pagination = command_center.list_conversations(ctx.account_id, ctx.params)
    return ok({"items": items}, pagination=pagination)


def get_conversation_route(ctx) -> dict:
    return ok(command_center.get_conversation(ctx.account_id, ctx.path("conversationId")))


def delete_conversation_route(ctx) -> dict:
    ctx.require_active()
    return ok(command_center.delete_conversation(ctx.account_id, ctx.path("conversationId"), ctx.actor))


ROUTES = {
    "GET /v1/ai/recommendations": list_recommendations_route,
    "GET /v1/ai/recommendations/{recommendationId}": get_recommendation_route,
    **{f"POST /v1/ai/recommendations/{{recommendationId}}/{d}": _decision_route(d) for d in DECISIONS},
    "GET /v1/ai/policy": get_policy_route,
    "PUT /v1/ai/policy": put_policy_route,
    "POST /v1/ai/command": command_route,
    "GET /v1/ai/conversations": list_conversations_route,
    "GET /v1/ai/conversations/{conversationId}": get_conversation_route,
    "DELETE /v1/ai/conversations/{conversationId}": delete_conversation_route,
}
