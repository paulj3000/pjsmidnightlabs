"""Budget accounting under the v0.5.1 conditional-write retries (renewal ``RENEW_ATTEMPTS``, cancel
``CANCEL_ATTEMPTS``): a lost status race re-runs the budget code, which must still count spend, record the cancel
and settle/release the reservation exactly once."""

from __future__ import annotations

from backend_helpers import dash
from execution_helpers import claim, complete, get_job, job_call, lease, ready_job, setup_env


def _stale_once(monkeypatch, module, name, snapshot):
    original = getattr(module, name)
    calls = {"n": 0}

    def fake(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return dict(snapshot)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, fake)
    return calls


def _day() -> dict:
    status, data = dash("GET /v1/budgets/status", "user-a")
    assert status == 200, data
    return data["data"]["account"]["day"]


def _event_types() -> list[str]:
    status, data = dash("GET /v1/budgets/events", "user-a")
    assert status == 200, data
    return [e["type"] for e in data["data"]["items"]]


def _notifications(account_id: str, type_: str) -> list[dict]:
    from shared import db

    items = db.platform_table().query(
        KeyConditionExpression="pk = :p AND begins_with(sk, :n)",
        ExpressionAttributeValues={":p": f"ACCT#{account_id}#NTF", ":n": "N#"},
    )["Items"]
    return [n for n in items if n.get("type") == type_]


def test_retried_renewal_counts_overshoot_and_records_the_cancel_once(aws, monkeypatch):
    from execution import claims, jobstore

    env = setup_env(agent={"max_cost_usd": 2.5})
    ready_job(env)
    a = claim(env["credential"])[0]
    snapshot = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)  # claimed
    assert lease(env["credential"], a, status="running")[0] == 200
    calls = _stale_once(monkeypatch, claims, "leased_job", snapshot)
    status, data = lease(env["credential"], a, status="running", usage={"provider_reported": {"cost_usd": 2.6}})
    assert status == 200, data
    assert calls["n"] == 2  # the first (stale) write lost the status race and the renewal retried
    assert data["data"]["cancel"] is True and data["data"]["cancel_reason"] == "budget_exhausted"
    assert get_job(a["job_id"])["status"] == "cancelling"
    assert _day()["committed_usd"] == 2.6  # overshoot above the 2.5 reservation counted once, not twice
    assert _event_types().count("cancel_requested") == 1
    assert len(_notifications(env["account_id"], "budget.exhausted")) == 1
    status, data = complete(
        env["credential"],
        a,
        "cancelled",
        side_effects_possible=True,
        usage={"provider_reported": {"cost_usd": 2.7}, "cost_kind": "provider_reported"},
    )
    assert status == 200, data
    day = _day()
    assert day["committed_usd"] == 2.7 and day["reserved_usd"] == 0 and day["jobs"]["settled"] == 1
    assert _event_types().count("settled") == 1


def test_retried_cancel_releases_the_reservation_once(aws, monkeypatch):
    from execution import budgets, jobs, jobstore

    env = setup_env(agent={"max_cost_usd": 2})
    ready_job(env)
    a = claim(env["credential"])[0]
    snapshot = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)  # claimed
    assert lease(env["credential"], a, status="starting")[0] == 200
    calls = _stale_once(monkeypatch, jobstore, "get_job", snapshot)
    monkeypatch.setattr(jobs.jobstore, "get_job", jobstore.get_job)
    status, data = job_call("POST", "/cancel", a["job_id"], body={})
    assert status == 200, data
    assert calls["n"] >= 2
    assert get_job(a["job_id"])["status"] == "cancelling"
    assert _day()["reserved_usd"] == 2  # still reserved while the host stops the job
    assert complete(env["credential"], a, "cancelled")[0] == 200
    assert complete(env["credential"], a, "cancelled")[1]["data"]["duplicate"] is True
    job = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)
    assert budgets.settle(env["account_id"], job, "cancelled") is None  # already released
    day = _day()
    assert day["reserved_usd"] == 0 and day["committed_usd"] == 0 and day["jobs"]["released"] == 1
    assert _event_types().count("released") == 1
