"""Lambda entry point of the host-facing Orchestrator API (hosts workstream owns this file).

Routes come from ``host_routes.ROUTES`` and ``job_routes.ROUTES``. Every route except
``POST /v1/orchestrator/register`` (enrollment-token auth) authenticates with ``auth.authenticate_host``.

Before a route runs the handler:

* rejects bodies above the route's cap (``BODY_LIMITS``, default 64 KiB) with 413;
* authenticates the host (reporting API keys, enrollment tokens and Cognito JWTs are rejected);
  a disabled host may still heartbeat, read its config, report and finish its leased jobs, but it
  cannot claim new jobs (``CLAIM_ROUTES``);
* for every mutating request validates ``X-PML-Timestamp`` and ``X-PML-Request-Id`` and records the
  request id (409 ``duplicate_request`` on replay), except ``complete``, which is idempotent per
  job attempt. Route functions may call ``auth.check_request`` again for the same event (no-op).

Request headers are never logged: only the route key, status and error code.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from shared.errors import ApiError, not_found, unauthorized, unavailable
from shared.logs import get_logger, log
from shared.responses import error

from . import auth, host_routes, job_routes

logger = get_logger("orchestrator_api")

PREFIX = "/v1/orchestrator"
REGISTER_ROUTE = f"POST {PREFIX}/register"
CLAIM_ROUTES = frozenset({f"POST {PREFIX}/jobs/claim"})
IDEMPOTENT_ROUTES = frozenset({f"POST {PREFIX}/jobs/{{jobId}}/complete"})
DEFAULT_BODY_LIMIT = auth.DEFAULT_MAX_BODY_BYTES
# events: ≤200 events × ≤8000 characters (UTF-8, JSON escaping) plus envelope.
BODY_LIMITS = {
    f"POST {PREFIX}/jobs/{{jobId}}/events": 2 * 1024 * 1024,
    f"POST {PREFIX}/jobs/{{jobId}}/complete": 256 * 1024,
    f"POST {PREFIX}/worktrees": 256 * 1024,
}

ROUTES: dict[str, Callable[..., dict]] = {}
for _key, _fn in (*host_routes.ROUTES.items(), *job_routes.ROUTES.items()):
    if _key in ROUTES:
        raise RuntimeError(f"duplicate orchestrator route {_key}")
    ROUTES[_key] = _fn


def _raw_body_size(event: dict[str, Any]) -> int:
    body = event.get("body")
    if not body:
        return 0
    if not isinstance(body, str):
        return len(body)
    if event.get("isBase64Encoded"):
        return (len(body) * 3) // 4
    return len(body.encode("utf-8"))


def _reject_cognito(event: dict[str, Any]) -> None:
    """This API never accepts dashboard (Cognito) tokens, whatever an upstream authorizer did."""
    authorizer = (event.get("requestContext") or {}).get("authorizer") or {}
    if authorizer.get("jwt"):
        raise unauthorized("Dashboard tokens cannot be used with the Orchestrator API.", "invalid_host_credential")
    token = auth.bearer(event) or ""
    if token.startswith("eyJ"):
        raise unauthorized("Dashboard tokens cannot be used with the Orchestrator API.", "invalid_host_credential")


def dispatch(event: dict[str, Any]) -> dict:
    route_key = event.get("routeKey", "")
    route = ROUTES.get(route_key)
    if route is None:
        raise not_found("Unknown route.")
    limit = BODY_LIMITS.get(route_key, DEFAULT_BODY_LIMIT)
    if _raw_body_size(event) > limit:
        raise ApiError(413, "payload_too_large", "Request body is too large.")
    _reject_cognito(event)
    mutating = not route_key.startswith("GET ")
    if route_key == REGISTER_ROUTE:
        auth.check_timestamp(event)
        return route(event, None)
    ctx = auth.authenticate_host(event, allow_disabled=route_key not in CLAIM_ROUTES)
    if mutating:
        auth.check_request(event, ctx, idempotent=route_key in IDEMPOTENT_ROUTES)
    return route(event, ctx)


def handler(event, context):
    event = event or {}
    request_id = (event.get("requestContext") or {}).get("requestId")
    route_key = event.get("routeKey", "")
    started = time.monotonic()
    try:
        response = dispatch(event)
        log(
            logger,
            logging.INFO,
            "request",
            route=route_key,
            status=response["statusCode"],
            request_id=request_id,
            ms=int((time.monotonic() - started) * 1000),
        )
        return response
    except ApiError as err:
        log(logger, logging.INFO, "request failed", route=route_key, code=err.code, status=err.status)
        return error(err, request_id)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
        log(logger, logging.ERROR, "dependency failure", route=route_key, error_code=code, request_id=request_id)
        return error(unavailable(), request_id)
    except Exception:
        logger.exception("unexpected orchestrator api failure", extra={"fields": {"route": route_key}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
