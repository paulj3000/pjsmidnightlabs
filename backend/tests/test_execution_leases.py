"""Leases and fencing: renewal, expiry (requeue vs recovery_required), stale workers, host restarts,
network interruption, cancellation, safe retries and duplicate/idempotent completion."""

from __future__ import annotations

from execution_helpers import (
    claim,
    clock_fixture,  # noqa: F401 - registers the "clock" fixture
    complete,
    get_job,
    job_call,
    lease,
    ready_job,
    setup_env,
)
from orch_helpers import heartbeat


def _claimed(env):
    job = ready_job(env)
    assignment = claim(env["credential"])[0]
    assert assignment["job_id"] == job["job_id"]
    return assignment


def test_lease_renewal_extends_expiry_and_advances_status(aws, clock):
    env = setup_env()
    a = _claimed(env)
    clock.advance(60)
    status, data = lease(env["credential"], a, status="starting", stage="worktree")
    assert status == 200, data
    assert data["data"]["lease_expires_at"] > a["lease_expires_at"]
    assert data["data"]["cancel_requested"] is False
    assert get_job(a["job_id"])["status"] == "starting"
    status, data = lease(env["credential"], a, status="running", stage="agent")
    assert status == 200 and data["data"]["status"] == "running"
    job = get_job(a["job_id"])
    assert job["status"] == "running" and job["started_at"] and job["stage"] == "agent"
    # Status never goes backwards.
    status, data = lease(env["credential"], a, status="starting")
    assert status == 200 and data["data"]["status"] == "running"


def test_wrong_lease_or_fence_is_rejected(aws):
    env = setup_env()
    a = _claimed(env)
    status, data = lease(env["credential"], {**a, "fence": a["fence"] + 1})
    assert status == 409 and data["error"]["code"] == "stale_lease"
    status, data = lease(env["credential"], {**a, "lease_id": "lse_" + "0" * 32})
    assert status == 409 and data["error"]["code"] == "stale_lease"
    status, data = lease(env["credential"], {**a, "lease_id": "nope"})
    assert status == 422


def test_lease_expiry_before_start_requeues_and_counts_the_attempt(aws, clock):
    from execution import maintenance

    env = setup_env()
    a = _claimed(env)
    clock.advance(301)
    changed = maintenance.evaluate_leases()
    assert changed == {"queued": [a["job_id"]]}
    job = get_job(a["job_id"])
    assert job["status"] == "queued" and job["attempt"] == 1 and job["lease_expires_at"] is None
    second = claim(env["credential"])[0]
    assert second["attempt"] == 2 and second["fence"] == 2


def test_lease_expiry_after_max_attempts_fails_the_job(aws, clock):
    from execution import maintenance

    env = setup_env()
    ready_job(env)
    for _ in range(3):
        claim(env["credential"])
        clock.advance(301)
        maintenance.evaluate_leases()
    from backend_helpers import dash

    _status, data = dash("GET /v1/jobs", "user-a")
    item = data["data"]["items"][0]
    assert item["status"] == "failed" and item["attempt"] == 3
    assert item["error"]["code"] == "max_attempts"
    assert claim(env["credential"]) == []


def test_network_interruption_while_running_requires_recovery(aws, clock):
    """No lease renewals while the agent runs (network down) → recovery_required, never auto-restarted."""
    from execution import maintenance

    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    clock.advance(301)
    assert maintenance.evaluate_leases() == {"recovery_required": [a["job_id"]]}
    job = get_job(a["job_id"])
    assert job["status"] == "recovery_required"
    assert job["error"]["code"] == "lease_expired"
    assert claim(env["credential"]) == []  # never handed out again automatically
    # The old worker comes back: every call is rejected.
    assert lease(env["credential"], a)[1]["error"]["code"] == "stale_lease"
    status, data = complete(env["credential"], a, "completed")
    assert status == 409 and data["error"]["code"] == "stale_lease"


def test_renewed_lease_is_not_expired(aws, clock):
    from execution import maintenance

    env = setup_env()
    a = _claimed(env)
    clock.advance(200)
    assert lease(env["credential"], a, status="running")[0] == 200
    clock.advance(200)
    assert maintenance.evaluate_leases() == {}
    assert get_job(a["job_id"])["status"] == "running"


def test_stale_worker_is_fenced_out_after_reclaim(aws, clock):
    from execution import maintenance

    env = setup_env()
    old = _claimed(env)
    clock.advance(301)
    maintenance.evaluate_leases()
    new = claim(env["credential"])[0]
    assert new["fence"] == old["fence"] + 1 and new["lease_id"] != old["lease_id"]
    for call in (
        lambda: lease(env["credential"], old, status="running"),
        lambda: complete(env["credential"], old, "completed"),
    ):
        status, data = call()
        assert status == 409 and data["error"]["code"] == "stale_lease"
    from execution_helpers import host_call

    status, data = host_call(
        "events",
        env["credential"],
        old["job_id"],
        {
            "lease_id": old["lease_id"],
            "fence": old["fence"],
            "attempt": old["attempt"],
            "events": [{"seq": 1, "at": "2026-12-07T00:00:00Z", "stream": "stdout", "level": "info", "message": "x"}],
        },
    )
    assert status == 409 and data["error"]["code"] == "stale_lease"
    # The current worker is unaffected.
    assert lease(env["credential"], new, status="running")[0] == 200
    assert complete(env["credential"], new, "completed")[1]["data"]["status"] == "completed"


def test_host_restart_interrupts_pre_execution_job(aws, clock):
    env = setup_env()
    a = _claimed(env)
    clock.advance(150)  # past the heartbeat grace period
    status, data = heartbeat(env["credential"], running_jobs=[])
    assert status == 200, data
    job = get_job(a["job_id"])
    assert job["status"] == "interrupted" and job["error"]["code"] == "host_restarted"
    # Interrupted (no side effects possible) is safely retryable.
    status, data = job_call("POST", "/retry", a["job_id"])
    assert status == 200 and data["data"]["status"] == "queued"
    assert claim(env["credential"])[0]["attempt"] == 2


def test_host_restart_with_running_job_requires_recovery(aws, clock):
    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    clock.advance(150)
    heartbeat(env["credential"], running_jobs=[])
    job = get_job(a["job_id"])
    assert job["status"] == "recovery_required"
    status, data = job_call("POST", "/retry", a["job_id"])
    assert status == 409 and data["error"]["code"] == "not_retryable"


def test_heartbeat_listing_the_job_keeps_it(aws, clock):
    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    clock.advance(150)
    running = [{"job_id": a["job_id"], "attempt": 1, "lease_id": a["lease_id"], "fence": a["fence"], "stage": "x"}]
    status, data = heartbeat(env["credential"], running_jobs=running)
    assert status == 200, data
    assert get_job(a["job_id"])["status"] == "running"


def test_heartbeat_grace_period_protects_fresh_claims(aws):
    env = setup_env()
    a = _claimed(env)
    heartbeat(env["credential"], running_jobs=[])
    assert get_job(a["job_id"])["status"] == "claimed"


def test_cancel_running_job_goes_through_cancelling(aws):
    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    status, data = job_call("POST", "/cancel", a["job_id"], body={"reason": "wrong branch"})
    assert status == 200 and data["data"]["status"] == "cancelling"
    assert data["data"]["cancel_requested"] is True
    status, data = lease(env["credential"], a)
    assert status == 200 and data["data"]["cancel_requested"] is True
    running = [{"job_id": a["job_id"], "attempt": 1, "lease_id": a["lease_id"], "fence": a["fence"]}]
    status, data = heartbeat(env["credential"], running_jobs=running)
    assert a["job_id"] in data["data"]["cancel_job_ids"]
    status, data = complete(env["credential"], a, "cancelled")
    assert status == 200 and data["data"]["status"] == "cancelled"
    # Cancelling again is harmless; cancelling a finished job is not allowed.
    status, data = job_call("POST", "/cancel", a["job_id"], body={})
    assert status == 409 and data["error"]["code"] == "invalid_transition"


def test_kill_switch_during_execution_asks_the_host_to_cancel(aws):
    from backend_helpers import dash
    from orch_helpers import CONFIRM

    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    status, _ = dash(
        "PUT /v1/projects/{projectId}/execution-policy",
        "user-a",
        path_params={"projectId": env["project_id"]},
        body={"kill_switch": True, "confirm": CONFIRM},
    )
    assert status == 200
    assert get_job(a["job_id"])["status"] == "cancelling"
    status, data = lease(env["credential"], a)
    assert data["data"]["cancel_requested"] is True


def test_emergency_stop_requests_cancellation_of_leased_jobs(aws):
    from backend_helpers import dash

    env = setup_env()
    a = _claimed(env)
    status, _ = dash("POST /v1/execution/emergency-stop", "user-a", body={"reason": "incident"})
    assert status == 200
    assert get_job(a["job_id"])["cancel_requested"] is True
    assert lease(env["credential"], a)[1]["data"]["cancel_requested"] is True


def test_duplicate_completion_is_idempotent(aws):
    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    first = complete(env["credential"], a, "completed", summary="done", exit_code=0)
    assert first[0] == 200 and first[1]["data"] == {"status": "completed", "duplicate": False}
    again = complete(env["credential"], a, "completed", summary="done", exit_code=0)
    assert again[0] == 200 and again[1]["data"] == {"status": "completed", "duplicate": True}
    # Even a retried request with the same request id is answered (complete is idempotent per attempt).
    from execution_helpers import host_call

    body = {"lease_id": a["lease_id"], "fence": a["fence"], "attempt": a["attempt"], "outcome": "completed"}
    rid = "3f1d2c4b-1111-4222-8333-444455556666"
    assert host_call("complete", env["credential"], a["job_id"], body, request_id=rid)[0] == 200
    assert host_call("complete", env["credential"], a["job_id"], body, request_id=rid)[0] == 200
    history = job_call("GET", "/history", a["job_id"])[1]["data"]
    assert [h["to"] for h in history["history"]].count("completed") == 1


def test_interrupted_with_side_effects_requires_recovery(aws):
    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    status, data = complete(env["credential"], a, "interrupted", side_effects_possible=True)
    assert status == 200 and data["data"]["status"] == "recovery_required"
    status, data = job_call("POST", "/reconcile", a["job_id"], body={"resolution": "retry"})
    assert status == 422  # note is required
    status, data = job_call(
        "POST", "/reconcile", a["job_id"], body={"resolution": "retry", "note": "Checked: no commits pushed."}
    )
    assert status == 200 and data["data"]["status"] == "queued"
    assert claim(env["credential"])[0]["attempt"] == 2


def test_interrupted_without_side_effects_is_retryable(aws):
    env = setup_env()
    a = _claimed(env)
    status, data = complete(env["credential"], a, "interrupted")
    assert status == 200 and data["data"]["status"] == "interrupted"
    assert job_call("POST", "/retry", a["job_id"])[1]["data"]["status"] == "queued"


def test_completion_records_task_effects_but_never_completes_the_task(aws, monkeypatch):
    from execution import bridge

    calls = []
    monkeypatch.setattr(bridge, "record_task_result", lambda *args, **kw: calls.append((args, kw)))
    env = setup_env()
    a = _claimed(env)
    assert lease(env["credential"], a, status="running")[0] == 200
    status, data = complete(
        env["credential"],
        a,
        "completed",
        commits=[{"repository": "acme/app", "sha": "abc1234"}],
        pull_requests=[{"repository": "acme/app", "number": 7}],
        usage={"provider_reported": {"input_tokens": 10}, "estimated": {"cost_usd": 0.12}},
        summary="Implemented. token=abcdef123456",
    )
    assert status == 200, data
    ((args, kw),) = calls
    assert args[:3] == (env["account_id"], env["project_id"], env["task"]["task_id"])
    assert kw["commits"] == [{"repository": "acme/app", "sha": "abc1234"}]
    assert kw["pull_requests"] == [{"repository": "acme/app", "number": 7}]
    assert kw["outcome"] == "completed" and kw["duration_seconds"] is not None
    job = get_job(a["job_id"])
    assert job["result"]["usage"]["provider_reported"] == {"input_tokens": 10}
    assert "abcdef123456" not in job["result"]["summary"]
    from shared import db
    from work.keys import TASK, work_partition

    task = db.platform_table().get_item(
        Key={"pk": work_partition(env["account_id"], env["project_id"]), "sk": f"{TASK}{env['task']['task_id']}"}
    )["Item"]
    assert task["status"] == "ready_for_development"


def test_update_links_called_with_agent_source(aws, monkeypatch):
    """When the Task Manager is present, links are recorded with source="agent"."""
    import work.tasks

    seen = []

    def update_links(account_id, project_id, task_id, actor, *, add, source):
        seen.append({"task_id": task_id, "add": add, "source": source, "actor": actor})
        return {}

    monkeypatch.setattr(work.tasks, "update_links", update_links, raising=False)
    env = setup_env()
    a = _claimed(env)
    complete(env["credential"], a, "failed", commits=[{"repository": "acme/app", "sha": "abc1234"}])
    assert seen and seen[0]["source"] == "agent" and seen[0]["add"]["commits"][0]["sha"] == "abc1234"


def test_complete_payload_is_validated(aws):
    env = setup_env()
    a = _claimed(env)
    for extra in (
        {"outcome": "verified"},
        {"commits": [{"repository": "not a repo", "sha": "zz"}]},
        {"shell": "rm -rf /"},
        {"usage": {"provider_reported": {"tokens": -1}}},
    ):
        status, data = complete(env["credential"], a, **{"outcome": "completed", **extra})
        assert status == 422, (extra, data)
