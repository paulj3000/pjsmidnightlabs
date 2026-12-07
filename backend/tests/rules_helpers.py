"""Shared helpers for workflow-rule and notification v2 tests."""

from __future__ import annotations

from typing import Any

from backend_helpers import dash


def account_id(sub: str = "user-a") -> str:
    status, body = dash("GET /v1/account", sub)
    assert status == 200, body
    return body["data"]["account_id"]


def create_project(sub: str = "user-a", name: str = "Rules Project") -> str:
    status, body = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, body
    return body["data"]["project_id"]


def create_rule(sub: str = "user-a", **fields: Any) -> dict[str, Any]:
    payload = {"name": "Notify on job failure", "trigger": "job.failed", "action": "notify", **fields}
    status, body = dash("POST /v1/rules", sub, body=payload)
    assert status == 201, body
    return body["data"]


def rule_route(method: str, suffix: str, rule_id: str, sub: str = "user-a", **kw: Any):
    return dash(f"{method} /v1/rules/{{ruleId}}{suffix}", sub, path_params={"ruleId": rule_id}, **kw)


def executions(rule_id: str, sub: str = "user-a") -> list[dict[str, Any]]:
    status, body = rule_route("GET", "/executions", rule_id, sub)
    assert status == 200, body
    return body["data"]["items"]


def recommendations(sub: str = "user-a", **query: str) -> list[dict[str, Any]]:
    status, body = dash("GET /v1/recommendations", sub, query=query or None)
    assert status == 200, body
    return body["data"]["items"]


def rec_route(action: str, rec_id: str, sub: str = "user-a"):
    return dash(
        f"POST /v1/recommendations/{{recommendationId}}/{action}", sub, path_params={"recommendationId": rec_id}
    )


def inbox(sub: str = "user-a", **query: str) -> dict[str, Any]:
    status, body = dash("GET /v1/notifications", sub, query=query or None)
    assert status == 200, body
    return body["data"]


def stored(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in data["items"] if n.get("source") == "stored"]
