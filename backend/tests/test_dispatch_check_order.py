"""Order of the dispatch checks (v0.5.1 integration of WIP limits, budgets and the execution gates):
account gates (emergency stop / remote execution disabled) first, then WIP limits, then budgets. Dispatch
itself reserves no budget (the reservation is part of the claim transaction), so a WIP rejection never leaves a
reservation behind."""

from __future__ import annotations

from backend_helpers import dash
from execution_helpers import approve, create_job, job_call, make_task, setup_env
from shared import db


def _approved(env, **kw):
    job = create_job(env, **kw)
    approve(job)
    return job


def _host_limit(env, limit=1):
    status, body = dash("GET /v1/wip/settings", "user-a")
    assert status == 200, body
    payload = {"hosts": {env["host_id"]: limit}, "expected_version": body["data"]["version"]}
    status, body = dash("PUT /v1/wip/settings", "user-a", body=payload)
    assert status == 200, body


def _budget_items(account_id: str) -> list[dict]:
    from execution.budgets import budget_pk

    return db.platform_table().query(
        KeyConditionExpression="pk = :p", ExpressionAttributeValues={":p": budget_pk(account_id)}
    )["Items"]


def _reservations(account_id: str) -> list[dict]:
    return [i for i in _budget_items(account_id) if "reservation_id" in i or str(i.get("sk", "")).startswith("RES")]


def test_emergency_stop_is_checked_before_wip_limits(aws):
    env = setup_env()
    _host_limit(env)
    first = _approved(env)
    assert job_call("POST", "/dispatch", first["job_id"], body={})[0] == 200
    second = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    status, _ = dash("POST /v1/execution/emergency-stop", "user-a", body={"reason": "incident"})
    assert status == 200
    status, body = job_call("POST", "/dispatch", second["job_id"], body={})
    assert status == 409 and body["error"]["code"] == "not_dispatchable", body
    assert any("emergency stop" in d["reason"] for d in body["error"]["details"])


def test_remote_execution_disabled_is_checked_before_wip_limits(aws):
    from orch_helpers import CONFIRM

    env = setup_env()
    _host_limit(env)
    first = _approved(env)
    assert job_call("POST", "/dispatch", first["job_id"], body={})[0] == 200
    second = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    status, data = dash(
        "PUT /v1/execution/settings", "user-a", body={"remote_execution_enabled": False, "confirm": CONFIRM}
    )
    assert status == 200, data
    status, body = job_call("POST", "/dispatch", second["job_id"], body={})
    assert status == 409 and body["error"]["code"] == "not_dispatchable", body
    assert any("Remote execution is disabled" in d["reason"] for d in body["error"]["details"])


def test_wip_limit_is_checked_before_budgets_and_reserves_nothing(aws):
    env = setup_env()
    _host_limit(env)
    first = _approved(env)
    assert job_call("POST", "/dispatch", first["job_id"], body={})[0] == 200
    status, data = dash("PUT /v1/budgets/settings", "user-a", body={"daily_limit_usd": 0})
    assert status == 200, data
    before = _budget_items(env["account_id"])
    second = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    status, body = job_call("POST", "/dispatch", second["job_id"], body={})
    assert status == 409 and body["error"]["code"] == "wip_limit_reached", body
    assert not _reservations(env["account_id"])
    assert len(_budget_items(env["account_id"])) == len(before)  # no reservation or budget event left behind
    status, data = dash("GET /v1/budgets/status", "user-a")
    assert status == 200 and data["data"]["account"]["day"]["reserved_usd"] == 0


def test_budget_is_checked_once_wip_allows_the_dispatch_and_takes_no_wip_slot(aws):
    env = setup_env()
    _host_limit(env, limit=1)
    status, data = dash("PUT /v1/budgets/settings", "user-a", body={"daily_limit_usd": 0})
    assert status == 200, data
    job = _approved(env)
    status, body = job_call("POST", "/dispatch", job["job_id"], body={})
    assert status == 409 and body["error"]["code"] == "not_dispatchable", body
    assert any("budget" in d["reason"] for d in body["error"]["details"])
    status, data = dash("PUT /v1/budgets/settings", "user-a", body={"daily_limit_usd": None})
    assert status == 200, data
    status, body = job_call("POST", "/dispatch", job["job_id"], body={})
    assert status == 200, body  # the budget rejection did not keep the host's only WIP slot
    other = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    status, body = job_call("POST", "/dispatch", other["job_id"], body={})
    assert status == 409 and body["error"]["code"] == "wip_limit_reached", body
    assert "(1 now)" in body["error"]["message"]
