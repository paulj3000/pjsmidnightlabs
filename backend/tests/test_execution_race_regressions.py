"""Deterministic (moto) regressions for the race bugs found by the DynamoDB Local suite
(``test_concurrency_ddb_local.py``). Each test replays the losing interleaving with a stale snapshot, so it runs in
the default ``pytest`` run without DynamoDB Local."""

from __future__ import annotations

from execution_helpers import (
    approve,
    claim,
    create_job,
    get_job,
    job_call,
    lease,
    ready_job,
    second_host,
    setup_env,
)
from orch_helpers import enable_execution


def _claimed(env):
    job = ready_job(env)
    assignment = claim(env["credential"])[0]
    assert assignment["job_id"] == job["job_id"]
    return assignment


def _stale_once(monkeypatch, module, name, snapshot):
    """The next call of ``module.name`` returns ``snapshot`` (as if read just before a concurrent write)."""
    original = getattr(module, name)
    calls = {"n": 0}

    def fake(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return dict(snapshot)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, fake)
    return calls


def test_renewal_read_before_a_cancel_does_not_overwrite_cancelling(aws, monkeypatch):
    """Renewal read ``claimed``, user cancel landed, renewal wrote ``running``: the cancel used to be lost."""
    from execution import claims, jobstore

    env = setup_env()
    a = _claimed(env)
    snapshot = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)
    assert job_call("POST", "/cancel", a["job_id"], body={})[0] == 200
    calls = _stale_once(monkeypatch, claims, "leased_job", snapshot)
    status, data = lease(env["credential"], a, status="running")
    assert status == 200, data
    assert calls["n"] == 2  # the stale write lost, the renewal re-read and retried
    assert data["data"]["status"] == "cancelling" and data["data"]["cancel_requested"] is True
    assert get_job(a["job_id"])["status"] == "cancelling"


def test_out_of_order_renewal_never_moves_status_backwards(aws, monkeypatch):
    from execution import claims, jobstore

    env = setup_env()
    a = _claimed(env)
    snapshot = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)  # claimed
    assert lease(env["credential"], a, status="running")[0] == 200
    _stale_once(monkeypatch, claims, "leased_job", snapshot)
    status, data = lease(env["credential"], a, status="starting")
    assert status == 200 and data["data"]["status"] == "running"
    assert get_job(a["job_id"])["status"] == "running"


def test_stale_lease_is_still_refused_after_a_retry(aws, monkeypatch):
    """The renewal retry re-validates the lease: a lease that was replaced meanwhile is stale, not renewed."""
    from execution import claims, jobstore

    env = setup_env()
    a = _claimed(env)
    snapshot = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)
    status, _ = job_call("POST", "/cancel", a["job_id"], body={})
    assert status == 200
    from execution_helpers import complete

    assert complete(env["credential"], a, "cancelled")[0] == 200
    _stale_once(monkeypatch, claims, "leased_job", snapshot)
    status, data = lease(env["credential"], a, status="running")
    assert status == 409 and data["error"]["code"] == "stale_lease"
    assert get_job(a["job_id"])["status"] == "cancelled"


def test_cancel_retries_when_a_renewal_changed_the_status(aws, monkeypatch):
    from execution import jobs, jobstore

    env = setup_env()
    a = _claimed(env)
    snapshot = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)  # claimed
    assert lease(env["credential"], a, status="running")[0] == 200
    calls = _stale_once(monkeypatch, jobstore, "get_job", snapshot)
    monkeypatch.setattr(jobs.jobstore, "get_job", jobstore.get_job)
    status, data = job_call("POST", "/cancel", a["job_id"], body={})
    assert status == 200, data
    assert calls["n"] >= 2
    assert get_job(a["job_id"])["status"] == "cancelling"


def test_edit_from_a_stale_snapshot_loses_instead_of_storing_stale_hashes(aws, monkeypatch):
    from execution import jobs, jobstore

    env = setup_env()
    job = create_job(env)
    assert job_call("PATCH", "", job["job_id"], body={"prompt": "First edit"})[0] == 200
    stale = {**jobstore.get_job(env["account_id"], job["job_id"], consistent=True), "prompt": job["prompt"]}
    stale["version"] = int(stale["version"]) - 1
    _stale_once(monkeypatch, jobs.jobstore, "get_job", stale)
    status, data = job_call("PATCH", "", job["job_id"], body={"priority": "low"})
    assert status == 409 and data["error"]["code"] == "job_changed", data
    current = jobstore.get_job(env["account_id"], job["job_id"], consistent=True)
    assert current["prompt"] == "First edit"
    assert current["prompt_hash"] == jobstore.prompt_hash(current)
    assert current["execution_hash"] == jobstore.execution_hash(current)


def test_second_dispatch_from_a_stale_snapshot_is_refused(aws):
    from execution import dispatch, jobstore
    from shared.errors import ApiError

    env = setup_env()
    other = second_host(env)
    job = create_job(env)
    approve(job)
    snapshot = jobstore.get_job(env["account_id"], job["job_id"], consistent=True)
    dispatch.dispatch_item(env["account_id"], dict(snapshot), "user:a", host_id=env["host_id"])
    try:
        dispatch.dispatch_item(env["account_id"], dict(snapshot), "user:b", host_id=other["host_id"])
    except ApiError as err:
        assert err.status == 409 and err.code == "job_changed"
    else:
        raise AssertionError("a dispatch from a stale snapshot overwrote the first one")
    assert get_job(job["job_id"])["host_id"] == env["host_id"]


def test_claim_from_a_snapshot_taken_before_an_edit_loses(aws):
    """Eligibility is checked on the snapshot; an edit in between (approval carried over) must make the claim lose."""
    from execution import bridge, claims, jobstore

    env = setup_env(agent={"repositories": ["acme/app", "evil/repo"]})
    enable_execution(reapprove_on_prompt_change=False)
    job = ready_job(env)
    snapshot = jobstore.get_job(env["account_id"], job["job_id"], consistent=True)
    status, data = job_call("PATCH", "", job["job_id"], body={"repository": "evil/repo"})
    assert status == 200 and data["data"]["status"] == "queued", data
    host = bridge.get_host(env["account_id"], env["host_id"])
    outcome, _ = claims.try_claim(env["account_id"], host, snapshot, lease_seconds=300, agent_max=5)
    assert outcome == "lost"
    assert claim(env["credential"]) == []  # re-checked on the fresh read: repository not allowed by the project
