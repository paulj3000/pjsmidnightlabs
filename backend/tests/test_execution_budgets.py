"""v0.5.1 cost enforcement: budget settings and policies, atomic reservations at claim, settlement (idempotent),
usage on lease renewal (cancel on budget/time limit), hard-cost-limit policy with audited exceptions, warning
notifications, cost-kind labelling and tenant isolation."""

from __future__ import annotations

from decimal import Decimal

from backend_helpers import dash
from execution_helpers import (
    approve,
    claim,
    clock_fixture,  # noqa: F401 - registers the "clock" fixture
    complete,
    create_agent_profile,
    create_execution_profile,
    create_job,
    dispatch,
    get_job,
    job_call,
    lease,
    ready_job,
    setup_env,
)
from orch_helpers import create_project
from shared import db

# ---------------------------------------------------------------- helpers


def put_settings(sub: str = "user-a", **body):
    return dash("PUT /v1/budgets/settings", sub, body=body)


def put_project(project_id: str, sub: str = "user-a", **body):
    return dash("PUT /v1/projects/{projectId}/budget-policy", sub, path_params={"projectId": project_id}, body=body)


def put_agent(agent_profile_id: str, sub: str = "user-a", **body):
    return dash(
        "PUT /v1/agent-profiles/{agentProfileId}/budget",
        sub,
        path_params={"agentProfileId": agent_profile_id},
        body=body,
    )


def budget_status(sub: str = "user-a", **params) -> dict:
    status, data = dash("GET /v1/budgets/status", sub, query=params or None)
    assert status == 200, data
    return data["data"]


def job_budget(job_id: str, sub: str = "user-a") -> dict:
    status, data = job_call("GET", "/budget", job_id, sub)
    assert status == 200, data
    return data["data"]


def events(sub: str = "user-a", **params) -> list[dict]:
    status, data = dash("GET /v1/budgets/events", sub, query=params or None)
    assert status == 200, data
    return data["data"]["items"]


def audit_actions(account_id: str) -> list[dict]:
    from shared.platform_keys import audit_partition

    items = db.platform_table().query(
        KeyConditionExpression="pk = :p", ExpressionAttributeValues={":p": audit_partition(account_id)}
    )["Items"]
    return items


def stored_notifications(account_id: str) -> list[dict]:
    items = db.platform_table().query(
        KeyConditionExpression="pk = :p AND begins_with(sk, :n)",
        ExpressionAttributeValues={":p": f"ACCT#{account_id}#NTF", ":n": "N#"},
    )["Items"]
    return items


def running(env, **job_payload):
    ready_job(env, **job_payload)
    a = claim(env["credential"])[0]
    status, data = lease(env["credential"], a, status="running")
    assert status == 200, data
    return a


# ---------------------------------------------------------------- settings / policies


def test_account_settings_defaults_validation_versioning_and_audit(aws):
    status, data = dash("GET /v1/budgets/settings", "user-a")
    assert status == 200, data
    s = data["data"]
    assert s["daily_limit_usd"] is None and s["monthly_limit_usd"] is None
    assert s["warning_thresholds"] == [50, 80, 100]
    assert s["require_hard_cost_limit"] is False and s["max_offline_seconds"] == 300
    assert s["default_job_estimate_usd"] == 1.0 and s["version"] == 1

    for bad in (
        {"daily_limit_usd": -1},
        {"daily_limit_usd": "10"},
        {"warning_thresholds": [0, 50]},
        {"warning_thresholds": []},
        {"max_offline_seconds": 5},
        {"max_offline_seconds": None},
        {"require_hard_cost_limit": "yes"},
        {"default_job_estimate_usd": None},
        {"surprise": 1},
    ):
        status, data = put_settings(**bad)
        assert status == 422, (bad, data)
    status, data = put_settings(daily_limit_usd=50, monthly_limit_usd=10)
    assert status == 422 and data["error"]["details"][0]["field"] == "daily_limit_usd"

    status, data = put_settings(
        daily_limit_usd=10, monthly_limit_usd=100, warning_thresholds=[90, 50], expected_version=1
    )
    assert status == 200, data
    assert data["data"]["daily_limit_usd"] == 10.0 and data["data"]["warning_thresholds"] == [50, 90]
    assert data["data"]["version"] == 2
    status, data = put_settings(daily_limit_usd=20, expected_version=1)
    assert status == 409 and data["error"]["code"] == "version_conflict"
    status, data = put_settings(daily_limit_usd=None, expected_version=2)
    assert status == 200 and data["data"]["daily_limit_usd"] is None
    from orch_helpers import account_id_for

    actions = [a["action"] for a in audit_actions(account_id_for("user-a"))]
    assert actions.count("budget.settings_updated") == 2


def test_tenant_isolation_for_budget_routes(aws):
    env = setup_env("user-a")
    job = create_job(env)
    # user-b exists with its own account
    other_project = create_project("user-b")
    assert put_project(other_project, "user-b", daily_limit_usd=5)[0] == 200
    status, _ = dash(
        "GET /v1/projects/{projectId}/budget-policy", "user-b", path_params={"projectId": env["project_id"]}
    )
    assert status == 404
    assert put_project(env["project_id"], "user-b", daily_limit_usd=1)[0] == 404
    assert put_agent(env["agent"]["agent_profile_id"], "user-b", daily_limit_usd=1)[0] == 404
    status, _ = dash(
        "GET /v1/agent-profiles/{agentProfileId}/budget",
        "user-b",
        path_params={"agentProfileId": env["agent"]["agent_profile_id"]},
    )
    assert status == 404
    assert job_call("GET", "/budget", job["job_id"], "user-b")[0] == 404
    status, _ = dash("GET /v1/budgets/status", "user-b", query={"project_id": env["project_id"]})
    assert status == 404
    # user-a's settings are untouched by user-b
    assert budget_status("user-b")["projects"][0]["project_id"] == other_project
    assert all(p["project_id"] != other_project for p in budget_status("user-a")["projects"])


def test_project_policy_exception_requires_reason_and_is_audited(aws):
    env = setup_env()
    pid = env["project_id"]
    status, data = put_project(pid, cost_limit_exception=True)
    assert status == 422 and data["error"]["details"][0]["field"] == "cost_limit_exception_reason"
    status, data = put_project(
        pid, require_hard_cost_limit=True, cost_limit_exception=True, cost_limit_exception_reason="Codex pilot"
    )
    assert status == 200, data
    assert data["data"]["cost_limit_exception"] is True and data["data"]["cost_limit_exception_reason"] == "Codex pilot"
    actions = audit_actions(env["account_id"])
    granted = [a for a in actions if a["action"] == "budget.policy_exception_granted"]
    assert granted and "Codex pilot" in granted[0]["details_json"]
    status, data = put_project(pid, cost_limit_exception=False)
    assert status == 200 and data["data"]["cost_limit_exception_reason"] is None
    assert any(a["action"] == "budget.policy_exception_revoked" for a in audit_actions(env["account_id"]))
    types = [e["type"] for e in events()]
    assert "policy_exception_granted" in types and "policy_exception_revoked" in types


# ---------------------------------------------------------------- cost kinds


def test_cost_kind_per_provider_and_custom_configuration(aws):
    from execution import budgets

    assert budgets.cost_kind("claude_code") == "provider_reported"
    assert budgets.cost_kind("codex") == "estimated"
    assert budgets.cost_kind("copilot_cli") == "subscription"
    assert budgets.cost_kind("custom") == "unknown"
    assert budgets.cost_kind("custom", {"cost_kind": "estimated"}) == "estimated"
    assert budgets.cost_kind("codex", {"cost_kind": "provider_reported"}) == "estimated"  # only custom is configurable
    assert budgets.cost_kind("simulated") == "provider_reported"
    caps = {c["provider"]: c for c in budgets.capabilities()}
    assert caps["simulated"]["simulated"] is True and caps["copilot_cli"]["hard_cost_limit"] is False
    assert [k["cost_kind"] for k in budget_status()["cost_kinds"]] == list(budgets.COST_KINDS)

    status, data = dash(
        "POST /v1/execution-profiles",
        "user-a",
        body={"name": "x", "provider": "simulated", "command_template": "simulated_success", "cost_kind": "estimated"},
    )
    assert status == 422 and data["error"]["details"][0]["field"] == "cost_kind"
    profile = create_execution_profile(
        name="local", provider="custom", command_template="custom_local", cost_kind="estimated", max_tokens=5000
    )
    assert profile["cost_kind"] == "estimated" and profile["max_tokens"] == 5000
    status, data = dash(
        "POST /v1/execution-profiles",
        "user-a",
        body={"name": "y", "provider": "simulated", "command_template": "simulated_success", "max_cost_usd": -1},
    )
    assert status == 422


# ---------------------------------------------------------------- reservations


def test_claim_reserves_budget_and_assignment_carries_limits(aws):
    env = setup_env(agent={"max_cost_usd": 2.5}, max_tokens=8000)
    assert put_project(env["project_id"], max_job_duration_seconds=600)[0] == 200
    job = ready_job(env)
    assert job["limits"]["max_cost_usd"] == 2.5 and job["limits"]["max_tokens"] == 8000
    a = claim(env["credential"])[0]
    limits = a["limits"]
    assert limits["max_cost_usd"] == 2.5 and limits["max_tokens"] == 8000
    assert limits["cost_enforcement"] == "provider_reported"
    assert limits["max_duration_seconds"] == 600  # bounded by the project budget policy
    assert limits["max_offline_seconds"] == 300 and limits["max_output_bytes"] > 0
    assert limits["budget_reservation_id"].startswith("bres_")
    st = budget_status()
    day = st["account"]["day"]
    assert st["timezone"] == "UTC" and day["period"] == st["day"]
    assert day["reserved_usd"] == 2.5 and day["committed_usd"] == 2.5
    assert day["provider_reported_usd"] == 0 and day["includes_estimates"] is True
    assert day["jobs"]["reserved"] == 1
    jb = job_budget(a["job_id"])
    assert jb["cost_kind"] == "provider_reported" and jb["simulated"] is True
    (res,) = jb["reservations"]
    assert res["status"] == "active" and res["reserved_estimate_usd"] == 2.5
    assert res["reservation_id"] == limits["budget_reservation_id"]
    assert any(e["type"] == "reserved" for e in events())


def test_completion_settles_reported_cost_once(aws):
    from execution import budgets, jobstore

    env = setup_env(agent={"max_cost_usd": 2})
    a = running(env)
    usage = {
        "provider_reported": {"cost_usd": 0.4, "input_tokens": 100, "output_tokens": 50},
        "cost_kind": "provider_reported",
    }
    status, data = complete(env["credential"], a, "completed", usage=usage)
    assert status == 200, data
    status, data = complete(env["credential"], a, "completed", usage=usage)
    assert status == 200 and data["data"]["duplicate"] is True
    job = jobstore.get_job(env["account_id"], a["job_id"], consistent=True)
    assert budgets.settle(env["account_id"], job, "completed") is None  # already settled: no double count
    day = budget_status()["account"]["day"]
    assert day["committed_usd"] == 0.4 and day["provider_reported_usd"] == 0.4
    assert day["estimated_usd"] == 0 and day["reserved_usd"] == 0
    assert day["jobs"]["settled"] == 1 and day["tokens_reported"] == 150
    (res,) = job_budget(a["job_id"])["reservations"]
    assert res["status"] == "settled" and res["provider_reported_usd"] == 0.4 and res["estimated_usd"] is None
    assert [e["type"] for e in events()].count("settled") == 1


def test_unreported_cost_keeps_the_reservation_as_estimated_spend(aws):
    env = setup_env(agent={"max_cost_usd": 1.5})
    a = running(env)
    assert complete(env["credential"], a, "completed")[0] == 200
    day = budget_status()["account"]["day"]
    assert day["provider_reported_usd"] == 0
    assert day["estimated_usd"] == 1.5 and day["committed_usd"] == 1.5 and day["reserved_usd"] == 0
    (res,) = job_budget(a["job_id"])["reservations"]
    assert res["settled_kind"] == "estimated" and res["provider_reported_usd"] is None


def test_estimated_cost_from_a_non_reporting_provider_is_never_shown_as_reported(aws):
    """A host claiming provider_reported cost for a provider that cannot report it is treated as an estimate."""
    from execution import budgets

    res = {"cost_kind": "estimated"}
    assert budgets._reported(res, {"provider_reported": {"cost_usd": 3}}) == {}
    env = setup_env(agent={"max_cost_usd": 1})
    a = running(env)
    complete(env["credential"], a, "completed", usage={"estimated": {"cost_usd": 0.3}})
    day = budget_status()["account"]["day"]
    assert day["estimated_usd"] == 0.3 and day["provider_reported_usd"] == 0


def test_release_when_cancelled_before_the_agent_started(aws):
    env = setup_env(agent={"max_cost_usd": 2})
    ready_job(env)
    a = claim(env["credential"])[0]
    assert job_call("POST", "/cancel", a["job_id"], body={})[0] == 200
    status, data = lease(env["credential"], a)
    assert status == 200 and data["data"]["cancel"] is True and data["data"]["cancel_reason"] == "cancel_requested"
    assert complete(env["credential"], a, "cancelled")[0] == 200
    day = budget_status()["account"]["day"]
    assert day["committed_usd"] == 0 and day["reserved_usd"] == 0 and day["jobs"]["released"] == 1
    assert job_budget(a["job_id"])["reservations"][0]["status"] == "released"


def test_release_on_lease_expiry_before_start_and_new_reservation_per_attempt(aws, clock):
    from execution import maintenance

    env = setup_env(agent={"max_cost_usd": 2})
    ready_job(env)
    first = claim(env["credential"])[0]
    clock.advance(301)
    maintenance.evaluate_leases()
    assert get_job(first["job_id"])["status"] == "queued"
    assert budget_status()["account"]["day"]["committed_usd"] == 0
    second = claim(env["credential"])[0]
    assert second["limits"]["budget_reservation_id"] != first["limits"]["budget_reservation_id"]
    reservations = job_budget(first["job_id"])["reservations"]
    assert [r["status"] for r in reservations] == ["released", "active"]
    assert budget_status()["account"]["day"]["committed_usd"] == 2


# ---------------------------------------------------------------- exhaustion / atomicity


def test_exhausted_budget_blocks_dispatch_preview_and_claim(aws):
    env = setup_env()  # no job max cost: the account default estimate (1.00) is reserved
    assert put_settings(daily_limit_usd=1.5)[0] == 200
    first = ready_job(env)
    second = create_job(env)
    approve(second)
    dispatch(second["job_id"], host_id=env["host_id"])
    claimed = claim(env["credential"], max_jobs=2)
    assert [c["job_id"] for c in claimed] == [first["job_id"]]
    assert get_job(second["job_id"])["status"] == "queued"
    status, data = job_call("GET", "/dispatch-preview", second["job_id"])
    assert status == 200
    reasons = data["data"]["job_reasons"]
    assert any("account daily budget (UTC" in r and "exhausted" in r and "estimated" in r for r in reasons)
    third = create_job(env)
    approve(third)
    status, data = job_call("POST", "/dispatch", third["job_id"], body={})
    assert status == 409 and data["error"]["code"] == "not_dispatchable"
    assert any("budget" in d["reason"] for d in data["error"]["details"])
    assert job_budget(third["job_id"])["status_reasons"]


def test_concurrent_claims_cannot_exceed_a_shared_budget(aws):
    """Both claimers pass the eligibility check on a stale snapshot; the conditional counter update in the claim
    transaction lets only one reservation through."""
    from execution import bridge, claims, jobstore

    env = setup_env(agent={"max_cost_usd": 2, "max_concurrent": 4}, max_concurrent=4)
    assert put_project(env["project_id"], daily_limit_usd=3)[0] == 200
    one = ready_job(env)
    two = ready_job(env)
    host = bridge.get_host(env["account_id"], env["host_id"])
    snap_one = jobstore.get_job(env["account_id"], one["job_id"], consistent=True)
    snap_two = jobstore.get_job(env["account_id"], two["job_id"], consistent=True)
    assert not claims.job_reasons(env["account_id"], snap_two, host, settings=bridge.get_settings(env["account_id"]))
    outcome_one, _ = claims.try_claim(env["account_id"], host, snap_one, lease_seconds=300, agent_max=4)
    outcome_two, claimed_two = claims.try_claim(env["account_id"], host, snap_two, lease_seconds=300, agent_max=4)
    assert outcome_one == "claimed"
    assert outcome_two == "budget_exhausted" and claimed_two is None
    job_two = get_job(two["job_id"])
    assert job_two["status"] == "queued" and job_two["attempt"] == 0  # the whole claim was rolled back
    project = budget_status(project_id=env["project_id"])["projects"][0]
    assert project["day"]["committed_usd"] == 2 and project["day"]["jobs"]["reserved"] == 1
    assert any(e["type"] == "claim_refused" for e in events())


def test_agent_profile_daily_limit_blocks_claim(aws):
    env = setup_env(agent={"max_cost_usd": 1})
    assert put_agent(env["agent"]["agent_profile_id"], daily_limit_usd=0.5)[0] == 200
    job = create_job(env)
    approve(job)
    status, data = job_call("POST", "/dispatch", job["job_id"], body={"host_id": env["host_id"]})
    assert status == 409
    assert any("agent profile daily budget" in d["reason"] for d in data["error"]["details"])
    st = budget_status(agent_profile_id=env["agent"]["agent_profile_id"])
    assert st["agent_profiles"][0]["day"]["limit_usd"] == 0.5


# ---------------------------------------------------------------- lease renewal


def test_renewal_reported_cost_over_job_limit_cancels(aws):
    env = setup_env(agent={"max_cost_usd": 2.5})
    a = running(env)
    status, data = lease(env["credential"], a, usage={"provider_reported": {"cost_usd": 1.0}, "elapsed_seconds": 30})
    assert status == 200 and data["data"]["cancel"] is False and data["data"]["cancel_reason"] is None
    status, data = lease(env["credential"], a, usage={"provider_reported": {"cost_usd": 2.6}})
    assert status == 200, data
    assert data["data"]["cancel"] is True and data["data"]["cancel_reason"] == "budget_exhausted"
    assert data["data"]["status"] == "cancelling"
    job = get_job(a["job_id"])
    assert job["status"] == "cancelling" and job["cancel_requested"] is True
    # the reported overshoot above the reservation is already counted while running
    assert budget_status()["account"]["day"]["committed_usd"] == 2.6
    status, data = complete(
        env["credential"],
        a,
        "cancelled",
        side_effects_possible=True,
        usage={"provider_reported": {"cost_usd": 2.7}, "cost_kind": "provider_reported"},
    )
    assert status == 200, data
    day = budget_status()["account"]["day"]
    assert day["committed_usd"] == 2.7 and day["provider_reported_usd"] == 2.7 and day["reserved_usd"] == 0
    types = [e["type"] for e in events()]
    assert "cancel_requested" in types and "overshoot" in types
    assert job_budget(a["job_id"])["reservations"][0]["overshoot"] is True
    assert any(n["type"] == "budget.exhausted" for n in stored_notifications(env["account_id"]))


def test_renewal_reported_tokens_over_limit_cancels(aws):
    env = setup_env(max_tokens=1000)
    a = running(env)
    status, data = lease(env["credential"], a, usage={"provider_reported": {"input_tokens": 700, "output_tokens": 400}})
    assert status == 200 and data["data"]["cancel_reason"] == "budget_exhausted"


def test_estimated_usage_never_triggers_a_hard_cancel(aws):
    env = setup_env(agent={"max_cost_usd": 1}, max_tokens=10)
    a = running(env)
    status, data = lease(env["credential"], a, usage={"estimated": {"cost_usd": 50, "total_tokens": 999}})
    assert status == 200 and data["data"]["cancel"] is False
    assert get_job(a["job_id"])["status"] == "running"


def test_shared_budget_exceeded_by_reported_cost_cancels(aws):
    env = setup_env()  # reserves the 1.00 default estimate
    assert put_settings(daily_limit_usd=3)[0] == 200
    a = running(env)
    status, data = lease(env["credential"], a, usage={"provider_reported": {"cost_usd": 3.5}})
    assert status == 200 and data["data"]["cancel_reason"] == "budget_exhausted"
    assert budget_status()["account"]["day"]["committed_usd"] == 3.5


def test_server_side_time_limit_on_renewal(aws, clock):
    env = setup_env()
    assert put_settings(max_job_duration_seconds=60)[0] == 200
    a = running(env)
    assert a["limits"]["max_duration_seconds"] == 60
    clock.advance(30)
    status, data = lease(env["credential"], a)
    assert status == 200 and data["data"]["cancel"] is False
    clock.advance(45)
    status, data = lease(env["credential"], a)
    assert status == 200 and data["data"]["cancel_reason"] == "time_limit"
    assert get_job(a["job_id"])["status"] == "cancelling"


def test_renewal_usage_is_validated_and_emergency_stop_reason(aws):
    env = setup_env()
    a = running(env)
    for bad in ({"provider_reported": {"cost_usd": -1}}, {"other": {}}, {"cost_kind": "free"}, "x"):
        status, data = lease(env["credential"], a, usage=bad)
        assert status == 422, (bad, data)
    status, _ = dash("POST /v1/execution/emergency-stop", "user-a", body={"reason": "Runaway"})
    assert status == 200
    status, data = lease(env["credential"], a)
    assert status == 200 and data["data"]["cancel"] is True and data["data"]["cancel_reason"] == "emergency_stop"


# ---------------------------------------------------------------- hard cost limit policy


def _codex_job(env):
    execution = create_execution_profile(name="Codex", provider="codex", command_template="codex_exec")
    agent = create_agent_profile(
        "user-a", env["project_id"], execution["execution_profile_id"], provider="codex", name="Codex agent"
    )
    return create_job({**env, "agent": agent})


def test_hard_cost_limit_policy_rejects_unenforceable_jobs_with_409(aws):
    env = setup_env()
    assert put_project(env["project_id"], require_hard_cost_limit=True)[0] == 200
    codex = _codex_job(env)
    status, data = job_call("POST", "/submit", codex["job_id"])
    assert status == 409 and data["error"]["code"] == "hard_cost_limit_unsupported"
    assert any("cannot report cost" in d["reason"] for d in data["error"]["details"])
    # A reporting provider still needs a monetary limit.
    sim = create_job(env)
    status, data = job_call("POST", "/submit", sim["job_id"])
    assert status == 409 and any("max_cost_usd" in d["reason"] for d in data["error"]["details"])
    # Account-level policy applies too, and blocks dispatch of an already approved job.
    assert put_project(env["project_id"], require_hard_cost_limit=False)[0] == 200
    approved = create_job(env)
    approve(approved)
    assert put_settings(require_hard_cost_limit=True)[0] == 200
    status, data = job_call("POST", "/dispatch", approved["job_id"], body={})
    assert status == 409 and any("hard cost limit" in d["reason"] for d in data["error"]["details"])


def test_hard_cost_limit_policy_exception_is_recorded_on_the_job(aws):
    env = setup_env()
    assert put_settings(require_hard_cost_limit=True)[0] == 200
    status, _ = put_project(
        env["project_id"], cost_limit_exception=True, cost_limit_exception_reason="Owner accepted estimated spend"
    )
    assert status == 200
    job = ready_job(env)
    a = claim(env["credential"])[0]
    assert a["job_id"] == job["job_id"]
    jb = job_budget(job["job_id"])
    assert jb["policy"]["hard_limit_required"] is True and jb["policy"]["policy_exception"] is True
    assert jb["policy"]["policy_exception_reason"] == "Owner accepted estimated spend"
    assert jb["reservations"][0]["policy_exception"] is True
    used = [x for x in audit_actions(env["account_id"]) if x["action"] == "budget.policy_exception_used"]
    assert used and used[0]["target_id"] == job["job_id"]
    assert any(e["type"] == "policy_exception_used" for e in events(job_id=job["job_id"]))


# ---------------------------------------------------------------- notifications / events


def test_warning_thresholds_notify_once_per_bucket(aws):
    env = setup_env(agent={"max_cost_usd": 2, "max_concurrent": 4}, max_concurrent=4)
    assert put_settings(daily_limit_usd=4, warning_thresholds=[50, 100])[0] == 200
    ready_job(env)
    claim(env["credential"])
    warnings = [n for n in stored_notifications(env["account_id"]) if n["type"] == "budget.warning"]
    assert len(warnings) == 1 and "50%" in warnings[0]["title"] and "UTC" in warnings[0]["title"]
    assert "estimates are not exact" in warnings[0]["body"]
    ready_job(env)
    claim(env["credential"])
    notes = stored_notifications(env["account_id"])
    assert len([n for n in notes if n["type"] == "budget.warning"]) == 1
    assert len([n for n in notes if n["type"] == "budget.exhausted"]) == 1
    types = [e["type"] for e in events()]
    assert "threshold" in types and "exhausted" in types


def test_events_are_paged_and_filterable(aws):
    env = setup_env(agent={"max_cost_usd": 1})
    a = running(env)
    complete(env["credential"], a, "completed", usage={"provider_reported": {"cost_usd": 0.2}})
    status, data = dash("GET /v1/budgets/events", "user-a", query={"limit": "1"})
    assert status == 200 and len(data["data"]["items"]) == 1 and data["pagination"]["next_cursor"]
    items = events(job_id=a["job_id"])
    assert {e["type"] for e in items} >= {"reserved", "settled"}
    assert all(e["event_id"].startswith("bev_") for e in items)
    settled = next(e for e in items if e["type"] == "settled")
    assert settled["provider_reported_usd"] == 0.2 and "estimated_usd" not in settled
    assert dash("GET /v1/budgets/events", "user-a", query={"cursor": "garbage"})[0] == 400


def test_day_buckets_are_utc(aws):
    from datetime import UTC, datetime

    from execution import budgets

    at = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
    assert budgets.periods(at) == {"day": "2026-12-31", "month": "2026-12"}
    r = budgets.resets(at)
    assert r["day_resets_at"].startswith("2027-01-01T00:00:00") and r["month_resets_at"].startswith("2027-01-01")
    assert budgets.counter_sk("day", "2026-12-31", "account", "a1") == "CTR#D#2026-12-31#account#a1"
    assert budgets.dec(0.1) + budgets.dec(0.2) == Decimal("0.300000")
