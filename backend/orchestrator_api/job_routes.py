"""Job routes of the Orchestrator API (jobs workstream): claim, lease, events, complete.
``ROUTES`` maps "METHOD /path" to fn(event, ctx: auth.HostContext) -> response dict.

The host identity comes only from the authenticated host credential (``ctx``): a host can only claim from its
own queue and only act on jobs leased to it. Every route here is mutating and calls ``auth.check_request``
(timestamp + request-id replay protection); ``complete`` is idempotent per job attempt, so it is checked with
``idempotent=True`` (a retried completion is answered with the recorded status).
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

from execution import claims, logs
from shared.errors import ApiError, bad_request
from shared.responses import ok
from shared.validation import parse_json_body

from . import auth

MAX_BODY_BYTES = 64 * 1024
MAX_COMPLETE_BODY_BYTES = 256 * 1024  # same cap as handler.BODY_LIMITS (commits, summary, worktree)
MAX_EVENTS_BODY_BYTES = 2_500_000


def _body(event: dict[str, Any], max_bytes: int = MAX_BODY_BYTES) -> Any:
    raw = event.get("body")
    if raw is None or raw == "":
        return {}
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw, validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
            raise bad_request("Request body must be UTF-8 JSON.", "invalid_json") from exc
    if len(raw.encode("utf-8")) > max_bytes:
        raise ApiError(413, "payload_too_large", "Request body is too large.")
    return parse_json_body(raw)


def _job_id(event: dict[str, Any]) -> str:
    return str((event.get("pathParameters") or {}).get("jobId") or "")


def claim_route(event: dict[str, Any], ctx: auth.HostContext):
    payload = _body(event)
    auth.check_request(event, ctx)
    return ok(claims.claim(ctx.account_id, ctx.host_id, payload))


def lease_route(event: dict[str, Any], ctx: auth.HostContext):
    payload = _body(event)
    auth.check_request(event, ctx)
    return ok(claims.renew_lease(ctx.account_id, ctx.host_id, _job_id(event), payload))


def events_route(event: dict[str, Any], ctx: auth.HostContext):
    payload = _body(event, MAX_EVENTS_BODY_BYTES)
    auth.check_request(event, ctx)
    return ok(logs.ingest_events(ctx.account_id, ctx.host_id, _job_id(event), payload))


def complete_route(event: dict[str, Any], ctx: auth.HostContext):
    payload = _body(event, MAX_COMPLETE_BODY_BYTES)
    auth.check_request(event, ctx, idempotent=True)
    return ok(claims.complete(ctx.account_id, ctx.host_id, _job_id(event), payload))


ROUTES: dict = {
    "POST /v1/orchestrator/jobs/claim": claim_route,
    "POST /v1/orchestrator/jobs/{jobId}/lease": lease_route,
    "POST /v1/orchestrator/jobs/{jobId}/events": events_route,
    "POST /v1/orchestrator/jobs/{jobId}/complete": complete_route,
}
