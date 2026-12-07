"""Project command center: one fail-soft aggregate of tasks, execution state, agents, hosts, jobs, repos, QA."""

from __future__ import annotations

from execution_helpers import claim, complete, create_job, job_call, make_task, ready_job, setup_env
from orch_helpers import account_id_for, dash

SECTIONS = (
    "tasks",
    "requirements",
    "milestones",
    "execution",
    "agents",
    "hosts",
    "jobs",
    "recent_jobs",
    "repositories",
    "qa",
    "readiness",
    "activity",
    "attention",
    "unavailable",
)


def _cc(project_id, sub="user-a"):
    return dash("GET /v1/projects/{projectId}/command-center", sub, path_params={"projectId": project_id})


def test_command_center_aggregates_project_state(aws):
    env = setup_env(agent={"max_concurrent": 2})
    make_task(env["account_id"], env["project_id"], status="blocked", blocked_reason="waiting on API keys")
    waiting = create_job(env, task=make_task(env["account_id"], env["project_id"]))
    status, data = job_call("POST", "/submit", waiting["job_id"])
    assert status == 200 and data["data"]["status"] == "awaiting_approval"
    ready_job(env)
    a = claim(env["credential"])[0]
    pr = {"repository": "acme/app", "number": 42, "url": "https://github.com/acme/app/pull/42"}
    assert complete(env["credential"], a, outcome="failed", pull_requests=[pr])[0] == 200

    status, data = _cc(env["project_id"])
    assert status == 200, data
    cc = data["data"]
    for name in SECTIONS:
        assert name in cc, name
    assert cc["unavailable"] == []
    assert cc["tasks"]["blocked"] == 1 and cc["tasks"]["blocked_items"][0]["blocked_reason"] == "waiting on API keys"
    assert cc["execution"]["remote_execution_enabled"] is True
    assert cc["execution"]["automatic_dispatch_enabled"] is False
    assert cc["execution"]["allowed_repositories"] == ["acme/app"]
    assert [x["agent_profile_id"] for x in cc["agents"]] == [env["agent"]["agent_profile_id"]]
    assert [h["host_id"] for h in cc["hosts"]] == [env["host_id"]]
    assert [j["job_id"] for j in cc["jobs"]] == [waiting["job_id"]]
    assert [j["job_id"] for j in cc["recent_jobs"]] == [a["job_id"]]
    repo = next(r for r in cc["repositories"] if r["repository"] == "acme/app")
    assert repo["pull_request_numbers"] == [42] and repo["branches"] >= 1
    messages = " | ".join(x["message"] for x in cc["attention"])
    assert "awaits approval" in messages and "failed" in messages and "is blocked" in messages


def test_command_center_sections_fail_soft(aws, monkeypatch):
    from execution import command_center

    env = setup_env()

    def boom(*_a, **_k):
        raise RuntimeError("down")

    monkeypatch.setattr(command_center, "_milestones", boom)
    monkeypatch.setattr(command_center, "_qa", boom)
    status, data = _cc(env["project_id"])
    assert status == 200, data
    cc = data["data"]
    assert sorted(cc["unavailable"]) == ["milestones", "qa"]
    assert cc["milestones"] == [] and cc["readiness"] is None and "tasks" in cc


def test_command_center_reflects_emergency_stop(aws):
    env = setup_env()
    status, data = dash("POST /v1/execution/emergency-stop", "user-a", body={"reason": "test"})
    assert status == 200, data
    cc = _cc(env["project_id"])[1]["data"]
    assert cc["execution"]["emergency_stop"] is True
    assert cc["attention"][0]["severity"] == "critical"


def test_command_center_is_account_isolated(aws):
    env = setup_env()
    account_id_for("user-b")
    assert _cc(env["project_id"], "user-b")[0] == 404
    assert _cc("prj_" + "0" * 26)[0] == 404
