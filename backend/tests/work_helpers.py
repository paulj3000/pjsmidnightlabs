"""Shared helpers for Task Manager (v0.4) tests (stable: other work test modules import these)."""

from __future__ import annotations

from typing import Any

from backend_helpers import dash

WORK = "/v1/projects/{projectId}"


def create_project(sub: str = "user-a", name: str = "Work Project") -> str:
    status, body = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, body
    return body["data"]["project_id"]


def work(method: str, path: str, project_id: str, sub: str = "user-a", *, params: dict | None = None, **kw: Any):
    """Call a project-scoped work route: ``work("GET", "/tasks/{taskId}", pid, params={"taskId": ...})``."""
    return dash(f"{method} {WORK}{path}", sub, path_params={"projectId": project_id, **(params or {})}, **kw)


def create_task(project_id: str, sub: str = "user-a", **fields: Any) -> dict[str, Any]:
    payload = {"title": "Implement login", **fields}
    status, body = work("POST", "/tasks", project_id, sub, body=payload)
    assert status == 201, body
    return body["data"]


def transition(project_id: str, task_id: str, to: str, sub: str = "user-a", **kw: Any):
    """POST a transition; returns ``(status, body)``. Extra kwargs go into the request body."""
    return work(
        "POST", "/tasks/{taskId}/transition", project_id, sub, params={"taskId": task_id}, body={"to": to, **kw}
    )
