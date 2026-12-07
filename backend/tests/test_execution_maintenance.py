"""Scheduled maintenance: waiting-job expiry, automatic dispatch (off unless account AND project opt in) and the
handler entry point. Lease expiry itself is covered in test_execution_leases.py."""

from __future__ import annotations

from execution_helpers import (
    approve,
    claim,
    clock_fixture,  # noqa: F401 - registers the "clock" fixture
    create_job,
    get_job,
    job_call,
    make_task,
    ready_job,
    setup_env,
)
from orch_helpers import enable_execution, enable_project


def _approved(env, **payload):
    job = create_job(env, **payload)
    approve(job)
    job = get_job(job["job_id"])
    assert job["status"] == "queued" and not job.get("host_id"), job
    return job


def _enable_auto(env, *, account=True, project=True):
    if account:
        enable_execution(env["sub"], automatic_dispatch_enabled=True)
    if project:
        enable_project(env["project_id"], env["sub"], automatic_dispatch_enabled=True)


def test_auto_dispatch_is_off_by_default(aws):
    from execution import maintenance

    env = setup_env()
    job = _approved(env)
    assert maintenance.auto_dispatch() == {"dispatched": [], "skipped": []}
    assert get_job(job["job_id"])["status"] == "queued" and not get_job(job["job_id"]).get("host_id")


def test_auto_dispatch_requires_both_account_and_project_opt_in(aws):
    from execution import maintenance

    env = setup_env()
    job = _approved(env)
    _enable_auto(env, account=True, project=False)
    assert maintenance.auto_dispatch()["dispatched"] == []
    enable_execution(env["sub"], automatic_dispatch_enabled=False)
    _enable_auto(env, account=False, project=True)
    assert maintenance.auto_dispatch()["dispatched"] == []
    assert not get_job(job["job_id"]).get("host_id")
    _enable_auto(env)
    assert maintenance.auto_dispatch()["dispatched"] == [job["job_id"]]
    dispatched = get_job(job["job_id"])
    assert dispatched["host_id"] == env["host_id"]
    history = maintenance.jobs.history(env["account_id"], job["job_id"])["history"]
    assert any(h["actor"] == maintenance.AUTO_DISPATCH_ACTOR for h in history)
    # The host can now claim it; a second run does nothing more.
    assert maintenance.auto_dispatch() == {"dispatched": [], "skipped": []}
    assert claim(env["credential"])[0]["job_id"] == job["job_id"]


def test_auto_dispatch_order_is_deterministic_by_priority(aws):
    from execution import maintenance

    env = setup_env(agent={"max_concurrent": 3})
    low = _approved(env, task=make_task(env["account_id"], env["project_id"]), priority="low")
    critical = _approved(env, task=make_task(env["account_id"], env["project_id"]), priority="critical")
    medium = _approved(env, task=make_task(env["account_id"], env["project_id"]), priority="medium")
    _enable_auto(env)
    out = maintenance.auto_dispatch()
    assert out["dispatched"] == [critical["job_id"], medium["job_id"], low["job_id"]]
    assert [a["job_id"] for a in claim(env["credential"], max_jobs=2)] == [critical["job_id"], medium["job_id"]]


def test_auto_dispatch_skips_unapproved_and_future_scheduled_jobs(aws, clock):
    from datetime import timedelta

    from execution import maintenance

    env = setup_env()
    draft = create_job(env)
    when = (clock.now() + timedelta(hours=1)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    scheduled = create_job(env, task=make_task(env["account_id"], env["project_id"]), scheduled_at=when)
    approve(scheduled)
    assert get_job(scheduled["job_id"])["status"] == "scheduled"
    _enable_auto(env)
    assert maintenance.auto_dispatch()["dispatched"] == []
    clock.advance(2 * 3600)
    assert maintenance.auto_dispatch()["dispatched"] == [scheduled["job_id"]]
    assert get_job(scheduled["job_id"])["host_id"] == env["host_id"]
    assert get_job(draft["job_id"])["status"] == "draft" and not get_job(draft["job_id"]).get("host_id")


def test_auto_dispatch_reports_skips_when_no_host_is_eligible(aws):
    from execution import maintenance
    from orch_helpers import CONFIRM, dash

    env = setup_env()
    job = _approved(env)
    _enable_auto(env)
    status, data = dash(
        "PATCH /v1/hosts/{hostId}",
        "user-a",
        path_params={"hostId": env["host_id"]},
        body={"maintenance": True, "confirm": CONFIRM},
    )
    assert status == 200, data
    out = maintenance.auto_dispatch()
    assert out["dispatched"] == [] and out["skipped"] == [{"job_id": job["job_id"], "code": "no_eligible_host"}]
    assert get_job(job["job_id"])["status"] == "queued"


def test_waiting_jobs_expire_after_the_deadline(aws, clock):
    from execution import maintenance

    env = setup_env()
    waiting = create_job(env)
    status, data = job_call("POST", "/submit", waiting["job_id"])
    assert status == 200 and data["data"]["status"] == "awaiting_approval", data
    queued = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    clock.advance(6 * 86400)
    assert maintenance.expire_waiting() == []
    clock.advance(1 * 86400 + 60)
    assert sorted(maintenance.expire_waiting()) == sorted([waiting["job_id"], queued["job_id"]])
    for job_id in (waiting["job_id"], queued["job_id"]):
        job = get_job(job_id)
        assert job["status"] == "expired" and job["finished_at"]
    assert maintenance.expire_waiting() == []  # markers consumed


def test_claimed_jobs_do_not_expire_as_waiting(aws, clock):
    from execution import maintenance

    env = setup_env()
    job = ready_job(env)
    claim(env["credential"])
    clock.advance(8 * 86400)
    assert maintenance.expire_waiting() == []
    assert get_job(job["job_id"])["status"] != "expired"


def test_handler_runs_every_step_independently(aws, monkeypatch):
    from execution import maintenance

    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(maintenance, "evaluate_leases", boom)
    out = maintenance.handler({}, None)
    assert out["leases"] == {"error": "RuntimeError"}
    assert out["expired"] == [] and out["auto_dispatch"] == {"dispatched": [], "skipped": []}
