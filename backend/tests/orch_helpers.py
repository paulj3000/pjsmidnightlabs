"""Shared helpers for Remote Orchestrator (v0.5) tests (stable: other v0.5 test modules import these).

Typical setup of an executable host::

    env = setup_executable_host("user-a")        # settings on, project policy on, host enrolled + enabled
    status, body = orch("POST /v1/orchestrator/jobs/claim", env["credential"], body={"max_jobs": 1})

Everything here goes through the real handlers (dashboard Lambda for Cognito routes, the
Orchestrator API Lambda for host routes); nothing writes to DynamoDB directly.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

from backend_helpers import body as response_body
from backend_helpers import dash

CONFIRM = "ENABLE REMOTE EXECUTION"
ORCH = "/v1/orchestrator"


# ---------------------------------------------------------------- accounts / projects


def account_id_for(sub: str = "user-a") -> str:
    """The account id of a signed-in test user (provisioned on first dashboard call)."""
    status, data = dash("GET /v1/account", sub)
    assert status == 200, data
    return data["data"]["account_id"]


def create_project(sub: str = "user-a", name: str = "Orchestrated Project") -> str:
    status, data = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, data
    return data["data"]["project_id"]


# ---------------------------------------------------------------- settings / policy


def enable_execution(sub: str = "user-a", **extra: Any) -> dict[str, Any]:
    """Turn on account remote execution (confirmation included). Extra settings are passed through."""
    payload = {"remote_execution_enabled": True, "confirm": CONFIRM, **extra}
    status, data = dash("PUT /v1/execution/settings", sub, body=payload)
    assert status == 200, data
    return data["data"]


def enable_project(
    project_id: str,
    sub: str = "user-a",
    *,
    repositories: tuple[str, ...] | list[str] = ("acme/app",),
    providers: tuple[str, ...] | list[str] = ("simulated",),
    **extra: Any,
) -> dict[str, Any]:
    """Turn on a project's execution policy with allowed repositories/providers."""
    payload = {
        "execution_enabled": True,
        "allowed_repositories": list(repositories),
        "allowed_providers": list(providers),
        "confirm": CONFIRM,
        **extra,
    }
    status, data = dash(
        "PUT /v1/projects/{projectId}/execution-policy", sub, path_params={"projectId": project_id}, body=payload
    )
    assert status == 200, data
    return data["data"]


# ---------------------------------------------------------------- enrollment / host API


def create_enrollment_token(sub: str = "user-a", **payload: Any) -> dict[str, Any]:
    """POST /v1/hosts/enrollment-tokens; returns the one-time creation response (includes ``token``)."""
    status, data = dash("POST /v1/hosts/enrollment-tokens", sub, body=payload)
    assert status == 201, data
    return data["data"]


def host_facts(**overrides: Any) -> dict[str, Any]:
    facts: dict[str, Any] = {
        "hostname": "build-01",
        "display_name": "Build host 01",
        "os": "linux",
        "os_version": "Ubuntu 24.04",
        "architecture": "x86_64",
        "cpu_count": 8,
        "memory_mb": 16384,
        "disk_total_mb": 512000,
        "disk_free_mb": 256000,
        "orchestrator_version": "0.5.0",
        "providers": [{"provider": "simulated", "available": True, "version": "1.0.0", "authenticated": None}],
        "operation_mode": "managed",
        "local_execution_enabled": True,
        "max_concurrent": 2,
        "tags": ["linux"],
    }
    facts.update(overrides)
    return facts


def host_headers(
    credential: str | None,
    *,
    request_id: str | None = None,
    timestamp: str | None = None,
    skew_seconds: int = 0,
) -> dict[str, str]:
    """Headers of a host request: bearer credential, fresh request id and current timestamp."""
    from shared.timeutil import iso, now

    headers = {
        "content-type": "application/json",
        "x-pml-request-id": request_id or str(uuid.uuid4()),
        "x-pml-timestamp": timestamp or iso(now() + timedelta(seconds=skew_seconds)),
    }
    if credential is not None:
        headers["authorization"] = f"Bearer {credential}"
    return headers


def orch_event(
    route_key: str,
    credential: str | None = None,
    *,
    body: Any = None,
    path_params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    request_id: str | None = None,
    timestamp: str | None = None,
    skew_seconds: int = 0,
) -> dict[str, Any]:
    """An API Gateway (payload 2.0) event for the Orchestrator API Lambda. No Cognito claims."""
    method, path = route_key.split(" ", 1)
    hdrs = host_headers(credential, request_id=request_id, timestamp=timestamp, skew_seconds=skew_seconds)
    if headers is not None:
        hdrs.update(headers)
    raw_path = path
    for key, value in (path_params or {}).items():
        raw_path = raw_path.replace("{" + key + "}", value)
    event: dict[str, Any] = {
        "version": "2.0",
        "routeKey": route_key,
        "rawPath": raw_path,
        "headers": hdrs,
        "requestContext": {"requestId": "req-orch", "http": {"method": method, "path": raw_path}},
        "pathParameters": path_params,
        "queryStringParameters": None,
        "isBase64Encoded": False,
    }
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body)
    return event


def orch(route_key: str, credential: str | None, **kw: Any) -> tuple[int, dict[str, Any]]:
    """Call the Orchestrator API Lambda as a host; returns (status, body)."""
    from orchestrator_api import handler as orchestrator

    resp = orchestrator.handler(orch_event(route_key, credential, **kw), None)
    return resp["statusCode"], response_body(resp)


def register_host(sub: str = "user-a", token: str | None = None, **facts: Any) -> dict[str, Any]:
    """Enroll a host (new token unless given); returns ``{host_id, credential, config}``."""
    if token is None:
        token = create_enrollment_token(sub)["token"]
    status, data = orch(f"POST {ORCH}/register", token, body=host_facts(**facts))
    assert status == 201, data
    return data["data"]


def heartbeat(credential: str, **fields: Any) -> tuple[int, dict[str, Any]]:
    payload: dict[str, Any] = {
        "cpu_percent": 10.0,
        "memory_percent": 20.0,
        "disk_percent": 30.0,
        "local_execution_enabled": True,
        "running_jobs": [],
        "agents": [],
        "conflicts": [],
        "errors": [],
    }
    payload.update(fields)
    return orch(f"POST {ORCH}/heartbeat", credential, body=payload)


def enable_host(host_id: str, sub: str = "user-a", **extra: Any) -> dict[str, Any]:
    """PATCH execution_enabled=true with the confirmation string."""
    status, data = dash(
        "PATCH /v1/hosts/{hostId}",
        sub,
        path_params={"hostId": host_id},
        body={"execution_enabled": True, "confirm": CONFIRM, **extra},
    )
    assert status == 200, data
    return data["data"]


def get_host(host_id: str, sub: str = "user-a") -> dict[str, Any]:
    status, data = dash("GET /v1/hosts/{hostId}", sub, path_params={"hostId": host_id})
    assert status == 200, data
    return data["data"]


def setup_executable_host(
    sub: str = "user-a",
    *,
    project_id: str | None = None,
    repositories: tuple[str, ...] | list[str] = ("acme/app",),
    providers: tuple[str, ...] | list[str] = ("simulated",),
    max_concurrent: int = 2,
) -> dict[str, Any]:
    """Account execution on, project policy on, one enrolled host with execution enabled and a heartbeat.

    Returns ``{account_id, project_id, host_id, credential, config}``.
    """
    account_id = account_id_for(sub)
    project_id = project_id or create_project(sub)
    enable_execution(sub)
    enable_project(project_id, sub, repositories=repositories, providers=providers)
    host = register_host(sub, max_concurrent=max_concurrent)
    enable_host(host["host_id"], sub)
    status, data = heartbeat(host["credential"])
    assert status == 200, data
    return {"account_id": account_id, "project_id": project_id, **host}
