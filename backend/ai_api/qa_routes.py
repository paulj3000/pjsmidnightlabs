"""AI QA Manager routes on the AI API (PML04, v0.7). Account from the verified token only.

The QA analyses themselves run through the generic ``POST /v1/ai/runs`` (features ``qa.*``) and are listed with
``GET /v1/ai/runs?feature=...&project_id=...``; their proposals appear in the Recommendation Center. Only the AI QA
settings (visual QA data handling, all off by default) and the AI QA dashboard summary need their own resources.
"""

from __future__ import annotations

from ai_features import _qa_dashboard, _qa_settings
from shared.responses import ok


def get_qa_settings_route(ctx) -> dict:
    return ok(_qa_settings.public(ctx.account_id))


def put_qa_settings_route(ctx) -> dict:
    ctx.require_active()
    return ok(_qa_settings.update(ctx.account_id, ctx.json_body(max_bytes=16 * 1024), ctx.actor))


def get_qa_dashboard_route(ctx) -> dict:
    return ok(_qa_dashboard.dashboard(ctx.account_id, ctx.path("projectId")))


ROUTES = {
    "GET /v1/ai/qa/settings": get_qa_settings_route,
    "PUT /v1/ai/qa/settings": put_qa_settings_route,
    "GET /v1/ai/qa/projects/{projectId}/dashboard": get_qa_dashboard_route,
}
