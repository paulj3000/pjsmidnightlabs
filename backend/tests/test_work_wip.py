"""WIP limits (v0.5.1): stage, project, agent and capability-group limits on tasks; host, agent-profile and
group limits on dispatch; overrides; lazy counting of existing work; concurrency of the count items."""

from __future__ import annotations

import pytest
from work_helpers import create_project, create_task, transition, work

from backend_helpers import dash
from shared import db

AGENT = "agt_" + "a" * 32
AGENT_2 = "agt_" + "b" * 32


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def seed_agent(sub="user-a", agent_id=AGENT, name="builder"):
    db.agents_table().put_item(Item={"account_id": account_of(sub), "agent_id": agent_id, "agent_name": name})


def settings(pid, sub="user-a", **fields):
    status, body = work("GET", "/work/settings", pid, sub)
    assert status == 200, body
    status, body = work("PUT", "/work/settings", pid, sub, body={**fields, "expected_version": body["data"]["version"]})
    assert status == 200, body
    return body["data"]


def account_limits(sub="user-a", **fields):
    status, body = dash("GET /v1/wip/settings", sub)
    assert status == 200, body
    status, body = dash("PUT /v1/wip/settings", sub, body={**fields, "expected_version": body["data"]["version"]})
    assert status == 200, body
    return body["data"]


def move(pid, task, *statuses, sub="user-a"):
    for to in statuses:
        status, body = transition(pid, task["task_id"], to, sub)
        assert status == 200, body
    return body["data"]


def get(pid, task_id, sub="user-a"):
    return work("GET", "/tasks/{taskId}", pid, sub, params={"taskId": task_id})


# ---------------------------------------------------------------- task limits


def test_stage_limit_is_enforced_on_transitions_and_frees_on_exit(aws):
    pid = create_project()
    settings(pid, wip_limits={"in_development": 1})
    first = create_task(pid, status="ready_for_development")
    second = create_task(pid, status="ready_for_development")
    move(pid, first, "in_development")
    status, body = transition(pid, second["task_id"], "in_development")
    assert status == 409 and body["error"]["code"] == "wip_limit_reached"
    message = body["error"]["message"]
    assert "in development stage allows 1 tasks (1 now)" in message
    assert body["error"]["details"][0] == {
        "scope": "stage",
        "ref": "in_development",
        "project_id": pid,
        "limit": 1,
        "current": 1,
        "message": body["error"]["details"][0]["message"],
    }
    assert get(pid, second["task_id"])[1]["data"]["status"] == "ready_for_development"  # unchanged
    status, body = transition(pid, first["task_id"], "blocked", reason="waiting")
    assert status == 200, body
    move(pid, second, "in_development")


def test_limits_stored_before_this_release_count_existing_tasks(aws):
    """Stage limits were stored but not enforced before v0.5.1: existing tasks are counted lazily."""
    pid = create_project()
    a = create_task(pid, status="ready_for_development")
    b = create_task(pid, status="ready_for_development")
    c = create_task(pid, status="ready_for_development")
    move(pid, a, "in_development")
    move(pid, b, "in_development")
    settings(pid, wip_limits={"in_development": 2})  # already at the limit
    status, body = transition(pid, c["task_id"], "in_development")
    assert status == 409 and "(2 now)" in body["error"]["message"]


def test_project_limit_counts_every_in_progress_status(aws):
    pid = create_project()
    settings(pid, project_wip_limit=2)
    tasks = [create_task(pid, status="ready_for_development", acceptance_criteria=["Works"]) for _ in range(3)]
    move(pid, tasks[0], "assigned")
    move(pid, tasks[1], "in_development", "code_review")
    status, body = transition(pid, tasks[2]["task_id"], "in_development")
    assert status == 409 and "The project allows 2 tasks in progress (2 now)" in body["error"]["message"]
    # moving within in-progress statuses does not need a new slot
    move(pid, tasks[0], "in_development")
    status, body = transition(pid, tasks[1]["task_id"], "ready_for_qa")
    assert status == 200, body
    move(pid, tasks[2], "in_development")


def test_creation_into_a_limited_stage_is_enforced(aws):
    pid = create_project()
    settings(pid, wip_limits={"ready_for_development": 1})
    create_task(pid, status="ready_for_development")
    status, body = work("POST", "/tasks", pid, body={"title": "Second", "status": "ready_for_development"})
    assert status == 409 and body["error"]["code"] == "wip_limit_reached"
    assert create_task(pid, status="backlog")["status"] == "backlog"


def test_agent_limit_on_assignment_and_transition(aws):
    pid = create_project()
    seed_agent()
    seed_agent(agent_id=AGENT_2, name="reviewer")
    account_limits(agents={AGENT: 1})
    a = create_task(pid, status="ready_for_development", assigned_agent_id=AGENT)
    b = create_task(pid, status="ready_for_development", assigned_agent_id=AGENT)
    move(pid, a, "in_development")
    status, body = transition(pid, b["task_id"], "in_development")
    assert status == 409 and "Agent builder allows 1 tasks in progress (1 now)" in body["error"]["message"]
    # an in-progress task re-assigned to the limited agent
    c = create_task(pid, status="ready_for_development", assigned_agent_id=AGENT_2)
    move(pid, c, "in_development")
    status, body = work(
        "PATCH", "/tasks/{taskId}", pid, params={"taskId": c["task_id"]}, body={"assigned_agent_id": AGENT}
    )
    assert status == 409 and body["error"]["code"] == "wip_limit_reached"
    # unassigning frees the slot
    status, body = work(
        "PATCH", "/tasks/{taskId}", pid, params={"taskId": a["task_id"]}, body={"assigned_agent_id": None}
    )
    assert status == 200, body
    move(pid, b, "in_development")


def test_capability_group_limit_by_group_name_and_member_agent(aws):
    pid = create_project()
    seed_agent()
    settings(pid, capability_groups=[{"name": "backend", "capability": "python", "agent_ids": [AGENT], "wip_limit": 1}])
    a = create_task(pid, status="ready_for_development", assigned_agent_group="backend")
    b = create_task(pid, status="ready_for_development", assigned_agent_id=AGENT)
    move(pid, a, "in_development")
    status, body = transition(pid, b["task_id"], "in_development")
    assert status == 409 and "Capability group backend allows 1 tasks in progress" in body["error"]["message"]
    status, body = work("GET", "/work/wip", pid)
    assert status == 200, body
    rows = {(r["scope"], r["ref"]): r for r in body["data"]["limits"]}
    assert rows[("group", "backend")]["current"] == 1 and rows[("group", "backend")]["at_limit"]


def test_allowed_transitions_explain_wip_limits(aws):
    pid = create_project()
    settings(pid, wip_limits={"in_development": 1})
    a = create_task(pid, status="ready_for_development")
    b = create_task(pid, status="ready_for_development")
    move(pid, a, "in_development")
    detail = get(pid, b["task_id"])[1]["data"]
    entry = next(t for t in detail["allowed_transitions"] if t["to"] == "in_development")
    assert entry["allowed"] is False and entry["wip_limited"] is True and entry["override_possible"] is False
    assert "WIP limit reached" in entry["reason"]
    settings(pid, allow_wip_override=True)
    entry = next(t for t in get(pid, b["task_id"])[1]["data"]["allowed_transitions"] if t["to"] == "in_development")
    assert entry["override_possible"] is True


def test_override_requires_policy_user_and_reason_and_is_audited(aws):
    from work import tasks as task_mod

    pid = create_project()
    settings(pid, wip_limits={"in_development": 1})
    a = create_task(pid, status="ready_for_development")
    b = create_task(pid, status="ready_for_development")
    move(pid, a, "in_development")
    status, body = transition(pid, b["task_id"], "in_development", override=True, reason="hotfix")
    assert status == 409 and body["error"]["code"] == "wip_limit_reached"  # policy does not allow overrides
    settings(pid, allow_wip_override=True)
    status, body = transition(pid, b["task_id"], "in_development", override=True)
    assert status == 422 and body["error"]["details"][0]["field"] == "reason"
    with pytest.raises(Exception) as err:  # an agent never overrides
        task_mod.transition_task(
            account_of(), pid, b["task_id"], "in_development", "agent:x", actor_type="agent", override=True, reason="x"
        )
    assert getattr(err.value, "code", None) == "wip_limit_reached"
    status, body = transition(pid, b["task_id"], "in_development", override=True, reason="Production hotfix")
    assert status == 200, body
    assert body["data"]["status"] == "in_development"
    audit = [a for a in dash("GET /v1/audit")[1]["data"]["items"] if a["action"] == "work.task_wip_override"]
    assert audit and audit[0]["target_id"] == b["task_id"]
    history = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": b["task_id"]})[1]["data"]["items"]
    entry = next(h for h in history if h["type"] == "wip_override")
    assert entry["reason"] == "Production hotfix" and entry["override"] is True
    assert "allows 1 tasks" in entry["changes"]["wip_limits"]["to"]
    # the count now holds both tasks (over the limit, recorded)
    rows = work("GET", "/work/wip", pid)[1]["data"]["limits"]
    assert rows[0]["current"] == 2


def test_assignment_override_with_reason(aws):
    pid = create_project()
    seed_agent()
    account_limits(agents={AGENT: 1})
    settings(pid, allow_wip_override=True)
    a = create_task(pid, status="ready_for_development", assigned_agent_id=AGENT)
    move(pid, a, "in_development")
    b = create_task(pid, status="ready_for_development")
    move(pid, b, "in_development")
    payload = {"assigned_agent_id": AGENT, "wip_override": True}
    status, body = work("PATCH", "/tasks/{taskId}", pid, params={"taskId": b["task_id"]}, body=payload)
    assert status == 422 and body["error"]["details"][0]["field"] == "reason"
    payload["override_reason"] = "Pairing on the incident"
    status, body = work("PATCH", "/tasks/{taskId}", pid, params={"taskId": b["task_id"]}, body=payload)
    assert status == 200 and body["data"]["assigned_agent_id"] == AGENT


def test_bulk_transition_respects_limits(aws):
    pid = create_project()
    settings(pid, wip_limits={"in_development": 2})
    ids = [create_task(pid, status="ready_for_development")["task_id"] for _ in range(3)]
    status, body = work(
        "POST", "/tasks/bulk", pid, body={"task_ids": ids, "action": "transition", "to": "in_development"}
    )
    assert status == 200, body
    assert body["data"]["succeeded"] == 2 and body["data"]["failed"] == 1
    failed = next(r for r in body["data"]["results"] if not r["ok"])
    assert failed["error"]["code"] == "wip_limit_reached"


def test_removing_a_limit_drops_the_count_and_re_adding_rebuilds_it(aws):
    pid = create_project()
    settings(pid, wip_limits={"in_development": 1})
    a = create_task(pid, status="ready_for_development")
    b = create_task(pid, status="ready_for_development")
    move(pid, a, "in_development")
    settings(pid, wip_limits={})
    move(pid, b, "in_development")  # unlimited now
    settings(pid, wip_limits={"in_development": 3})
    rows = work("GET", "/work/wip", pid)[1]["data"]["limits"]
    assert rows[0]["current"] == 2
    c = create_task(pid, status="ready_for_development")
    move(pid, c, "in_development")
    d = create_task(pid, status="ready_for_development")
    status, body = transition(pid, d["task_id"], "in_development")
    assert status == 409 and "(3 now)" in body["error"]["message"]


def test_reconcile_rebuilds_counts(aws):
    from work import wip

    pid = create_project()
    settings(pid, wip_limits={"in_development": 5})
    a = create_task(pid, status="ready_for_development")
    move(pid, a, "in_development")
    scope = wip.Scope("stage", "in_development", 5, pid)
    db.platform_table().update_item(
        Key={"pk": wip.wip_pk(account_of()), "sk": scope.sk},
        UpdateExpression="ADD members :m",
        ExpressionAttributeValues={":m": {"tsk_" + "9" * 26}},
    )  # drift
    assert work("GET", "/work/wip", pid)[1]["data"]["limits"][0]["current"] == 2
    status, body = work("POST", "/work/wip/reconcile", pid, body={})
    assert status == 200, body
    assert body["data"]["limits"][0]["current"] == 1


# ---------------------------------------------------------------- concurrency


def test_concurrent_writer_that_took_the_last_slot_cancels_the_transaction(aws, monkeypatch):
    """Both requests read a free slot; the conditional count-item write decides (stale pre-check simulated)."""
    from work import wip

    pid = create_project()
    settings(pid, wip_limits={"in_development": 1})
    a = create_task(pid, status="ready_for_development")
    b = create_task(pid, status="ready_for_development")
    move(pid, a, "in_development")
    real = wip.evaluate
    calls = {"n": 0}

    def stale(account_id, adds, member):
        calls["n"] += 1
        return [] if calls["n"] == 1 else real(account_id, adds, member)  # first read misses the other writer

    monkeypatch.setattr(wip, "evaluate", stale)
    status, body = transition(pid, b["task_id"], "in_development")
    assert status == 409 and body["error"]["code"] == "wip_limit_reached", body
    assert "(1 now)" in body["error"]["message"]
    assert calls["n"] >= 2  # the cancelled transaction was re-evaluated
    detail = get(pid, b["task_id"])[1]["data"]
    assert detail["status"] == "ready_for_development" and detail["version"] == b["version"]
    history = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": b["task_id"]})[1]["data"]["items"]
    assert not [h for h in history if h["type"] == "transition"]


def test_parallel_transitions_never_exceed_the_limit(aws, monkeypatch):
    """Six threads race for two slots.

    moto's DynamoDB backend is not thread-safe (a cancelled transaction restores a copy of the whole table), so
    each backend call is made atomic with a lock, which is what DynamoDB guarantees per request. The threads
    still interleave freely *between* requests, and a barrier makes all six pass the pre-check before any of
    them writes, so only the conditional count-item write can keep the limit. This verifies the logic, not
    the real service.
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from moto.dynamodb.models import DynamoDBBackend

    lock = threading.RLock()
    # moto is not thread-safe: serialise every operation the code under test uses (batch_get_item included).
    ops = ("transact_write_items", "update_item", "put_item", "get_item", "query", "delete_item")
    for name in (*ops, "batch_get_item", "batch_write_item", "scan", "transact_get_items"):
        original = getattr(DynamoDBBackend, name)

        def locked(self, *args, __original=original, **kwargs):
            with lock:
                return __original(self, *args, **kwargs)

        monkeypatch.setattr(DynamoDBBackend, name, locked)

    from work import wip

    pid = create_project()
    settings(pid, wip_limits={"in_development": 2})
    tasks = [create_task(pid, status="ready_for_development") for _ in range(6)]
    # Every thread finishes its first pre-check (all see free slots) before any of them writes.
    barrier = threading.Barrier(6, timeout=30)
    seen = threading.local()
    real = wip.evaluate

    def racing(account_id, adds, member):
        out = real(account_id, adds, member)
        if not getattr(seen, "done", False):
            seen.done = True
            barrier.wait()
        return out

    monkeypatch.setattr(wip, "evaluate", racing)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda t: transition(pid, t["task_id"], "in_development")[0], tasks))
    assert results.count(200) == 2 and results.count(409) == 4, results
    _, body = work("GET", "/tasks", pid)
    in_dev = [t for t in body["data"]["items"] if t["status"] == "in_development"]
    assert len(in_dev) == 2
    rows = work("GET", "/work/wip", pid)[1]["data"]["limits"]
    assert rows[0]["current"] == 2 and sorted(rows[0]["members"]) == sorted(t["task_id"] for t in in_dev)


def test_count_item_condition_is_atomic(aws):
    """The conditional ADD itself refuses a member beyond the limit and is idempotent for a member."""
    from botocore.exceptions import ClientError

    from work import common as c
    from work import wip

    account = dash("GET /v1/account")[1]["data"]["account_id"]
    scope = wip.Scope("stage", "in_development", 1, "prj_x")
    wip._put_counter(account, scope, set(), conditional=True)
    c.transact([wip.add_item(account, scope, "tsk_a", enforce=True)])
    c.transact([wip.add_item(account, scope, "tsk_a", enforce=True)])  # idempotent
    with pytest.raises(ClientError):
        c.transact([wip.add_item(account, scope, "tsk_b", enforce=True)])
    assert wip.members(account, scope) == {"tsk_a"}
    c.transact([wip.add_item(account, scope, "tsk_b", enforce=False)])  # override path
    assert wip.members(account, scope) == {"tsk_a", "tsk_b"}


# ---------------------------------------------------------------- validation / isolation


def test_settings_validation(aws):
    pid = create_project()
    version = work("GET", "/work/settings", pid)[1]["data"]["version"]
    bad = {
        "project_wip_limit": 0,
        "capability_groups": [{"name": "x"}, {"name": "", "capability": "py"}],
        "expected_version": version,
    }
    status, body = work("PUT", "/work/settings", pid, body=bad)
    assert status == 422
    fields = {d["field"] for d in body["error"]["details"]}
    assert {"project_wip_limit", "capability_groups[0]", "capability_groups[1].name"} <= fields
    dup = [{"name": "a", "capability": "py"}, {"name": "a", "capability": "go"}]
    status, body = work("PUT", "/work/settings", pid, body={"capability_groups": dup, "expected_version": version})
    assert status == 422
    data = settings(pid, project_wip_limit=3, allow_wip_override=True)
    assert data["project_wip_limit"] == 3 and data["allow_wip_override"] is True
    data = settings(pid, project_wip_limit=None)
    assert data["project_wip_limit"] is None


def test_account_limits_validate_ids_and_tenant(aws):
    dash("GET /v1/account", "user-b")
    seed_agent("user-b", AGENT_2)
    status, body = dash("PUT /v1/wip/settings", "user-a", body={"agents": {AGENT_2: 1}})
    assert status == 422  # another account's agent is "not found"
    status, body = dash("PUT /v1/wip/settings", "user-a", body={"hosts": {"hst_" + "1" * 26: 0}})
    assert status == 422
    status, body = dash("PUT /v1/wip/settings", "user-a", body={"mystery": {}})
    assert status == 422
    status, body = dash("GET /v1/wip", "user-b")
    assert status == 200 and body["data"]["limits"] == []


def test_project_wip_status_is_tenant_isolated(aws):
    pid = create_project()
    dash("GET /v1/account", "user-b")
    status, _ = work("GET", "/work/wip", pid, "user-b")
    assert status == 404
    status, _ = work("POST", "/work/wip/reconcile", pid, "user-b", body={})
    assert status == 404


# ---------------------------------------------------------------- dispatch


def _approved(env, **kw):
    from execution_helpers import approve, create_job

    job = create_job(env, **kw)
    approve(job)
    return job


def test_host_limit_blocks_dispatch_with_a_clear_reason(aws):
    from execution_helpers import job_call, make_task

    env = __import__("execution_helpers").setup_env()
    account_limits(hosts={env["host_id"]: 1})
    first = _approved(env)
    status, body = job_call("POST", "/dispatch", first["job_id"], body={})
    assert status == 200, body
    other = make_task(env["account_id"], env["project_id"])
    second = _approved(env, task=other)
    preview = job_call("GET", "/dispatch-preview", second["job_id"])[1]["data"]
    entry = preview["items"][0]
    assert entry["wip_limited"] is True and not entry["eligible"]
    assert any("allows 1 active jobs (1 now)" in r for r in entry["reasons"])
    assert preview["wip"]["hosts_at_limit"] == [env["host_id"]]
    status, body = job_call("POST", "/dispatch", second["job_id"], body={})
    assert status == 409 and body["error"]["code"] == "wip_limit_reached"
    assert "active jobs (1 now)" in body["error"]["message"]
    status, body = job_call("POST", "/dispatch", second["job_id"], body={"host_id": env["host_id"]})
    assert status == 409 and body["error"]["code"] == "wip_limit_reached"


def test_finished_jobs_free_their_slot(aws):
    from execution_helpers import claim, complete, job_call, make_task

    env = __import__("execution_helpers").setup_env()
    account_limits(hosts={env["host_id"]: 1})
    first = _approved(env)
    assert job_call("POST", "/dispatch", first["job_id"], body={})[0] == 200
    assignment = claim(env["credential"])[0]
    status, body = complete(env["credential"], assignment)
    assert status == 200, body
    second = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    status, body = job_call("POST", "/dispatch", second["job_id"], body={})
    assert status == 200, body  # the completed job was pruned from the host's count


def test_agent_profile_limit_and_dispatch_override(aws):
    from execution_helpers import job_call, make_task

    env = __import__("execution_helpers").setup_env()
    account_limits(agent_profiles={env["agent"]["agent_profile_id"]: 1})
    first = _approved(env)
    assert job_call("POST", "/dispatch", first["job_id"], body={})[0] == 200
    second = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    preview = job_call("GET", "/dispatch-preview", second["job_id"])[1]["data"]
    assert preview["wip"]["violations"][0]["scope"] == "agent_profile"
    assert any("Agent profile" in r for r in preview["job_reasons"])
    body = {"wip_override": True, "wip_override_reason": "Release night"}
    status, data = job_call("POST", "/dispatch", second["job_id"], body=body)
    assert status == 409 and data["error"]["code"] == "wip_limit_reached"  # policy does not allow it
    settings(env["project_id"], allow_wip_override=True)
    status, data = job_call("POST", "/dispatch", second["job_id"], body={"wip_override": True})
    assert status == 422
    status, data = job_call("POST", "/dispatch", second["job_id"], body=body)
    assert status == 200, data
    actions = [a["action"] for a in dash("GET /v1/audit")[1]["data"]["items"]]
    assert "execution.job_wip_override" in actions


def test_capability_group_limits_dispatch(aws):
    from execution_helpers import create_agent_profile, job_call, make_task

    env = __import__("execution_helpers").setup_env()
    profile = create_agent_profile(
        "user-a", env["project_id"], env["execution"]["execution_profile_id"], name="Py", capabilities=["python"]
    )
    settings(env["project_id"], capability_groups=[{"name": "py", "capability": "python", "wip_limit": 1}])
    first = _approved({**env, "agent": profile})
    assert job_call("POST", "/dispatch", first["job_id"], body={})[0] == 200
    second = _approved({**env, "agent": profile}, task=make_task(env["account_id"], env["project_id"]))
    status, body = job_call("POST", "/dispatch", second["job_id"], body={})
    assert status == 409 and "Capability group py allows 1 active jobs" in body["error"]["message"]
    third = _approved(env, task=make_task(env["account_id"], env["project_id"]))  # profile without the tag
    assert job_call("POST", "/dispatch", third["job_id"], body={})[0] == 200


def test_automatic_dispatch_never_overrides(aws):
    from execution import dispatch, jobstore
    from execution_helpers import make_task

    env = __import__("execution_helpers").setup_env()
    account_limits(hosts={env["host_id"]: 1})
    settings(env["project_id"], allow_wip_override=True)
    first = _approved(env)
    dispatch.dispatch_item(env["account_id"], jobstore.get_job(env["account_id"], first["job_id"]), "system:auto")
    second = _approved(env, task=make_task(env["account_id"], env["project_id"]))
    job = jobstore.get_job(env["account_id"], second["job_id"])
    with pytest.raises(Exception) as err:
        dispatch.dispatch_item(env["account_id"], job, "system:auto", wip_override=True, wip_override_reason="x")
    assert getattr(err.value, "code", None) == "wip_limit_reached"
