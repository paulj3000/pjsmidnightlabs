"""Workflow rules engine: matching, idempotency, loop prevention, dry-run, recommendations."""

from __future__ import annotations

from typing import Any

import pytest
from rules_helpers import (
    account_id,
    create_project,
    create_rule,
    executions,
    inbox,
    rec_route,
    recommendations,
    rule_route,
    stored,
)

from activity.service import list_audit, query_activity, record_activity
from execution.keys import jobs_partition
from rules import adapters, engine, store
from shared import db

TASK_ID = "tsk_01jabcdefghjkmnpqrstvwxyz0"
HOST_ID = "hst_01jabcdefghjkmnpqrstvwxyz0"
JOB_ID = "job_01jabcdefghjkmnpqrstvwxyz0"


def _job_failed(acct: str, pid: str | None = None, **details: Any) -> str | None:
    return record_activity(
        acct,
        type="job.failed",
        title="Job failed: TASK-7",
        severity="error",
        project_ids=[pid] if pid else None,
        details={"job_id": JOB_ID, "task_id": TASK_ID, "project_id": pid, **details},
    )


def test_automatic_notify_on_job_failed(aws):
    acct = account_id()
    pid = create_project()
    rule = create_rule(mode="automatic", parameters={"severity": "critical"})
    _job_failed(acct, pid)
    runs = executions(rule["rule_id"])
    assert [r["outcome"] for r in runs] == ["applied"]
    items = stored(inbox())
    assert len(items) == 1
    assert items[0]["type"] == "job.failed" and items[0]["notification_severity"] == "critical"
    assert items[0]["project_id"] == pid and items[0]["unread"] is True
    _, got = rule_route("GET", "", rule["rule_id"])
    assert got["data"]["execution_count"] == 1 and got["data"]["last_triggered_at"]


def test_recommend_mode_creates_recommendation_not_notification(aws):
    acct = account_id()
    rule = create_rule()  # notify, recommend mode (default)
    _job_failed(acct)
    assert stored(inbox()) == []
    recs = recommendations()
    assert len(recs) == 1 and recs[0]["kind"] == "notify" and recs[0]["status"] == "pending"
    assert recs[0]["rule_id"] == rule["rule_id"]
    assert executions(rule["rule_id"])[0]["outcome"] == "recommended"
    # Applying the notify recommendation sends it.
    status, applied = rec_route("apply", recs[0]["recommendation_id"])
    assert status == 200 and applied["data"]["status"] == "applied"
    assert len(stored(inbox())) == 1


def test_disabled_rules_and_unrelated_events_do_nothing(aws):
    acct = account_id()
    rule = create_rule(mode="automatic", enabled=False)
    _job_failed(acct)
    record_activity(acct, type="agent.message", title="hello")
    record_activity(acct, type="host.offline", title="Host offline", details={"host_id": HOST_ID})
    assert executions(rule["rule_id"]) == []
    assert recommendations() == []


def test_project_scope_and_conditions(aws):
    acct = account_id()
    pid, other = create_project(), create_project(name="Other")
    scoped = create_rule(project_id=pid, mode="automatic")
    host_rule = create_rule(mode="automatic", conditions={"host_id": HOST_ID})
    _job_failed(acct, other, host_id="hst_01jzzzzzzzzzzzzzzzzzzzzzzz")
    assert executions(scoped["rule_id"]) == [] and executions(host_rule["rule_id"]) == []
    _job_failed(acct, pid, host_id=HOST_ID)
    assert len(executions(scoped["rule_id"])) == 1 and len(executions(host_rule["rule_id"])) == 1


def test_idempotent_execution_per_rule_and_event(aws):
    acct = account_id()
    rule = create_rule(mode="automatic")
    item = {
        "event_id": "01JABCDEFGHJKMNPQRSTVWXYZ0",
        "type": "job.failed",
        "title": "Job failed",
        "details_json": '{"job_id": "x"}',
    }
    engine.on_activity(acct, item)
    engine.on_activity(acct, item)  # redelivery of the same event
    engine.on_activity(acct, dict(item))
    assert len(executions(rule["rule_id"])) == 1
    assert len(stored(inbox())) == 1
    # A different event runs again.
    engine.on_activity(acct, {**item, "event_id": "01JABCDEFGHJKMNPQRSTVWXYZ1"})
    assert len(executions(rule["rule_id"])) == 2


def test_loop_prevention(aws):
    acct = account_id()
    rule = create_rule(mode="automatic")
    record_activity(acct, type="job.failed", title="Caused by a rule", origin="rule")
    assert executions(rule["rule_id"]) == []
    # Events recorded while a rule runs never trigger rules either (depth 1).
    token = engine._IN_RULE.set(True)
    try:
        record_activity(acct, type="job.failed", title="nested")
    finally:
        engine._IN_RULE.reset(token)
    assert executions(rule["rule_id"]) == []
    # A rule-caused event is stored with origin "rule".
    events, _ = query_activity(acct, {}, 10)
    assert {e["title"]: e["origin"] for e in events} == {"Caused by a rule": "rule", "nested": None}


def test_engine_failures_never_break_the_original_write(aws, monkeypatch):
    acct = account_id()
    create_rule(mode="automatic")

    def boom(*_a, **_k):
        raise RuntimeError("store down")

    monkeypatch.setattr(store, "load_rules", boom)
    assert _job_failed(acct) is not None  # the activity is still recorded


def test_flag_jobs_on_host_offline(aws):
    acct = account_id()
    table = db.platform_table()
    for job_id, status, host in (
        (JOB_ID, "running", HOST_ID),
        ("job_01jzzzzzzzzzzzzzzzzzzzzzz1", "completed", HOST_ID),
        ("job_01jzzzzzzzzzzzzzzzzzzzzzz2", "running", "hst_01jzzzzzzzzzzzzzzzzzzzzzzz"),
    ):
        table.put_item(
            Item={
                "pk": jobs_partition(acct),
                "sk": f"JOB#{job_id}",
                "account_id": acct,
                "job_id": job_id,
                "status": status,
                "host_id": host,
                "version": 3,
            }
        )
    rule = create_rule(trigger="host.offline", action="flag_jobs", mode="automatic")
    record_activity(acct, type="host.offline", title="Host went offline", details={"host_id": HOST_ID})
    runs = executions(rule["rule_id"])
    assert runs[0]["outcome"] == "applied" and runs[0]["result"]["flagged_job_ids"] == [JOB_ID]
    job = table.get_item(Key={"pk": jobs_partition(acct), "sk": f"JOB#{JOB_ID}"})["Item"]
    assert job["investigation_flag"]["reason"] == "host offline"
    assert job["status"] == "running" and job["version"] == 3  # no status or version change
    other = table.get_item(Key={"pk": jobs_partition(acct), "sk": "JOB#job_01jzzzzzzzzzzzzzzzzzzzzzz1"})["Item"]
    assert "investigation_flag" not in other
    events, _ = query_activity(acct, {"type": "job.flagged"}, 10)
    assert len(events) == 1 and events[0]["origin"] == "rule"
    assert any(n["type"] == "host.offline" for n in stored(inbox()))


def test_reevaluate_blocked(aws, monkeypatch):
    acct = account_id()
    pid = create_project()
    tasks = [
        {"task_id": TASK_ID, "number": 7, "status": "blocked"},
        {"task_id": "tsk_01jzzzzzzzzzzzzzzzzzzzzzz1", "number": 8, "status": "blocked"},
        {"task_id": "tsk_01jzzzzzzzzzzzzzzzzzzzzzz2", "number": 9, "status": "in_development"},
    ]
    monkeypatch.setattr(adapters, "load_tasks", lambda a, p: tasks if (a, p) == (acct, pid) else [])
    monkeypatch.setattr(adapters, "unsatisfied", lambda a, p, t: [] if t == TASK_ID else [{"task_id": "other"}])
    rule = create_rule(trigger="task.dependency_completed", action="reevaluate_blocked", mode="automatic")
    record_activity(
        acct,
        type="task.transitioned",
        title="TASK-3 completed",
        project_ids=[pid],
        details={"task_id": "tsk_01jzzzzzzzzzzzzzzzzzzzzzz3", "project_id": pid, "from": "verified", "to": "completed"},
    )
    run = executions(rule["rule_id"])[0]
    assert run["outcome"] == "applied" and run["result"]["unblockable_task_ids"] == [TASK_ID]
    notes = stored(inbox())
    assert len(notes) == 1 and notes[0]["type"] == "task.blocked" and notes[0]["project_id"] == pid


def test_pr_opened_recommends_transition_and_apply_uses_user_actor(aws, monkeypatch):
    acct = account_id()
    pid = create_project()
    monkeypatch.setattr(
        adapters, "load_tasks", lambda a, p: [{"task_id": TASK_ID, "number": 7, "status": "in_development"}]
    )
    calls: list[tuple] = []

    import work.tasks as tasks_mod

    def fake_transition(account, project, task, to, actor, *, actor_type="user", reason=None, **_kw):
        calls.append((account, project, task, to, actor, actor_type, reason))
        return {"task_id": task, "status": to}

    monkeypatch.setattr(tasks_mod, "transition_task", fake_transition, raising=False)
    create_rule(trigger="github.pr_opened", action="recommend_transition", parameters={"to_status": "code_review"})
    record_activity(
        acct,
        type="github.pull_request.opened",
        title="PR #12 opened: Login",
        project_ids=[pid],
        repo_name="acme/web",
        details={"number": 12, "head_ref": "feature/TASK-7-login", "action": "opened"},
    )
    assert calls == []  # nothing happens until a user applies it
    recs = recommendations()
    assert len(recs) == 1
    rec = recs[0]
    assert rec["kind"] == "recommend_transition" and rec["title"] == "Move TASK-7 to code_review"
    assert rec["target"] == {"type": "task", "id": TASK_ID, "project_id": pid}

    # Another account can neither see, apply nor dismiss it.
    assert recommendations("user-b") == []
    assert rec_route("apply", rec["recommendation_id"], "user-b")[0] == 404
    assert rec_route("dismiss", rec["recommendation_id"], "user-b")[0] == 404

    status, applied = rec_route("apply", rec["recommendation_id"])
    assert status == 200, applied
    assert applied["data"]["status"] == "applied" and applied["data"]["result"]["status"] == "code_review"
    assert calls == [(acct, pid, TASK_ID, "code_review", "user-a", "user", calls[0][6])]
    assert "workflow rule" in calls[0][6]
    # Second apply / dismiss -> 409
    assert rec_route("apply", rec["recommendation_id"])[0] == 409
    assert rec_route("dismiss", rec["recommendation_id"])[0] == 409
    assert recommendations() == []
    assert len(recommendations(status="applied")) == 1
    actions = [e["action"] for e in list_audit(acct, 20, None)[0]]
    assert "recommendation.applied" in actions


def test_failed_apply_keeps_recommendation_pending(aws, monkeypatch):
    acct = account_id()
    create_rule(trigger="qa.execution_failed", action="recommend_corrective_task")
    pid = create_project()
    record_activity(
        acct,
        type="qa.test_failed",
        title="Test failed: Login works",
        project_ids=[pid],
        details={"run_id": "run_x", "case_id": "tc_01jabcdefghjkmnpqrstvwxyz0"},
    )
    rec = recommendations()[0]
    assert rec["target"]["type"] == "test_case"
    status, err = rec_route("apply", rec["recommendation_id"])
    assert status == 409 and err["error"]["code"] == "defect_required"
    assert recommendations()[0]["status"] == "pending"
    status, dismissed = rec_route("dismiss", rec["recommendation_id"])
    assert status == 200 and dismissed["data"]["status"] == "dismissed"
    assert recommendations() == [] and len(recommendations(status="dismissed")) == 1


def test_corrective_task_recommendation_with_defect(aws, monkeypatch):
    acct = account_id()
    pid = create_project()
    created: list[tuple] = []

    def fake_corrective(a, p, d, actor):
        created.append((a, p, d, actor))
        return {"task": {"task_id": TASK_ID}, "created": True}

    monkeypatch.setattr(adapters, "create_corrective_task", fake_corrective)
    rule = store.public_rule(
        store.get_rule_item(
            acct, create_rule(trigger="qa.execution_failed", action="recommend_corrective_task")["rule_id"]
        )
    )
    plan = engine.plan_action(
        acct,
        rule,
        {"event_id": "e1", "title": "Run failed"},
        "qa.execution_failed",
        {"project_ids": [pid], "defect_id": "def_01jabcdefghjkmnpqrstvwxyz0"},
    )
    rec = store.create_recommendation(acct, plan, {"event_id": "e1", "type": "qa.test_failed"})
    status, applied = rec_route("apply", rec["recommendation_id"])
    assert status == 200, applied
    assert created == [(acct, pid, "def_01jabcdefghjkmnpqrstvwxyz0", "user-a")]
    assert applied["data"]["result"] == {
        "task_id": TASK_ID,
        "key": None,
        "defect_id": "def_01jabcdefghjkmnpqrstvwxyz0",
        "created": True,
    }


def test_external_update_never_writes_externally(aws):
    acct = account_id()
    pid = create_project()
    create_rule(trigger="defect.verified", action="recommend_external_update")
    record_activity(
        acct,
        type="qa.defect_status_changed",
        title="Defect DEF-1 moved from ready_for_retest to verified",
        project_ids=[pid],
        details={"defect_id": "def_01jabcdefghjkmnpqrstvwxyz0", "key": "DEF-1", "from": "x", "to": "verified"},
    )
    rec = recommendations()[0]
    assert rec["link"].startswith("/integrations?project=")
    status, applied = rec_route("apply", rec["recommendation_id"])
    assert status == 200 and applied["data"]["result"]["external_write"] is False


def test_unsafe_actions_never_run_automatically(aws):
    acct = account_id()
    plan = {"rule_id": "rul_x", "action": "recommend_transition", "parameters": {"to_status": "code_review"}}
    with pytest.raises(Exception) as exc:
        engine.perform(acct, plan, actor="rule:x", by_user=False)
    assert getattr(exc.value, "code", "") == "approval_required"
    # Even a stored rule forced into automatic mode only recommends for an unsafe action.
    rule = create_rule(trigger="job.failed", action="recommend_transition", parameters={"to_status": "in_development"})
    db.platform_table().update_item(
        Key={"pk": f"ACCT#{acct}#ORCH", "sk": f"RULE#{rule['rule_id']}"},
        UpdateExpression="SET #m = :m",
        ExpressionAttributeNames={"#m": "mode"},
        ExpressionAttributeValues={":m": "automatic"},
    )
    plan = engine.plan_action(
        acct, store.public_rule(store.get_rule_item(acct, rule["rule_id"])), {"event_id": "e"}, "job.failed", {}
    )
    assert plan["automatic"] is False


def test_dry_run_is_pure(aws):
    acct = account_id()
    rule = create_rule(mode="automatic")
    status, body = rule_route(
        "POST", "/dry-run", rule["rule_id"], body={"event": {"type": "job.failed", "title": "Job failed"}}
    )
    assert status == 200, body
    data = body["data"]
    assert data["matched"] is True and data["writes"] is False
    assert data["would"] and data["would"][0].startswith("automatically notify")
    # Nothing was written: no execution, notification, recommendation or idempotency key.
    assert executions(rule["rule_id"]) == [] and stored(inbox()) == [] and recommendations() == []
    assert store.claim_execution(acct, rule["rule_id"], "dry-run") is True  # the key was never written

    _, other = rule_route("POST", "/dry-run", rule["rule_id"], body={"event": {"type": "github.push"}})
    assert other["data"]["matched"] is False and other["data"]["would"] == []
    _, loop = rule_route("POST", "/dry-run", rule["rule_id"], body={"event": {"type": "job.failed", "origin": "rule"}})
    assert loop["data"]["matched"] is False
    assert rule_route("POST", "/dry-run", rule["rule_id"], body={"event": "x"})[0] == 422

    rule_route("PATCH", "", rule["rule_id"], body={"enabled": False})
    _, disabled = rule_route("POST", "/dry-run", rule["rule_id"], body={"event": {"type": "job.failed"}})
    assert disabled["data"]["matched"] is True and disabled["data"]["would"] == []
    assert disabled["data"]["would_if_enabled"]


def test_trigger_mapping():
    from rules.catalogue import match_triggers, normalize_event

    def triggers(**event):
        return [t for t, _ in match_triggers(normalize_event({"event_id": "e", **event}))]

    assert triggers(type="agent.status_changed", details={"to": "idle"}) == ["agent.available"]
    assert triggers(type="agent.status_changed", details={"to": "working"}) == []
    assert triggers(type="github.workflow_run.completed", details={"conclusion": "success"}) == ["github.checks_passed"]
    assert triggers(type="github.workflow_run.completed", details={"conclusion": "failure"}) == []
    assert triggers(type="qa.execution_completed", details={"counts": {"failed": 1}}) == ["qa.execution_failed"]
    assert triggers(type="qa.execution_completed", details={"counts": {"passed": 3}}) == ["qa.test_passed"]
    assert triggers(type="task.transitioned", details={"to": "ready_for_qa"}) == ["task.ready_for_qa"]
    assert triggers(type="task.transitioned", details={"to": "verified"}) == ["task.dependency_completed"]
    assert triggers(type="job.timed_out") == ["job.failed"]
    assert triggers(type="host.offline", details={"host_id": HOST_ID}) == ["host.offline"]
