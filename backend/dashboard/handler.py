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
from activity.service import list_audit, query_activity
from api_keys.service import create_key, list_keys, revoke_key, rotate_key
from correlation import service as correlation
from dashboard import queries
from execution.routes import V5_ROUTES
from github import client as gh
from github import service as github
from integrations.routes import INTEGRATION_ROUTES
from notifications import service as notifications
from projects import service as projects
from qa.routes import QA_ROUTES
from readiness.service import ROUTES as READINESS_ROUTES
from shared.auth import Principal, claims_from_event, principal_from_claims
from shared.config import Settings, get_settings
from shared.errors import ApiError, bad_request, forbidden, not_found, unavailable
from shared.logs import get_logger, log
from shared.pagination import parse_limit
from shared.responses import error, ok
from shared.timeutil import parse_iso
from shared.validation import parse_json_body
from work.routes import WORK_ROUTES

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

    @property
    def prefs(self) -> dict[str, Any]:
        return self.account.get("preferences") or {}

    @property
    def actor(self) -> str:
        return self.principal.email or self.principal.sub

    def path(self, name: str) -> str:
        return self.path_params.get(name, "")

    def require_active(self) -> None:
        if self.account.get("status", "active") != "active":
            raise forbidden("This account is suspended.", "account_suspended")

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
    return ok(queries.dashboard_summary(ctx.account_id, int(freshness), today_start, active_keys, ctx.prefs))


def list_agents_route(ctx: Context):
    limit = parse_limit(ctx.params.get("limit"), default=50, maximum=200)
    page, pagination, facets = queries.list_agents(ctx.account_id, ctx.params, limit, ctx.prefs)
    return ok({"items": page, "facets": facets}, pagination=pagination)


def get_agent_route(ctx: Context):
    return ok(queries.get_agent(ctx.account_id, ctx.path_params.get("agentId", ""), ctx.prefs))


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


# ---------------------------------------------------------------- v0.2 routes


def overview_route(ctx: Context):
    return ok(correlation.platform_dashboard(ctx.account_id, ctx.prefs, ctx.params))


def notifications_route(ctx: Context):
    return ok(notifications.list_notifications(ctx.account_id, ctx.prefs, ctx.params))


def dismiss_notification_route(ctx: Context):
    return ok(notifications.dismiss(ctx.account_id, ctx.path("notificationId"), ctx.actor))


def realtime_ticket_route(ctx: Context):
    from realtime.service import issue_ticket

    return ok(issue_ticket(ctx.account_id), status=201)


def agent_correlation_route(ctx: Context):
    agent = queries.get_agent(ctx.account_id, ctx.path("agentId"), ctx.prefs)
    return ok({"agent": agent, **correlation.agent_detail(ctx.account_id, ctx.prefs, agent)})


def agent_executions_route(ctx: Context):
    agent = queries.get_agent(ctx.account_id, ctx.path("agentId"), ctx.prefs)
    return ok({"items": queries.list_executions(ctx.account_id, agent["agent_id"])})


def list_projects_route(ctx: Context):
    limit = parse_limit(ctx.params.get("limit"), default=50, maximum=200)
    items, pagination = projects.list_projects(ctx.account_id, ctx.params, limit)
    return ok({"items": items, "statuses": list(projects.PROJECT_STATUSES)}, pagination=pagination)


def create_project_route(ctx: Context):
    ctx.require_active()
    return ok(projects.create_project(ctx.account_id, ctx.json_body(), ctx.actor, ctx.actor), status=201)


def get_project_route(ctx: Context):
    return ok(projects.get_project(ctx.account_id, ctx.path("projectId")))


def update_project_route(ctx: Context):
    ctx.require_active()
    return ok(projects.update_project(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor))


def archive_project_route(ctx: Context):
    ctx.require_active()
    return ok(projects.archive_project(ctx.account_id, ctx.path("projectId"), ctx.actor))


def project_overview_route(ctx: Context):
    project = projects.get_project(ctx.account_id, ctx.path("projectId"))
    return ok(correlation.project_overview(ctx.account_id, ctx.prefs, project))


def link_repo_route(ctx: Context):
    ctx.require_active()
    return ok(projects.link_repository(ctx.account_id, ctx.path("projectId"), ctx.path("repoId"), ctx.actor))


def unlink_repo_route(ctx: Context):
    return ok(projects.unlink_repository(ctx.account_id, ctx.path("projectId"), ctx.path("repoId"), ctx.actor))


def link_agent_route(ctx: Context):
    ctx.require_active()
    return ok(projects.link_agent(ctx.account_id, ctx.path("projectId"), ctx.path("agentId"), ctx.actor))


def unlink_agent_route(ctx: Context):
    return ok(projects.unlink_agent(ctx.account_id, ctx.path("projectId"), ctx.path("agentId"), ctx.actor))


def activity_route(ctx: Context):
    limit = parse_limit(ctx.params.get("limit"), default=50, maximum=200)
    items, pagination = query_activity(ctx.account_id, ctx.params, limit)
    return ok({"items": items}, pagination=pagination)


def audit_route(ctx: Context):
    limit = parse_limit(ctx.params.get("limit"), default=50, maximum=200)
    items, pagination = list_audit(ctx.account_id, limit, ctx.params.get("cursor"))
    return ok({"items": items}, pagination=pagination)


def github_status_route(ctx: Context):
    return ok(github.github_status(ctx.account_id))


def connect_installation_route(ctx: Context):
    ctx.require_active()
    return ok(github.connect_installations(ctx.account_id, ctx.json_body(), ctx.actor), status=201)


def _installation_id(ctx: Context) -> int:
    raw = ctx.path("installationId")
    if not raw.isdigit() or len(raw) > 20:
        raise not_found("GitHub installation not found.")
    return int(raw)


def disconnect_installation_route(ctx: Context):
    return ok(github.disconnect_installation(ctx.account_id, _installation_id(ctx), ctx.actor))


def refresh_installation_route(ctx: Context):
    ctx.require_active()
    return ok({"items": github.refresh_available_repositories(ctx.account_id, _installation_id(ctx))})


def list_repositories_route(ctx: Context):
    return ok({"items": github.list_repositories(ctx.account_id, ctx.params)})


def track_repositories_route(ctx: Context):
    ctx.require_active()
    return ok(github.track_repositories(ctx.account_id, ctx.json_body(), ctx.actor), status=202)


def get_repository_route(ctx: Context):
    return ok(github.repository_summary(ctx.account_id, ctx.path("repoId")))


def untrack_repository_route(ctx: Context):
    return ok(github.untrack_repository(ctx.account_id, ctx.path("repoId"), ctx.actor))


def sync_repository_route(ctx: Context):
    ctx.require_active()
    return ok(github.request_sync(ctx.account_id, ctx.path("repoId"), ctx.actor), status=202)


def repository_resource_route(ctx: Context):
    limit = parse_limit(ctx.params.get("limit"), default=50, maximum=200)
    items, pagination = github.list_resource(
        ctx.account_id, ctx.path("repoId"), ctx.path("resource"), ctx.params, limit
    )
    return ok({"items": items}, pagination=pagination)


def pull_request_route(ctx: Context):
    return ok(github.get_pull_request(ctx.account_id, ctx.path("repoId"), ctx.path("number")))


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
    # v0.2
    "GET /v1/overview": overview_route,
    "GET /v1/notifications": notifications_route,
    "POST /v1/realtime/ticket": realtime_ticket_route,
    "POST /v1/notifications/{notificationId}/dismiss": dismiss_notification_route,
    "GET /v1/agents/{agentId}/correlation": agent_correlation_route,
    "GET /v1/agents/{agentId}/executions": agent_executions_route,
    "GET /v1/projects": list_projects_route,
    "POST /v1/projects": create_project_route,
    "GET /v1/projects/{projectId}": get_project_route,
    "PATCH /v1/projects/{projectId}": update_project_route,
    "POST /v1/projects/{projectId}/archive": archive_project_route,
    "GET /v1/projects/{projectId}/overview": project_overview_route,
    "PUT /v1/projects/{projectId}/repositories/{repoId}": link_repo_route,
    "DELETE /v1/projects/{projectId}/repositories/{repoId}": unlink_repo_route,
    "PUT /v1/projects/{projectId}/agents/{agentId}": link_agent_route,
    "DELETE /v1/projects/{projectId}/agents/{agentId}": unlink_agent_route,
    "GET /v1/activity": activity_route,
    "GET /v1/audit": audit_route,
    "GET /v1/github": github_status_route,
    "POST /v1/github/installations": connect_installation_route,
    "DELETE /v1/github/installations/{installationId}": disconnect_installation_route,
    "POST /v1/github/installations/{installationId}/refresh": refresh_installation_route,
    "GET /v1/github/repositories": list_repositories_route,
    "POST /v1/github/repositories": track_repositories_route,
    "GET /v1/github/repositories/{repoId}": get_repository_route,
    "DELETE /v1/github/repositories/{repoId}": untrack_repository_route,
    "POST /v1/github/repositories/{repoId}/sync": sync_repository_route,
    "GET /v1/github/repositories/{repoId}/pulls/{number}": pull_request_route,
    "GET /v1/github/repositories/{repoId}/{resource}": repository_resource_route,
}
# v0.3: QA Manager routes (see qa/routes.py).
for _qa_key, _qa_fn in QA_ROUTES.items():
    if _qa_key in ROUTES:
        raise RuntimeError(f"QA route {_qa_key} collides with a dashboard route")
    ROUTES[_qa_key] = _qa_fn
# v0.4/v0.5: Task Manager, integration engine and remote orchestration routes.
for _v4_key, _v4_fn in (
    *WORK_ROUTES.items(),
    *INTEGRATION_ROUTES.items(),
    *V5_ROUTES.items(),
    *READINESS_ROUTES.items(),  # v0.5.1 production readiness
):
    if _v4_key in ROUTES:
        raise RuntimeError(f"v0.4 route {_v4_key} collides with an existing dashboard route")
    ROUTES[_v4_key] = _v4_fn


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
    except gh.RateLimited as exc:
        return error(
            ApiError(
                503,
                "github_rate_limited",
                "GitHub rate limit reached. Try again shortly.",
                headers={"Retry-After": str(exc.retry_after)},
            ),
            request_id,
        )
    except gh.NotConfigured:
        return error(ApiError(503, "github_not_configured", "The GitHub App is not configured."), request_id)
    except gh.GitHubError as exc:
        log(logger, logging.WARNING, "github call failed", route=route_key, github_status=exc.status)
        return error(ApiError(502, "github_error", "GitHub returned an error. Try again later."), request_id)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
        log(logger, logging.ERROR, "dependency failure", route=route_key, error_code=code, request_id=request_id)
        return error(unavailable(), request_id)
    except Exception:
        logger.exception("unexpected dashboard failure", extra={"fields": {"route": route_key}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
