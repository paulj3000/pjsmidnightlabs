"""AI API: its own HTTP API in the ``ai`` stack, sharing the platform's Cognito user pool (v0.5.2 foundation,
v0.6 Shared AI Engine routes).

Routes (explicit table ``ROUTES``; every other route key is a 404 in the standard error envelope). All routes except
``GET /v1/ai/health`` are Cognito-JWT authorized and account-scoped (the account comes from the token, never from the
request). Route handlers for the engine live in ``ai_api/routes.py``.

Behaviour matches the core dashboard API (``dashboard/handler.py``): Cognito access-token claims are re-checked
(``shared.auth``), errors use ``shared.responses.error`` (``{"success": false, "error": {...}, "request_id"}``),
responses carry the same base headers, and every request is logged with its API Gateway request id. This Lambda never
calls an AI provider, never reads a secret value (it may create, replace or delete an account's provider credential in
Secrets Manager, write-only) and never returns ARNs, queue URLs, secret names or AWS account ids.

Environment (set by amplify/ai/resources.ts; see ``ai_api/config.py``): ``PLATFORM_TABLE``, ``ACCOUNTS_TABLE``
(read-only account resolution), ``COGNITO_CLIENT_ID``, ``COGNITO_ISSUER``, ``PML_ENVIRONMENT``, ``PML_AI_ENABLED``,
``PML_AI_BEDROCK_ENABLED``, ``PML_AI_QUEUE_URL``, ``PML_AI_SECRET_PREFIX``.
"""

from __future__ import annotations

import base64
import binascii
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

from accounts.service import find_account_id_for_user, get_account
from ai_api import coord_routes
from ai_api import routes as engine_routes
from ai_api.config import SUPPORTED_PROVIDERS, AiSettings, get_ai_settings, usage_partition
from shared import db
from shared.auth import Principal, claims_from_event, principal_from_claims
from shared.config import get_settings
from shared.errors import ApiError, bad_request, forbidden, not_found, unavailable
from shared.logs import get_logger, log
from shared.responses import error, ok
from shared.validation import parse_json_body

logger = get_logger("ai_api")

SERVICE = "ai"
API_VERSION = "v1"
RELEASE = "0.6.0"
MAX_USAGE_COUNT = 1000
BUDGET_NOTE = (
    "Every AI provider call must first reserve its estimated cost against the account's AI budget; paid providers "
    "stay off until an owner configures a credential, acknowledges data handling and sets daily and monthly limits."
)
MAX_BODY_BYTES = 64 * 1024


@dataclass
class AiContext:
    event: dict[str, Any]
    principal: Principal | None
    request_id: str | None
    _account: dict[str, Any] | None = None

    @property
    def account(self) -> dict[str, Any]:
        """Same account resolution as the dashboard (Cognito ``sub`` -> account), read-only.

        The AI API never provisions accounts: the dashboard does that on first sign-in.
        """
        if self.principal is None:  # pragma: no cover - guarded by the route table
            raise forbidden()
        if self._account is None:
            account_id = find_account_id_for_user(self.principal.sub)
            account = get_account(account_id) if account_id else None
            if account is None:
                raise forbidden("Open the dashboard once to finish setting up your account.", "account_not_found")
            if account.get("status", "active") != "active":
                raise forbidden("This account is suspended.", "account_suspended")
            self._account = account
        return self._account

    @property
    def account_id(self) -> str:
        return self.account["account_id"]

    @property
    def actor(self) -> str:
        if self.principal is None:  # pragma: no cover - guarded by the route table
            raise forbidden()
        return self.principal.email or self.principal.sub

    @property
    def params(self) -> dict[str, str]:
        return self.event.get("queryStringParameters") or {}

    def path(self, name: str) -> str:
        return (self.event.get("pathParameters") or {}).get(name, "")

    def require_active(self) -> None:
        _ = self.account  # resolves the account; suspended accounts are refused there

    def json_body(self, max_bytes: int = MAX_BODY_BYTES) -> Any:
        body = self.event.get("body")
        if body is None or body == "":
            return {}
        if self.event.get("isBase64Encoded"):
            try:
                body = base64.b64decode(body, validate=True).decode("utf-8")
            except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
                raise bad_request("Request body must be UTF-8 JSON.", "invalid_json") from exc
        if len(body.encode("utf-8")) > max_bytes:
            raise ApiError(413, "payload_too_large", "Request body is too large.")
        return parse_json_body(body)


def _version() -> dict[str, str]:
    return {"service": SERVICE, "api_version": API_VERSION, "release": RELEASE}


def health_route(ctx: AiContext) -> dict:
    return ok({"status": "ok", **_version()})


def _refused_count(account_id: str) -> int:
    """Number of AI requests refused for this account (bounded; only this account's partition is read)."""
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(usage_partition(account_id)) & Key("sk").begins_with("REFUSED#"),
        Select="COUNT",
        Limit=MAX_USAGE_COUNT,
    )
    return int(resp.get("Count", 0))


def status_payload(account_id: str, settings: AiSettings) -> dict[str, Any]:
    from ai_engine import budgets as ai_budgets
    from ai_engine import catalog, credentials
    from ai_engine.settings import get_budget, get_settings, money

    account = get_settings(account_id)
    allowed = list(account.get("allowed_providers") or [])
    providers = [p for p in allowed if credentials.configured(account_id, p)]
    budget = get_budget(account_id)
    budget_set = money(budget.get("daily_limit_usd")) is not None and money(budget.get("monthly_limit_usd")) is not None
    paid_ready = budget_set and any(p in catalog.PAID_PROVIDERS for p in providers)
    month = ai_budgets.status(account_id)["account"]["month"]
    return {
        **_version(),
        "ai_enabled": settings.enabled,
        "account_enabled": bool(account.get("enabled")),
        "processing_available": bool(account["effective_enabled"] and providers and settings.queue_configured),
        "providers": providers,
        "provider_status": "configured" if providers else "not_configured",
        "simulated_only": bool(providers) and all(p == "simulated" for p in providers),
        "supported_providers": list(SUPPORTED_PROVIDERS),
        "adapters": list(catalog.PROVIDERS),
        "mode": account.get("mode", "advisory"),
        "bedrock_enabled": settings.bedrock_enabled,
        "queue_configured": settings.queue_configured,
        "limits": {"paid_calls": "enabled" if paid_ready else "disabled", "budget_boundary": BUDGET_NOTE},
        "usage": {
            "refused_requests": _refused_count(account_id),
            "cost_usd": month["committed_usd"],
            "cost_kind": "estimated",
        },
    }


def status_route(ctx: AiContext) -> dict:
    return ok(status_payload(ctx.account_id, get_ai_settings()))


@dataclass(frozen=True)
class Route:
    fn: Callable[[AiContext], dict]
    authenticated: bool = True


# Explicit route table. ``authenticated`` routes re-check the Cognito claims even though API Gateway's JWT
# authorizer already verified the token; only the data-free health route may run without a principal.
ROUTES: dict[str, Route] = {
    "GET /v1/ai/health": Route(health_route, authenticated=False),
    "GET /v1/ai/status": Route(status_route),
    **{key: Route(fn) for key, fn in engine_routes.ROUTES.items()},
    # v0.6 PML03: Recommendation Center, AI operating policy, Command Center (ai_api/coord_routes.py)
    **{key: Route(fn) for key, fn in coord_routes.ROUTES.items()},
}


def handler(event, context):
    event = event or {}
    request_id = (event.get("requestContext") or {}).get("requestId")
    route_key = event.get("routeKey", "")
    try:
        route = ROUTES.get(route_key)
        if route is None:
            raise not_found("Unknown route.")
        principal = None
        if route.authenticated:
            principal = principal_from_claims(claims_from_event(event), get_settings())
        response = route.fn(AiContext(event, principal, request_id))
        log(logger, logging.INFO, "request", route=route_key, status=response["statusCode"], request_id=request_id)
        return response
    except ApiError as err:
        log(
            logger,
            logging.INFO,
            "request failed",
            route=route_key,
            code=err.code,
            status=err.status,
            request_id=request_id,
        )
        return error(err, request_id)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
        log(logger, logging.ERROR, "dependency failure", route=route_key, error_code=code, request_id=request_id)
        return error(unavailable(), request_id)
    except Exception:
        logger.exception("unexpected ai api failure", extra={"fields": {"route": route_key, "request_id": request_id}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
