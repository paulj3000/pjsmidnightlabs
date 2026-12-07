"""Authenticated dashboard REST API (Cognito access tokens via the HTTP API JWT authorizer)."""

from __future__ import annotations

import base64
import binascii
import logging
from collections.abc import Callable
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from accounts.service import (
    effective_limits,
    find_account_id_for_user,
    get_account,
    provision_account,
    public_account,
    update_account,
)
from api_keys.service import create_key, list_keys, revoke_key, rotate_key
from dashboard import queries
from shared.auth import Principal, claims_from_event, principal_from_claims
from shared.config import Settings, get_settings
from shared.errors import ApiError, bad_request, forbidden, not_found, unavailable
from shared.logs import get_logger, log
from shared.pagination import parse_limit
from shared.responses import error, ok
from shared.timeutil import parse_iso
from shared.validation import parse_json_body

logger = get_logger("dashboard")
MAX_BODY_BYTES = 16384


class Context:
    def __init__(self, event: dict[str, Any], principal: Principal, settings: Settings) -> None:
        self.event = event
        self.principal = principal
        self.settings = settings
        self.params: dict[str, str] = event.get("queryStringParameters") or {}
        self.path_params: dict[str, str] = event.get("pathParameters") or {}
        self._account: dict[str, Any] | None = None

    @property
    def account(self) -> dict[str, Any]:
        if self._account is None:
            account_id = find_account_id_for_user(self.principal.sub)
            account = get_account(account_id) if account_id else None
            if account is None:
                # Idempotent lazy provisioning (backs up the Cognito PostConfirmation trigger).
                account = provision_account(self.principal.sub, email=self.principal.email)
            self._account = account
        return self._account

    @property
    def account_id(self) -> str:
        return self.account["account_id"]

    def require_active(self) -> None:
        if self.account.get("status", "active") != "active":
            raise forbidden("This account is suspended.", "account_suspended")

    def json_body(self) -> Any:
        body = self.event.get("body")
        if body is None or body == "":
            return {}
        if self.event.get("isBase64Encoded"):
            try:
                body = base64.b64decode(body, validate=True).decode("utf-8")
            except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
                raise bad_request("Request body must be UTF-8 JSON.", "invalid_json") from exc
        if len(body.encode("utf-8")) > MAX_BODY_BYTES:
            raise ApiError(413, "payload_too_large", "Request body is too large.")
        return parse_json_body(body)


def get_account_route(ctx: Context):
    return ok(public_account(ctx.account))


def patch_account_route(ctx: Context):
    ctx.require_active()
    updated = update_account(ctx.account_id, ctx.json_body())
    return ok(public_account(updated))


def dashboard_route(ctx: Context):
    prefs = ctx.account.get("preferences") or {}
    freshness = prefs.get("freshness_minutes", 15)
    raw = ctx.params.get("freshness_minutes")
    if raw:
        try:
            freshness = int(raw)
        except ValueError as exc:
            raise bad_request("freshness_minutes must be an integer.", "invalid_freshness") from exc
    if not 1 <= int(freshness) <= 10080:
        raise bad_request("freshness_minutes must be 1-10080.", "invalid_freshness")
    today_start = None
    if ctx.params.get("today_start"):
        try:
            today_start = parse_iso(ctx.params["today_start"])
        except ValueError as exc:
            raise bad_request("today_start must be an ISO-8601 timestamp.", "invalid_date") from exc
    active_keys = len([k for k in list_keys(ctx.account_id) if k["status"] == "active"])
    return ok(queries.dashboard_summary(ctx.account_id, int(freshness), today_start, active_keys))


def list_agents_route(ctx: Context):
    limit = parse_limit(ctx.params.get("limit"), default=50, maximum=200)
    page, pagination, facets = queries.list_agents(ctx.account_id, ctx.params, limit)
    return ok({"items": page, "facets": facets}, pagination=pagination)


def get_agent_route(ctx: Context):
    return ok(queries.get_agent(ctx.account_id, ctx.path_params.get("agentId", "")))


def agent_messages_route(ctx: Context):
    agent = queries.get_agent(ctx.account_id, ctx.path_params.get("agentId", ""))
    limit = parse_limit(ctx.params.get("limit"), default=25, maximum=100)
    items, pagination = queries.query_messages(ctx.account_id, ctx.params, limit, agent_id=agent["agent_id"])
    return ok({"items": items}, pagination=pagination)


def list_messages_route(ctx: Context):
    limit = parse_limit(ctx.params.get("limit"), default=25, maximum=100)
    items, pagination = queries.query_messages(ctx.account_id, ctx.params, limit)
    return ok({"items": items}, pagination=pagination)


def get_message_route(ctx: Context):
    return ok(queries.get_message(ctx.account_id, ctx.path_params.get("messageId", "")))


def list_keys_route(ctx: Context):
    return ok({"items": list_keys(ctx.account_id)})


def create_key_route(ctx: Context):
    ctx.require_active()
    limits = effective_limits(ctx.account, ctx.settings)
    return ok(create_key(ctx.account_id, ctx.json_body(), ctx.principal.sub, limits["max_api_keys"]), status=201)


def rotate_key_route(ctx: Context):
    ctx.require_active()
    return ok(rotate_key(ctx.account_id, ctx.path_params.get("keyId", ""), ctx.json_body(), ctx.principal.sub))


def revoke_key_route(ctx: Context):
    return ok(revoke_key(ctx.account_id, ctx.path_params.get("keyId", ""), ctx.principal.sub))


ROUTES: dict[str, Callable[[Context], dict]] = {
    "GET /v1/account": get_account_route,
    "PATCH /v1/account": patch_account_route,
    "GET /v1/dashboard": dashboard_route,
    "GET /v1/agents": list_agents_route,
    "GET /v1/agents/{agentId}": get_agent_route,
    "GET /v1/agents/{agentId}/messages": agent_messages_route,
    "GET /v1/messages": list_messages_route,
    "GET /v1/messages/{messageId}": get_message_route,
    "GET /v1/api-keys": list_keys_route,
    "POST /v1/api-keys": create_key_route,
    "POST /v1/api-keys/{keyId}/rotate": rotate_key_route,
    "DELETE /v1/api-keys/{keyId}": revoke_key_route,
}


def handler(event, context):
    event = event or {}
    request_id = (event.get("requestContext") or {}).get("requestId")
    route_key = event.get("routeKey", "")
    try:
        route = ROUTES.get(route_key)
        if route is None:
            raise not_found("Unknown route.")
        settings = get_settings()
        principal = principal_from_claims(claims_from_event(event), settings)
        response = route(Context(event, principal, settings))
        log(logger, logging.INFO, "request", route=route_key, status=response["statusCode"], request_id=request_id)
        return response
    except ApiError as err:
        log(logger, logging.INFO, "request failed", route=route_key, code=err.code, status=err.status)
        return error(err, request_id)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
        log(logger, logging.ERROR, "dependency failure", route=route_key, error_code=code, request_id=request_id)
        return error(unavailable(), request_id)
    except Exception:
        logger.exception("unexpected dashboard failure", extra={"fields": {"route": route_key}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
