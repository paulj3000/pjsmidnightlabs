"""Execution settings, emergency stop and project execution policy: safe defaults, confirmations, audit."""

from __future__ import annotations

import pytest

from backend_helpers import dash
from orch_helpers import (
    CONFIRM,
    ORCH,
    account_id_for,
    create_project,
    enable_execution,
    enable_project,
    heartbeat,
    orch,
    register_host,
    setup_executable_host,
)

JOB_ID = "job_" + "0" * 26
POLICY = "/v1/projects/{projectId}/execution-policy"


def test_everything_disabled_by_default(aws):
    from execution import settings

    status, data = dash("GET /v1/execution/settings")
    assert status == 200
    data = data["data"]
    assert data["remote_execution_enabled"] is False
    assert data["automatic_dispatch_enabled"] is False
    assert data["emergency_stop"] is False and data["version"] == 1
    project = create_project()
    policy = dash(f"GET {POLICY}", path_params={"projectId": project})[1]["data"]
    assert policy["execution_enabled"] is False and policy["kill_switch"] is False
    assert policy["allowed_repositories"] == [] and policy["allowed_providers"] == []
    allowed, reasons = settings.execution_allowed(account_id_for(), project)
    assert allowed is False
    assert reasons == ["remote_execution_disabled", "project_execution_disabled"]
    host = register_host()
    assert host["config"]["execution_allowed"] is False
    assert (
        dash("GET /v1/hosts/{hostId}", path_params={"hostId": host["host_id"]})[1]["data"]["execution_enabled"] is False
    )


@pytest.mark.parametrize("field", ["remote_execution_enabled", "automatic_dispatch_enabled"])
def test_enabling_requires_confirm(aws, field):
    status, data = dash("PUT /v1/execution/settings", body={field: True})
    assert status == 422 and data["error"]["code"] == "confirmation_required"
    status, data = dash("PUT /v1/execution/settings", body={field: True, "confirm": "enable remote execution"})
    assert status == 422
    status, data = dash("PUT /v1/execution/settings", body={field: True, "confirm": CONFIRM})
    assert status == 200 and data["data"][field] is True and data["data"]["version"] == 2
    # Turning off needs no confirmation.
    status, data = dash("PUT /v1/execution/settings", body={field: False})
    assert status == 200 and data["data"][field] is False


def test_settings_validation_concurrency_and_audit(aws):
    status, data = dash("PUT /v1/execution/settings", body={"emergency_stop": False, "lease_seconds": 120})
    assert status == 200 and data["data"]["lease_seconds"] == 120  # emergency_stop is read-only here
    assert data["data"]["emergency_stop"] is False
    for bad in (
        {"lease_seconds": 5},
        {"heartbeat_interval_seconds": "60"},
        {"remote_execution_enabled": "true"},
        {"surprise": 1},
        {"delayed_after_seconds": 700},  # must be below offline_after_seconds (600)
    ):
        assert dash("PUT /v1/execution/settings", body=bad)[0] == 422, bad
    status, data = dash("PUT /v1/execution/settings", body={"max_attempts": 5, "expected_version": 1})
    assert status == 409 and data["error"]["code"] == "version_conflict"
    status, data = dash("PUT /v1/execution/settings", body={"max_attempts": 5, "expected_version": 2})
    assert status == 200 and data["data"]["version"] == 3
    actions = [a["action"] for a in dash("GET /v1/audit")[1]["data"]["items"]]
    assert actions.count("execution.settings_updated") == 2


def test_emergency_stop_flow(aws, monkeypatch):
    from execution import jobs, settings

    hook = []
    monkeypatch.setattr(jobs, "on_emergency_stop", lambda *a: hook.append(a) or 3, raising=False)
    env = setup_executable_host()
    account = env["account_id"]
    assert settings.execution_allowed(account, env["project_id"]) == (True, [])
    assert dash("POST /v1/execution/emergency-stop", body={})[0] == 422  # reason required
    status, data = dash("POST /v1/execution/emergency-stop", body={"reason": "Runaway agent"})
    assert status == 200
    data = data["data"]
    assert data["emergency_stop"] is True and data["emergency_stop_reason"] == "Runaway agent"
    assert data["remote_execution_enabled"] is True  # the switch itself is left as configured
    assert len(hook) == 1 and hook[0][0] == account
    assert settings.execution_allowed(account, env["project_id"]) == (False, ["emergency_stop"])
    # Hosts learn about it through heartbeat and config.
    status, hb = heartbeat(env["credential"])
    assert hb["data"]["emergency_stop"] is True
    config = orch(f"GET {ORCH}/config", env["credential"])[1]["data"]
    assert config["execution_allowed"] is False and "emergency_stop" in config["blocked_reasons"]
    # PUT cannot clear it.
    dash("PUT /v1/execution/settings", body={"emergency_stop": False})
    assert dash("GET /v1/execution/settings")[1]["data"]["emergency_stop"] is True
    # Clearing needs a reason and the confirmation.
    assert dash("POST /v1/execution/emergency-stop/clear", body={"reason": "fixed"})[0] == 422
    assert dash("POST /v1/execution/emergency-stop/clear", body={"confirm": CONFIRM})[0] == 422
    status, data = dash("POST /v1/execution/emergency-stop/clear", body={"reason": "fixed", "confirm": CONFIRM})
    assert status == 200 and data["data"]["emergency_stop"] is False
    assert settings.execution_allowed(account, env["project_id"]) == (True, [])
    actions = [a["action"] for a in dash("GET /v1/audit")[1]["data"]["items"]]
    assert "execution.emergency_stop" in actions and "execution.emergency_stop_cleared" in actions
    assert dash("GET /v1/activity", query={"type": "execution.emergency_stop"})[1]["data"]["items"]


def test_emergency_stop_cancels_listed_jobs_in_heartbeat(aws, monkeypatch):
    from hosts import health

    env = setup_executable_host()
    monkeypatch.setattr(
        health,
        "load_jobs",
        lambda _a, _ids: [{"job_id": JOB_ID, "host_id": env["host_id"], "status": "running"}],
    )
    assert heartbeat(env["credential"], running_jobs=[{"job_id": JOB_ID}])[1]["data"]["cancel_job_ids"] == []
    dash("POST /v1/execution/emergency-stop", body={"reason": "stop"})
    assert heartbeat(env["credential"], running_jobs=[{"job_id": JOB_ID}])[1]["data"]["cancel_job_ids"] == [JOB_ID]


def test_emergency_stop_works_without_stored_settings_and_on_hook_failure(aws, monkeypatch):
    from execution import jobs

    def boom(*_a):
        raise RuntimeError("bug")

    monkeypatch.setattr(jobs, "on_emergency_stop", boom, raising=False)
    status, data = dash("POST /v1/execution/emergency-stop", body={"reason": "precaution"})
    assert status == 200 and data["data"]["emergency_stop"] is True


def test_project_policy(aws, monkeypatch):
    from execution import jobs, settings

    kill = []
    monkeypatch.setattr(jobs, "on_project_kill_switch", lambda *a: kill.append(a), raising=False)
    project = create_project()
    path = {"projectId": project}
    status, data = dash(f"PUT {POLICY}", path_params=path, body={"execution_enabled": True})
    assert status == 422 and data["error"]["code"] == "confirmation_required"
    status, data = dash(f"PUT {POLICY}", path_params=path, body={"automatic_dispatch_enabled": True})
    assert status == 422
    policy = enable_project(project, repositories=["acme/app", "acme/app"], providers=["simulated", "codex"])
    assert policy["execution_enabled"] is True and policy["allowed_repositories"] == ["acme/app"]
    assert policy["allowed_providers"] == ["simulated", "codex"]
    for bad in (
        {"allowed_repositories": ["not a repo"]},
        {"allowed_repositories": "acme/app"},
        {"allowed_providers": ["shell"]},
        {"kill_switch": "on"},
        {"project_id": "x", "unknown": 1},
    ):
        assert dash(f"PUT {POLICY}", path_params=path, body=bad)[0] == 422, bad
    enable_execution()
    account = account_id_for()
    assert settings.execution_allowed(account, project) == (True, [])
    status, data = dash(f"PUT {POLICY}", path_params=path, body={"kill_switch": True})
    assert status == 200 and data["data"]["kill_switch"] is True
    assert kill and kill[0][1] == project
    assert settings.execution_allowed(account, project) == (False, ["project_kill_switch"])
    # Clearing the kill switch re-enables execution, so it needs the confirmation.
    assert dash(f"PUT {POLICY}", path_params=path, body={"kill_switch": False})[0] == 422
    status, data = dash(f"PUT {POLICY}", path_params=path, body={"kill_switch": False, "confirm": CONFIRM})
    assert status == 200 and data["data"]["kill_switch"] is False
    version = data["data"]["version"]
    status, data = dash(f"PUT {POLICY}", path_params=path, body={"require_approval": False, "expected_version": 1})
    assert status == 409
    status, data = dash(
        f"PUT {POLICY}", path_params=path, body={"require_approval": False, "expected_version": version}
    )
    assert status == 200
    actions = [a["action"] for a in dash("GET /v1/audit")[1]["data"]["items"]]
    assert "execution.project_policy_updated" in actions


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_project_policy_cross_account_404(aws, method):
    project = create_project("user-a")
    body = {"execution_enabled": True, "confirm": CONFIRM} if method == "PUT" else None
    status, _ = dash(f"{method} {POLICY}", "user-b", path_params={"projectId": project}, body=body)
    assert status == 404
    status, _ = dash(f"{method} {POLICY}", "user-b", path_params={"projectId": "prj_nope"}, body=body)
    assert status == 404
    policy = dash(f"GET {POLICY}", "user-a", path_params={"projectId": project})[1]["data"]
    assert policy["execution_enabled"] is False


def test_settings_are_per_account(aws):
    enable_execution("user-a")
    dash("POST /v1/execution/emergency-stop", "user-a", body={"reason": "a only"})
    other = dash("GET /v1/execution/settings", "user-b")[1]["data"]
    assert other["remote_execution_enabled"] is False and other["emergency_stop"] is False
    status, _ = dash("POST /v1/execution/emergency-stop/clear", "user-b", body={"reason": "x", "confirm": CONFIRM})
    assert status == 200
    assert dash("GET /v1/execution/settings", "user-a")[1]["data"]["emergency_stop"] is True
