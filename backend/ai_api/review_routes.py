"""AI Code Review Manager routes on the AI API (v0.7, PML05; spec sections 35-47, 52).

Every route is Cognito-JWT authorized (``ai_api.handler``) and account-scoped: the account comes from the verified
token (``ctx.account_id``), never from the path, query or body. See docs/api/openapi.yaml (tag AI) and
docs/ai/code-review.md, code-review-findings.md, code-review-reports.md, release-readiness.md,
workflow-templates.md.

Nothing here posts to GitHub, approves, merges, deploys or executes anything: a review stores a snapshot and enqueues
one AI run; finding updates are people's decisions; proposals are pending recommendations.
"""

from __future__ import annotations

from ai_features._review import readiness, reports, store, templates, verification
from shared.errors import bad_request, not_found
from shared.responses import ok

MAX_REVIEW_BODY = 1024 * 1024  # a supplied diff may be large; snapshot limits are enforced again when parsing


def _review_id(ctx) -> str:
    review_id = ctx.path("reviewId")
    if not store.rc.REVIEW_ID_RE.match(review_id or ""):
        raise not_found("Review not found.")
    return review_id


def list_reviews_route(ctx) -> dict:
    items, pagination = store.list_reviews(ctx.account_id, ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_review_route(ctx) -> dict:
    ctx.require_active()
    out = store.create_review(ctx.account_id, ctx.json_body(max_bytes=MAX_REVIEW_BODY), ctx.actor)
    return ok(out, status=202 if out["status"] in ("queued", "analyzing") else 201)


def get_review_route(ctx) -> dict:
    return ok(store.get_review(ctx.account_id, _review_id(ctx)))


def review_report_route(ctx) -> dict:
    fmt = ctx.params.get("format") or "json"
    if fmt not in ("json", "markdown"):
        raise bad_request("format must be json or markdown.", "invalid_format")
    report = reports.build(ctx.account_id, _review_id(ctx))
    if fmt == "markdown":
        return ok({"format": "markdown", "content": reports.markdown(report), "simulated": report["simulated"]})
    return ok({"format": "json", "report": report})


def review_verification_route(ctx) -> dict:
    return ok(verification.ledger(ctx.account_id, _review_id(ctx)))


def finding_source_route(ctx) -> dict:
    return ok(store.source_context(ctx.account_id, _review_id(ctx), ctx.path("findingId")))


def finding_status_route(ctx) -> dict:
    ctx.require_active()
    body = ctx.json_body(max_bytes=16 * 1024)
    return ok(store.update_finding(ctx.account_id, _review_id(ctx), ctx.path("findingId"), body, ctx.actor))


def finding_propose_route(ctx) -> dict:
    ctx.require_active()
    body = ctx.json_body(max_bytes=4096)
    out = store.propose(ctx.account_id, _review_id(ctx), ctx.path("findingId"), body, ctx.actor)
    return ok(out, status=200 if out.get("existing") else 201)


def dashboard_route(ctx) -> dict:
    return ok(store.dashboard(ctx.account_id, ctx.params))


def workflow_templates_route(ctx) -> dict:
    return ok(templates.catalog())


def get_readiness_route(ctx) -> dict:
    return ok(readiness.view(ctx.account_id, ctx.path("projectId"), ctx.path("rcId")))


def start_readiness_route(ctx) -> dict:
    ctx.require_active()
    return ok(readiness.start(ctx.account_id, ctx.path("projectId"), ctx.path("rcId"), ctx.actor), status=202)


ROUTES = {
    "GET /v1/ai/reviews": list_reviews_route,
    "POST /v1/ai/reviews": create_review_route,
    "GET /v1/ai/reviews/{reviewId}": get_review_route,
    "GET /v1/ai/reviews/{reviewId}/report": review_report_route,
    "GET /v1/ai/reviews/{reviewId}/verification": review_verification_route,
    "GET /v1/ai/reviews/{reviewId}/findings/{findingId}/source": finding_source_route,
    "POST /v1/ai/reviews/{reviewId}/findings/{findingId}/status": finding_status_route,
    "POST /v1/ai/reviews/{reviewId}/findings/{findingId}/propose": finding_propose_route,
    "GET /v1/ai/review/dashboard": dashboard_route,
    "GET /v1/ai/review/workflow-templates": workflow_templates_route,
    "GET /v1/ai/projects/{projectId}/releases/{rcId}/readiness": get_readiness_route,
    "POST /v1/ai/projects/{projectId}/releases/{rcId}/readiness": start_readiness_route,
}
