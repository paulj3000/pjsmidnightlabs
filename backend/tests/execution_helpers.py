"""Helpers for the execution-jobs test modules (profiles, prompts, jobs, dispatch, claims, leases, logs).

Hosts, settings and policies are set up through the real routes (``orch_helpers``). Tasks come from the v0.4
Task Manager, which may still be a stub in this branch: ``make_task`` writes a task item at its documented key
(``ACCT#<a>#WORK#<project_id>`` / ``TASK#<task_id>``), which is what ``work.tasks.get_task`` reads.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from backend_helpers import dash
from orch_helpers import ORCH, account_id_for, heartbeat, orch, setup_executable_host
from shared import db
from shared.ids import ulid

_TASK_NUMBERS: dict[str, int] = {}


def make_task(account_id: str, project_id: str, **fields: Any) -> dict[str, Any]:
    from work.keys import TASK, work_partition

    number = _TASK_NUMBERS.get(project_id, 0) + 1
    _TASK_NUMBERS[project_id] = number
    task_id = f"tsk_{ulid().lower()}"
    item: dict[str, Any] = {
        "pk": work_partition(account_id, project_id),
        "sk": f"{TASK}{task_id}",
        "account_id": account_id,
        "project_id": project_id,
        "task_id": task_id,
        "number": number,
        "key": f"TASK-{number}",
        "title": "Add login rate limiting",
        "description": "Limit failed logins to 5 per minute per account.",
        "acceptance_criteria": [
            {"id": "ac1", "text": "Sixth failed login within a minute is rejected", "met": False, "evidence": None}
        ],
        "type": "feature",
        "priority": "high",
        "status": "ready_for_development",
        "repository": "acme/app",
        "pull_requests": [],
        "commits": [],
        "defect_ids": [],
        "test_case_ids": [],
        "version": 1,
        "created_at": "2026-12-01T00:00:00.000Z",
        "updated_at": "2026-12-01T00:00:00.000Z",
    }
    item.update(fields)
    db.platform_table().put_item(Item=item)
    return item


def create_execution_profile(sub: str = "user-a", **fields: Any) -> dict[str, Any]:
    payload = {"name": "Simulated", "provider": "simulated", "command_template": "simulated_success", **fields}
    status, body = dash("POST /v1/execution-profiles", sub, body=payload)
    assert status == 201, body
    return body["data"]


def create_agent_profile(sub: str, project_id: str, execution_profile_id: str, **fields: Any) -> dict[str, Any]:
    payload = {
        "name": "Sim agent",
        "provider": "simulated",
        "execution_profile_id": execution_profile_id,
        "project_ids": [project_id],
        "role": "backend_developer",
        "repositories": ["acme/app"],
        **fields,
    }
    status, body = dash("POST /v1/agent-profiles", sub, body=payload)
    assert status == 201, body
    return body["data"]


def job_call(method: str, suffix: str, job_id: str, sub: str = "user-a", **kw: Any):
    return dash(f"{method} /v1/jobs/{{jobId}}{suffix}", sub, path_params={"jobId": job_id}, **kw)


def create_job(env: dict[str, Any], sub: str = "user-a", task: dict | None = None, **payload: Any) -> dict:
    task = task or env["task"]
    body = {"agent_profile_id": env["agent"]["agent_profile_id"], **payload}
    status, data = dash(
        "POST /v1/projects/{projectId}/tasks/{taskId}/jobs",
        sub,
        path_params={"projectId": env["project_id"], "taskId": task["task_id"]},
        body=body,
    )
    assert status == 201, data
    return data["data"]


def approve(job: dict[str, Any], sub: str = "user-a") -> dict[str, Any]:
    status, data = job_call("POST", "/submit", job["job_id"], sub)
    assert status == 200, data
    if data["data"]["status"] == "awaiting_approval":
        status, data = job_call("POST", "/approve", job["job_id"], sub, body={"prompt_hash": job["prompt_hash"]})
        assert status == 200, data
    return data["data"]


def dispatch(job_id: str, sub: str = "user-a", **payload: Any) -> dict[str, Any]:
    status, data = job_call("POST", "/dispatch", job_id, sub, body=payload)
    assert status == 200, data
    return data["data"]


def ready_job(env: dict[str, Any], sub: str = "user-a", **payload: Any) -> dict[str, Any]:
    """Created, submitted, approved and dispatched to the environment's host."""
    job = create_job(env, sub, **payload)
    approve(job, sub)
    return dispatch(job["job_id"], sub, host_id=env["host_id"])


def claim(credential: str, max_jobs: int = 1) -> list[dict[str, Any]]:
    status, data = orch(f"POST {ORCH}/jobs/claim", credential, body={"max_jobs": max_jobs})
    assert status == 200, data
    return data["data"]["jobs"]


def host_call(action: str, credential: str, job_id: str, body: dict[str, Any], **kw: Any):
    return orch(f"POST {ORCH}/jobs/{{jobId}}/{action}", credential, path_params={"jobId": job_id}, body=body, **kw)


def lease(credential: str, assignment: dict[str, Any], **fields: Any):
    body = {"lease_id": assignment["lease_id"], "fence": assignment["fence"], **fields}
    return host_call("lease", credential, assignment["job_id"], body)


def complete(credential: str, assignment: dict[str, Any], outcome: str = "completed", **fields: Any):
    body = {
        "lease_id": assignment["lease_id"],
        "fence": assignment["fence"],
        "attempt": assignment["attempt"],
        "outcome": outcome,
        **fields,
    }
    return host_call("complete", credential, assignment["job_id"], body)


def get_job(job_id: str, sub: str = "user-a") -> dict[str, Any]:
    status, data = job_call("GET", "", job_id, sub)
    assert status == 200, data
    return data["data"]


def setup_env(sub: str = "user-a", *, max_concurrent: int = 2, agent: dict | None = None, **exec_fields: Any):
    """Executable host + profiles + one task. Returns a dict with everything a test needs."""
    env = setup_executable_host(sub, max_concurrent=max_concurrent)
    execution = create_execution_profile(sub, **exec_fields)
    agent_profile = create_agent_profile(sub, env["project_id"], execution["execution_profile_id"], **(agent or {}))
    env["account_id"] = env.get("account_id") or account_id_for(sub)
    env["execution"] = execution
    env["agent"] = agent_profile
    env["task"] = make_task(env["account_id"], env["project_id"])
    env["sub"] = sub
    return env


def second_host(env: dict[str, Any], sub: str = "user-a", **facts: Any) -> dict[str, Any]:
    from orch_helpers import enable_host, register_host

    host = register_host(sub, hostname="build-02", display_name="Build host 02", **facts)
    enable_host(host["host_id"], sub)
    status, data = heartbeat(host["credential"])
    assert status == 200, data
    return host


class Clock:
    """Moves the execution workstream's clock (``execution.clock.now``) forward."""

    def __init__(self, monkeypatch) -> None:
        from execution import clock

        self._clock = clock
        monkeypatch.setattr(clock, "OFFSET", timedelta())

    def now(self) -> datetime:
        return self._clock.now()

    def advance(self, seconds: float) -> None:
        self._clock.OFFSET = self._clock.OFFSET + timedelta(seconds=seconds)


@pytest.fixture(name="clock")
def clock_fixture(monkeypatch):
    return Clock(monkeypatch)
