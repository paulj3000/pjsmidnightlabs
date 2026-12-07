"""Execution jobs: creation from a task, approval bound to the prompt hash, editing, lifecycle routes,
history/list/overview and account isolation."""

from __future__ import annotations

import pytest

from backend_helpers import dash
from execution_helpers import (
    approve,
    claim,
    complete,
    create_job,
    dispatch,
    get_job,
    job_call,
    lease,
    make_task,
    ready_job,
    setup_env,
)
from orch_helpers import account_id_for, create_project


def test_create_job_from_task_is_a_draft_with_snapshot(aws):
    env = setup_env()
    job = create_job(env)
    assert job["status"] == "draft"
    assert job["task_key"] == env["task"]["key"]
    assert job["provider"] == "simulated" and job["command_template"] == "simulated_success"
    assert job["repository"] == "acme/app" and job["working_directory_ref"] == "acme/app"
    assert job["target_branch"] == "pml/task-1"
    assert job["acceptance_criteria"] == ["Sixth failed login within a minute is rejected"]
    assert len(job["prompt_hash"]) == 64
    assert "BEGIN UNTRUSTED DATA (task_description)" in job["prompt"]
    assert job["priority"] == "high"
    assert job["approved"] is False and job["attempt"] == 0


def test_create_job_rejects_unknown_and_command_fields(aws):
    env = setup_env()
    for extra in ({"command": "ls"}, {"args": ["-rf"]}, {"shell": "bash"}, {"env": {"A": "1"}}):
        status, data = dash(
            "POST /v1/projects/{projectId}/tasks/{taskId}/jobs",
            "user-a",
            path_params={"projectId": env["project_id"], "taskId": env["task"]["task_id"]},
            body={"agent_profile_id": env["agent"]["agent_profile_id"], **extra},
        )
        assert status == 422, (extra, data)
    status, data = dash(
        "PATCH /v1/jobs/{jobId}",
        "user-a",
        path_params={"jobId": create_job(env)["job_id"]},
        body={"command": "ls"},
    )
    assert status == 422


def test_create_job_with_explicit_prompt_and_template(aws):
    from execution.prompts import BUILTIN_BY_KIND

    env = setup_env()
    job = create_job(env, prompt="Do the thing carefully.")
    assert job["prompt"] == "Do the thing carefully."
    review = BUILTIN_BY_KIND["code_review"]
    job2 = create_job(env, template_id=review["template_id"])
    assert job2["template_id"] == review["template_id"]
    assert "Review the changes" in job2["prompt"]
    status, _data = dash(
        "POST /v1/projects/{projectId}/tasks/{taskId}/jobs",
        "user-a",
        path_params={"projectId": env["project_id"], "taskId": env["task"]["task_id"]},
        body={"agent_profile_id": env["agent"]["agent_profile_id"], "template_id": "ptm_" + "x" * 26},
    )
    assert status == 422


def test_submit_and_approve_bound_to_prompt_hash(aws):
    env = setup_env()
    job = create_job(env)
    status, data = job_call("POST", "/submit", job["job_id"])
    assert status == 200 and data["data"]["status"] == "awaiting_approval"
    status, data = job_call("POST", "/approve", job["job_id"], body={"prompt_hash": "0" * 64})
    assert status == 409 and data["error"]["code"] == "prompt_changed"
    status, data = job_call("POST", "/approve", job["job_id"], body={})
    assert status == 422
    status, data = job_call("POST", "/approve", job["job_id"], body={"prompt_hash": job["prompt_hash"]})
    assert status == 200, data
    approved = data["data"]
    assert approved["status"] == "queued" and approved["approved"] is True and approved["approved_by"]
    history = job_call("GET", "/history", job["job_id"])[1]["data"]
    assert history["approvals"][0]["decision"] == "approved"
    assert history["approvals"][0]["prompt_hash"] == job["prompt_hash"]
    assert [h["to"] for h in history["history"]] == ["draft", "awaiting_approval", "queued"]


def test_prompt_change_invalidates_approval(aws):
    env = setup_env()
    job = create_job(env)
    approve(job)
    dispatched = dispatch(job["job_id"], host_id=env["host_id"])
    assert dispatched["host_id"] == env["host_id"]
    status, data = job_call("PATCH", "", job["job_id"], body={"prompt": "A different prompt."})
    assert status == 200, data
    changed = data["data"]
    assert changed["status"] == "awaiting_approval"
    assert changed["prompt_hash"] != job["prompt_hash"]
    assert changed["approved"] is False and changed["host_id"] is None
    assert claim(env["credential"]) == []
    # The old hash can no longer approve; the new one can.
    status, data = job_call("POST", "/approve", job["job_id"], body={"prompt_hash": job["prompt_hash"]})
    assert status == 409
    status, data = job_call("POST", "/approve", job["job_id"], body={"prompt_hash": changed["prompt_hash"]})
    assert status == 200 and data["data"]["status"] == "queued"


def test_branch_change_also_invalidates_approval(aws):
    env = setup_env()
    job = create_job(env)
    approve(job)
    status, data = job_call("PATCH", "", job["job_id"], body={"target_branch": "feature/other"})
    assert status == 200 and data["data"]["status"] == "awaiting_approval"


def test_priority_change_keeps_approval(aws):
    env = setup_env()
    job = create_job(env)
    approve(job)
    status, data = job_call("PATCH", "", job["job_id"], body={"priority": "critical"})
    assert status == 200 and data["data"]["status"] == "queued" and data["data"]["approved"] is True


def test_patch_with_stale_expected_version_conflicts(aws):
    env = setup_env()
    job = create_job(env)
    status, data = job_call("PATCH", "", job["job_id"], body={"prompt": "x", "expected_version": 99})
    assert status == 409 and data["error"]["code"] == "version_conflict"


def test_reject_returns_to_draft(aws):
    env = setup_env()
    job = create_job(env)
    job_call("POST", "/submit", job["job_id"])
    status, data = job_call("POST", "/reject", job["job_id"], body={"reason": "Prompt too vague"})
    assert status == 200 and data["data"]["status"] == "draft"
    history = job_call("GET", "/history", job["job_id"])[1]["data"]
    assert history["approvals"][0]["decision"] == "rejected"


def test_approval_not_required_when_policies_allow(aws):
    from orch_helpers import CONFIRM

    env = setup_env(agent={"approval_policy": "policy"})
    dash("PUT /v1/execution/settings", "user-a", body={"require_approval": False, "confirm": CONFIRM})
    dash(
        "PUT /v1/projects/{projectId}/execution-policy",
        "user-a",
        path_params={"projectId": env["project_id"]},
        body={"require_approval": False, "confirm": CONFIRM},
    )
    job = create_job(env)
    status, data = job_call("POST", "/submit", job["job_id"])
    assert status == 200 and data["data"]["status"] == "queued"
    dispatch(job["job_id"], host_id=env["host_id"])
    assert len(claim(env["credential"])) == 1


def test_cancel_queued_job(aws):
    env = setup_env()
    job = ready_job(env)
    status, data = job_call("POST", "/cancel", job["job_id"], body={"reason": "duplicate"})
    assert status == 200 and data["data"]["status"] == "cancelled"
    status, data = job_call("POST", "/retry", job["job_id"])
    assert status == 409


def test_reschedule(aws):
    env = setup_env()
    job = ready_job(env)
    status, data = job_call("POST", "/reschedule", job["job_id"], body={"scheduled_at": "2099-01-01T00:00:00Z"})
    assert status == 422  # more than 90 days ahead
    from datetime import timedelta

    from shared.timeutil import iso, now

    later = iso(now() + timedelta(days=1))
    status, data = job_call("POST", "/reschedule", job["job_id"], body={"scheduled_at": later})
    assert status == 200 and data["data"]["status"] == "scheduled"
    assert claim(env["credential"]) == []
    status, data = job_call("POST", "/reschedule", job["job_id"], body={"scheduled_at": None})
    assert status == 200 and data["data"]["status"] == "queued"
    assert len(claim(env["credential"])) == 1


def test_safe_retry_only_from_retryable_statuses(aws):
    env = setup_env()
    job = ready_job(env)
    status, data = job_call("POST", "/retry", job["job_id"])
    assert status == 409 and data["error"]["code"] == "not_retryable"  # queued
    a = claim(env["credential"])[0]
    lease(env["credential"], a, status="running")
    complete(env["credential"], a, "failed", exit_code=1, summary="tests failed")
    failed = get_job(job["job_id"])
    assert failed["status"] == "failed" and failed["error"]["code"] == "failed"
    status, data = job_call("POST", "/retry", job["job_id"])
    assert status == 200 and data["data"]["status"] == "queued" and data["data"]["result"] is None
    b = claim(env["credential"])[0]
    assert b["attempt"] == 2
    lease(env["credential"], b, status="running")
    complete(env["credential"], b, "completed")
    status, data = job_call("POST", "/retry", job["job_id"])
    assert status == 409  # completed is final
    attempts = job_call("GET", "/history", job["job_id"])[1]["data"]["attempts"]
    assert [x["outcome"] for x in attempts] == ["failed", "completed"]


def test_reconcile_only_for_recovery_required(aws):
    env = setup_env()
    job = ready_job(env)
    status, data = job_call("POST", "/reconcile", job["job_id"], body={"resolution": "mark_failed", "note": "x"})
    assert status == 409
    a = claim(env["credential"])[0]
    lease(env["credential"], a, status="running")
    complete(env["credential"], a, "interrupted", side_effects_possible=True)
    status, data = job_call("POST", "/reconcile", job["job_id"], body={"resolution": "explode", "note": "x"})
    assert status == 422
    status, data = job_call(
        "POST", "/reconcile", job["job_id"], body={"resolution": "mark_completed_manually", "note": "PR merged by hand"}
    )
    assert status == 200 and data["data"]["status"] == "completed"


def test_list_filters_and_overview(aws):
    env = setup_env()
    t2 = make_task(env["account_id"], env["project_id"])
    j1 = create_job(env)
    j2 = create_job(env, task=t2)
    approve(j2)
    status, data = dash("GET /v1/jobs", "user-a", query={"status": "draft"})
    assert [i["job_id"] for i in data["data"]["items"]] == [j1["job_id"]]
    status, data = dash("GET /v1/jobs", "user-a", query={"task_id": t2["task_id"]})
    assert [i["job_id"] for i in data["data"]["items"]] == [j2["job_id"]]
    status, data = dash("GET /v1/jobs", "user-a", query={"status": "bogus"})
    assert status == 422
    status, data = dash("GET /v1/jobs", "user-a", query={"limit": "1"})
    assert len(data["data"]["items"]) == 1 and data["pagination"]["next_cursor"]
    status, data = dash("GET /v1/jobs/overview", "user-a")
    assert data["data"]["counts"] == {"draft": 1, "queued": 1}


def test_job_completion_never_changes_task_status(aws):
    env = setup_env()
    ready_job(env)
    a = claim(env["credential"])[0]
    lease(env["credential"], a, status="running")
    complete(env["credential"], a, "completed")
    from shared import db
    from work.keys import TASK, work_partition

    task = db.platform_table().get_item(
        Key={"pk": work_partition(env["account_id"], env["project_id"]), "sk": f"{TASK}{env['task']['task_id']}"}
    )["Item"]
    assert task["status"] == "ready_for_development"


def test_job_activity_and_notifications(aws, monkeypatch):
    from execution import bridge

    sent = []
    monkeypatch.setattr(bridge, "notify", lambda account_id, **kw: sent.append(kw))
    env = setup_env()
    job = create_job(env)
    approve(job)
    assert [n["type"] for n in sent] == ["job.awaiting_approval"]
    dispatch(job["job_id"], host_id=env["host_id"])
    a = claim(env["credential"])[0]
    lease(env["credential"], a, status="running")
    complete(env["credential"], a, "failed")
    assert [n["type"] for n in sent] == ["job.awaiting_approval", "job.started", "job.failed"]
    _status, data = dash("GET /v1/activity", "user-a", query={"type": "job.failed"})
    assert data["data"]["items"][0]["details"]["job_id"] == job["job_id"]


# ---------------------------------------------------------------- isolation

JOB_ROUTES = [
    ("GET", ""),
    ("PATCH", ""),
    ("POST", "/submit"),
    ("POST", "/approve"),
    ("POST", "/reject"),
    ("POST", "/dispatch"),
    ("GET", "/dispatch-preview"),
    ("POST", "/cancel"),
    ("POST", "/reschedule"),
    ("POST", "/retry"),
    ("POST", "/reconcile"),
    ("GET", "/history"),
    ("GET", "/events"),
    ("GET", "/log-download"),
]


@pytest.mark.parametrize(("method", "suffix"), JOB_ROUTES)
def test_cross_account_job_routes_are_404(aws, method, suffix):
    env = setup_env()
    job = create_job(env)
    account_id_for("user-b")
    kw = {"body": {}} if method != "GET" else {}
    status, data = job_call(method, suffix, job["job_id"], "user-b", **kw)
    assert status == 404, data
    status, data = job_call(method, suffix, "job_" + "0" * 26, "user-a", **kw)
    assert status == 404, data
    status, data = job_call(method, suffix, "not-an-id", "user-a", **kw)
    assert status == 404, data


def test_cross_account_create_list_and_overview(aws):
    env = setup_env()
    create_job(env)
    other_project = create_project("user-b", "B project")
    status, _data = dash(
        "POST /v1/projects/{projectId}/tasks/{taskId}/jobs",
        "user-b",
        path_params={"projectId": env["project_id"], "taskId": env["task"]["task_id"]},
        body={"agent_profile_id": env["agent"]["agent_profile_id"]},
    )
    assert status == 404
    status, _data = dash(
        "POST /v1/projects/{projectId}/tasks/{taskId}/jobs",
        "user-b",
        path_params={"projectId": other_project, "taskId": env["task"]["task_id"]},
        body={"agent_profile_id": env["agent"]["agent_profile_id"]},
    )
    assert status == 404
    assert dash("GET /v1/jobs", "user-b")[1]["data"]["items"] == []
    assert dash("GET /v1/jobs/overview", "user-b")[1]["data"]["counts"] == {}
