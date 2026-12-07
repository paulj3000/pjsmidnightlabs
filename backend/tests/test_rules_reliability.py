"""Workflow rules v0.5.1: transactional outbox, durable executions, retries, dead letter, reconciliation,
duplicate delivery and the atomic per-account rule limit."""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any

import pytest
from boto3.dynamodb.conditions import Key
from rules_helpers import account_id, create_rule, executions, inbox, recommendations, rule_route, stored

import activity.service as activity
from activity.service import list_audit, query_activity, record_activity
from backend_helpers import dash
from execution import maintenance
from execution.keys import orch_partition
from rules import engine, runner, store
from shared import db
from shared.errors import ApiError

JOB_ID = "job_01jabcdefghjkmnpqrstvwxyz0"
REAL_PROCESS = runner.process
REAL_PERFORM = engine.perform


class Crash(BaseException):
    """Simulates the process dying (not caught by ``except Exception``)."""


def _crash(*_a, **_k):
    raise Crash()


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(runner, "OFFSET", timedelta())


def _advance(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(runner, "OFFSET", runner.OFFSET + timedelta(seconds=seconds))


def _job_failed(acct: str, title: str = "Job failed: TASK-7") -> str | None:
    return record_activity(acct, type="job.failed", title=title, severity="error", details={"job_id": JOB_ID})


def _items(acct: str, prefix: str) -> list[dict[str, Any]]:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(orch_partition(acct)) & Key("sk").begins_with(prefix)
    )
    return resp.get("Items", [])


def _notes(type_: str = "job.failed") -> list[dict[str, Any]]:
    return [n for n in stored(inbox()) if n["type"] == type_]


# ---------------------------------------------------------------- outbox + crash simulation


def test_outbox_is_written_with_the_event_and_replayed_after_a_crash(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")
    monkeypatch.setattr(activity, "_evaluate_rules", _crash)
    with pytest.raises(Crash):
        _job_failed(acct)  # the request dies right after the commit
    monkeypatch.undo()
    monkeypatch.setattr(runner, "OFFSET", timedelta())
    events, _ = query_activity(acct, {}, 10)
    assert [e["type"] for e in events] == ["job.failed"]  # the event is stored ...
    assert len(_items(acct, runner.OBX)) == 1  # ... together with its outbox entry
    assert executions(rule["rule_id"]) == []

    assert runner.run_due()["outbox_replayed"] == 0  # inside the grace period the request may still finish
    _advance(monkeypatch, runner.OUTBOX_GRACE_SECONDS + 1)
    assert maintenance.run()["rules"]["outbox_replayed"] == 1  # the every-minute schedule replays it
    runs = executions(rule["rule_id"])
    assert [(r["state"], r["outcome"], r["attempts"]) for r in runs] == [("completed", "applied", 1)]
    assert _items(acct, runner.OBX) == []
    assert len(_notes()) == 1
    _advance(monkeypatch, 600)
    runner.run_due()  # nothing left to do
    assert len(executions(rule["rule_id"])) == 1 and len(_notes()) == 1


def test_replayed_outbox_ignores_rules_created_after_the_event(aws, monkeypatch):
    acct = account_id()
    old = create_rule(mode="automatic")
    monkeypatch.setattr(activity, "_evaluate_rules", _crash)
    with pytest.raises(Crash):
        _job_failed(acct)
    monkeypatch.undo()
    monkeypatch.setattr(runner, "OFFSET", timedelta(seconds=1))
    newer = create_rule(name="Later rule", mode="automatic")
    _advance(monkeypatch, runner.OUTBOX_GRACE_SECONDS + 5)
    runner.run_due()
    assert len(executions(old["rule_id"])) == 1 and executions(newer["rule_id"]) == []


def test_no_outbox_without_rules_or_for_rule_caused_events(aws):
    acct = account_id()
    _job_failed(acct)
    assert _items(acct, runner.OBX) == []  # no rules: no extra write
    create_rule(mode="automatic")
    record_activity(acct, type="job.failed", title="caused by a rule", origin="rule")
    record_activity(acct, type="agent.message", title="unmapped type")
    assert _items(acct, runner.OBX) == []


def test_crash_after_fan_out_before_processing(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")
    monkeypatch.setattr(runner, "process", _crash)
    with pytest.raises(Crash):
        _job_failed(acct)
    monkeypatch.setattr(runner, "process", REAL_PROCESS)
    runs = executions(rule["rule_id"])
    assert [r["state"] for r in runs] == ["pending"] and _items(acct, runner.OBX) == []
    assert _notes() == []
    runner.run_due()
    assert [r["state"] for r in executions(rule["rule_id"])] == ["completed"]
    assert len(_notes()) == 1


def test_crash_after_side_effect_is_reconciled_without_duplicate(aws, monkeypatch):
    """The worker dies after the notification was written but before the execution was completed."""
    acct = account_id()
    rule = create_rule(mode="automatic")

    def perform_then_crash(*args, **kwargs):
        REAL_PERFORM(*args, **kwargs)
        raise Crash()

    monkeypatch.setattr(engine, "perform", perform_then_crash)
    with pytest.raises(Crash):
        _job_failed(acct)
    monkeypatch.setattr(engine, "perform", REAL_PERFORM)
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "processing" and run["attempts"] == 1
    assert len(_notes()) == 1
    runner.run_due()  # lease still valid: not reclaimed
    assert executions(rule["rule_id"])[0]["state"] == "processing"
    _advance(monkeypatch, runner.LEASE_SECONDS + 1)
    assert runner.run_due()["processed"] == 1  # reconciliation reclaims the expired lease
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "completed" and run["attempts"] == 2
    assert len(_notes()) == 1  # at-least-once processing, idempotent action: still one notification


def test_recommendation_not_duplicated_after_crash(aws, monkeypatch):
    acct = account_id()
    rule = create_rule()  # recommend mode
    real_create = store.create_recommendation

    def create_then_crash(*args, **kwargs):
        real_create(*args, **kwargs)
        raise Crash()

    monkeypatch.setattr(store, "create_recommendation", create_then_crash)
    with pytest.raises(Crash):
        _job_failed(acct)
    monkeypatch.setattr(store, "create_recommendation", real_create)
    _advance(monkeypatch, runner.LEASE_SECONDS + 1)
    runner.run_due()
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "completed" and run["outcome"] == "recommended"
    recs = recommendations()
    assert len(recs) == 1 and recs[0]["recommendation_id"] == run["recommendation_id"]


def test_worker_that_keeps_crashing_is_dead_lettered(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")
    monkeypatch.setattr(engine, "perform", _crash)
    with pytest.raises(Crash):
        _job_failed(acct)
    for _ in range(runner.MAX_ATTEMPTS - 1):
        _advance(monkeypatch, runner.LEASE_SECONDS + 1)
        with pytest.raises(Crash):
            runner.process(acct, rule["rule_id"], executions(rule["rule_id"])[0]["event_id"])
    _advance(monkeypatch, runner.LEASE_SECONDS + 1)
    runner.run_due()
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "dead_letter" and run["last_error"].startswith("lease_expired")
    assert len(_notes("rule.failed")) == 1


# ---------------------------------------------------------------- duplicate delivery


def test_duplicate_delivery_of_the_same_event(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")
    item = {
        "event_id": "01JABCDEFGHJKMNPQRSTVWXYZ0",
        "type": "job.failed",
        "title": "Job failed",
        "details_json": '{"job_id": "x"}',
    }
    engine.on_activity(acct, item)
    engine.on_activity(acct, dict(item))  # redelivery
    # A stale outbox entry for the same event (e.g. delivered twice) is replayed: no second execution.
    db.platform_table().put_item(Item=runner.outbox_item(acct, item))
    _advance(monkeypatch, runner.OUTBOX_GRACE_SECONDS + 1)
    runner.run_due()
    assert len(executions(rule["rule_id"])) == 1
    assert len(_notes()) == 1
    assert _items(acct, runner.OBX) == []
    # Processing an already completed execution again is a no-op.
    assert runner.process(acct, rule["rule_id"], item["event_id"]) is None


def test_concurrent_processors_claim_once(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")
    monkeypatch.setattr(runner, "process", lambda *a, **k: None)  # leave the record pending
    _job_failed(acct)
    monkeypatch.setattr(runner, "process", REAL_PROCESS)
    event_id = executions(rule["rule_id"])[0]["event_id"]
    first = runner.claim(acct, rule["rule_id"], event_id)
    second = runner.claim(acct, rule["rule_id"], event_id)
    assert first is not None and second is None


# ---------------------------------------------------------------- retries, dead letter, user retry


def test_retry_with_backoff_then_dead_letter_and_user_retry(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")

    def flaky(*_a, **_k):
        raise RuntimeError("downstream unavailable: secret-token-123")

    monkeypatch.setattr(engine, "perform", flaky)
    _job_failed(acct)
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "failed" and run["attempts"] == 1 and run["retryable"] is True
    assert run["last_error"] == "error: RuntimeError"  # the exception message is never stored
    assert "secret-token-123" not in str(run)
    assert run["next_attempt_at"] > run["updated_at"]
    assert runner.run_due()["processed"] == 0  # not due yet (backoff)
    for attempt in range(2, runner.MAX_ATTEMPTS + 1):
        _advance(monkeypatch, runner.backoff_seconds(attempt - 1) + 1)
        runner.run_due()
        run = executions(rule["rule_id"])[0]
        assert run["attempts"] == attempt
    assert run["state"] == "dead_letter" and run["outcome"] == "failed"
    assert run["dead_letter_reason"] == "max_attempts" and len(run["attempt_log"]) == runner.MAX_ATTEMPTS
    failures = _notes("rule.failed")
    assert len(failures) == 1 and failures[0]["link"] == f"/orchestrator/rules/{rule['rule_id']}"
    events, _ = query_activity(acct, {"type": "system.rule_execution_dead_lettered"}, 10)
    assert len(events) == 1 and events[0]["origin"] == "rule"  # never re-triggers rules
    _advance(monkeypatch, 3600)
    runner.run_due()
    assert executions(rule["rule_id"])[0]["attempts"] == runner.MAX_ATTEMPTS  # dead letters are never retried

    # A user retries it (audited) once the cause is fixed.
    monkeypatch.setattr(engine, "perform", REAL_PERFORM)
    path = {"ruleId": rule["rule_id"], "executionId": run["execution_id"]}
    assert dash("POST /v1/rules/{ruleId}/executions/{executionId}/retry", "user-b", path_params=path)[0] == 404
    status, body = dash("POST /v1/rules/{ruleId}/executions/{executionId}/retry", path_params=path)
    assert status == 200, body
    assert body["data"]["state"] == "completed" and body["data"]["outcome"] == "applied"
    assert body["data"]["retry_count"] == 1
    assert len(_notes()) == 1
    assert "rule.execution_retried" in [e["action"] for e in list_audit(acct, 20, None)[0]]
    status, body = dash("POST /v1/rules/{ruleId}/executions/{executionId}/retry", path_params=path)
    assert status == 409 and body["error"]["code"] == "execution_not_retryable"


def test_permanent_error_is_dead_lettered_at_once(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")

    def refuse(*_a, **_k):
        raise ApiError(409, "approval_required", "This action requires a user to apply it.")

    monkeypatch.setattr(engine, "perform", refuse)
    _job_failed(acct)
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "dead_letter" and run["attempts"] == 1
    assert run["dead_letter_reason"] == "permanent_error"
    assert len(_notes("rule.failed")) == 1


def test_disabled_rule_before_processing_is_skipped(aws, monkeypatch):
    acct = account_id()
    rule = create_rule(mode="automatic")
    monkeypatch.setattr(runner, "process", lambda *a, **k: None)
    _job_failed(acct)
    monkeypatch.setattr(runner, "process", REAL_PROCESS)
    rule_route("PATCH", "", rule["rule_id"], body={"enabled": False})
    runner.run_due()
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "completed" and run["outcome"] == "skipped" and _notes() == []


def test_all_executions_route_counts_and_filters(aws, monkeypatch):
    acct = account_id()
    good = create_rule(mode="automatic")
    bad = create_rule(name="Bad", mode="automatic", parameters={"severity": "info"})
    real = engine.perform

    def fail_for_bad(account, plan, **kw):
        if plan["rule_id"] == bad["rule_id"]:
            raise RuntimeError("boom")
        return real(account, plan, **kw)

    monkeypatch.setattr(engine, "perform", fail_for_bad)
    _job_failed(acct)
    status, body = dash("GET /v1/rules/executions")
    assert status == 200, body
    assert body["data"]["counts"]["completed"] == 1 and body["data"]["counts"]["failed"] == 1
    status, body = dash("GET /v1/rules/executions", query={"state": "failed"})
    assert [e["rule_id"] for e in body["data"]["items"]] == [bad["rule_id"]]
    status, body = dash("GET /v1/rules/executions", query={"rule_id": good["rule_id"]})
    assert [e["state"] for e in body["data"]["items"]] == ["completed"]
    assert all("event_json" not in e and "lease_id" not in e for e in body["data"]["items"])
    assert dash("GET /v1/rules/executions", query={"state": "bogus"})[0] == 422
    _, other = dash("GET /v1/rules/executions", "user-b")
    assert other["data"]["items"] == []


def test_legacy_execution_records_read_as_completed(aws):
    acct = account_id()
    rule = create_rule()
    db.platform_table().put_item(
        Item={
            "pk": orch_partition(acct),
            "sk": f"RULEEXEC#{rule['rule_id']}#01JABCDEFGHJKMNPQRSTVWXYZ9",
            "account_id": acct,
            "rule_id": rule["rule_id"],
            "outcome": "applied",
            "at": "2026-01-01T00:00:00.000Z",
        }
    )
    run = executions(rule["rule_id"])[0]
    assert run["state"] == "completed" and run["retryable"] is False


# ---------------------------------------------------------------- rule limit (atomic)


def test_rule_limit_is_enforced_even_with_stale_reads(aws, monkeypatch):
    monkeypatch.setattr(store, "MAX_RULES", 3)
    acct = account_id()
    for i in range(3):
        create_rule(name=f"r{i}")
    monkeypatch.setattr(store, "load_rules", lambda a: [])  # a stale read can no longer let a create through
    status, body = dash("POST /v1/rules", body={"name": "x", "trigger": "job.failed", "action": "notify"})
    assert status == 409 and body["error"]["code"] == "rule_limit_reached"
    assert store.rule_count(acct) == 3


def test_legacy_account_counter_is_initialised_from_stored_rules(aws, monkeypatch):
    monkeypatch.setattr(store, "MAX_RULES", 3)
    acct = account_id()
    for i in range(2):  # rules written before the counter existed
        db.platform_table().put_item(
            Item={
                "pk": orch_partition(acct),
                "sk": f"RULE#rul_01jabcdefghjkmnpqrstvwxy{i}0",
                "account_id": acct,
                "rule_id": f"rul_01jabcdefghjkmnpqrstvwxy{i}0",
                "name": f"legacy {i}",
                "trigger": "job.failed",
                "action": "notify",
                "mode": "recommend",
            }
        )
    assert store.rule_count(acct) is None
    create_rule(name="third")
    assert store.rule_count(acct) == 3
    assert dash("POST /v1/rules", body={"name": "x", "trigger": "job.failed", "action": "notify"})[0] == 409


@pytest.mark.parametrize("legacy", [False, True])
def test_concurrent_rule_creation_at_the_limit(aws, monkeypatch, legacy):
    """Six requests race for the last slot. moto's in-memory backend is not thread-safe, so each AWS call is
    serialised (as DynamoDB serialises writes to one item) while the request logic runs concurrently."""
    from moto.core.botocore_stubber import BotocoreStubber

    aws_lock = threading.Lock()
    real_call = BotocoreStubber.__call__

    def locked(self, *args, **kwargs):
        with aws_lock:
            return real_call(self, *args, **kwargs)

    monkeypatch.setattr(BotocoreStubber, "__call__", locked)
    monkeypatch.setattr(store, "MAX_RULES", 5)
    acct = account_id()
    for i in range(4):
        create_rule(name=f"r{i}")
    if legacy:  # an account from before the counter: the racing requests also race to initialise it
        db.platform_table().delete_item(Key={"pk": orch_partition(acct), "sk": store.RULECOUNT_SK})
    barrier = threading.Barrier(6)
    statuses: list[int] = []
    lock = threading.Lock()

    def create(n: int) -> None:
        barrier.wait()
        status, _ = dash("POST /v1/rules", body={"name": f"c{n}", "trigger": "job.failed", "action": "notify"})
        with lock:
            statuses.append(status)

    threads = [threading.Thread(target=create, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(statuses) == [201, 409, 409, 409, 409, 409]
    assert len(store.load_rules(acct)) == 5 and store.rule_count(acct) == 5
