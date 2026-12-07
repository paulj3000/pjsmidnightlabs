"""Shared helpers for QA Manager tests (stable: other QA test modules import these)."""

from __future__ import annotations

from typing import Any

from backend_helpers import dash

QA = "/v1/qa/projects/{projectId}"


def create_project(sub: str = "user-a", name: str = "QA Project") -> str:
    status, body = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, body
    return body["data"]["project_id"]


def qa(method: str, path: str, project_id: str, sub: str = "user-a", *, params: dict | None = None, **kw: Any):
    """Call a QA route: ``qa("GET", "/plans/{planId}", pid, params={"planId": ...})``."""
    return dash(f"{method} {QA}{path}", sub, path_params={"projectId": project_id, **(params or {})}, **kw)


def create_case(project_id: str, sub: str = "user-a", **fields: Any) -> dict[str, Any]:
    payload = {
        "title": "Login works",
        "steps": [
            {"instruction": "Open the login page", "expected_result": "Form shown"},
            {"instruction": "Submit valid credentials", "expected_result": "Dashboard shown"},
        ],
        **fields,
    }
    status, body = qa("POST", "/cases", project_id, sub, body=payload)
    assert status == 201, body
    return body["data"]


def create_plan(project_id: str, case_ids: list[str] | None = None, sub: str = "user-a", **fields: Any) -> dict:
    payload = {"name": "Release plan", "case_ids": case_ids or [], **fields}
    status, body = qa("POST", "/plans", project_id, sub, body=payload)
    assert status == 201, body
    return body["data"]


def create_run(project_id: str, plan_id: str, sub: str = "user-a", **fields: Any) -> dict[str, Any]:
    payload = {"plan_id": plan_id, "environment": "staging", **fields}
    status, body = qa("POST", "/runs", project_id, sub, body=payload)
    assert status == 201, body
    return body["data"]


def finalize(project_id: str, run_id: str, case_id: str, sub: str = "user-a", **payload: Any) -> dict[str, Any]:
    status, body = qa(
        "POST",
        "/runs/{runId}/executions/{caseId}/finalize",
        project_id,
        sub,
        params={"runId": run_id, "caseId": case_id},
        body=payload,
    )
    assert status == 200, body
    return body["data"]
