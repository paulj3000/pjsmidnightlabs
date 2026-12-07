"""AI Project Manager routes on the AI API (PML02, v0.6). Account from the verified token only.

The PM analyses themselves run through the generic ``POST /v1/ai/runs`` (features ``pm.*``) and are listed with
``GET /v1/ai/runs?feature=...&project_id=...``; only the report schedule needs its own resource.
"""

from __future__ import annotations

from ai_features import _pm_schedule as schedule
from shared.responses import ok


def get_report_schedule_route(ctx) -> dict:
    return ok(schedule.public(ctx.account_id))


def put_report_schedule_route(ctx) -> dict:
    ctx.require_active()
    return ok(schedule.update(ctx.account_id, ctx.json_body(max_bytes=16 * 1024), ctx.actor))


ROUTES = {
    "GET /v1/ai/pm/report-schedule": get_report_schedule_route,
    "PUT /v1/ai/pm/report-schedule": put_report_schedule_route,
}
