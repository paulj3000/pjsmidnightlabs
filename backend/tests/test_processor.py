import json
from datetime import UTC, datetime, timedelta
from unittest import mock

import boto3
import pytest
from botocore.exceptions import ClientError

from backend_helpers import drain_queue, make_account, make_key, report_event, sqs_event
from ingestion import handler as ingestion
from processor import handler as processor
from shared.ids import agent_id_for, ulid
from shared.timeutil import iso


def agents_items(account_id):
    return (
        boto3.resource("dynamodb")
        .Table("pml-agents")
        .query(KeyConditionExpression="account_id = :a", ExpressionAttributeValues={":a": account_id})["Items"]
    )


def message_items(account_id):
    return (
        boto3.resource("dynamodb")
        .Table("pml-messages")
        .query(KeyConditionExpression="account_id = :a", ExpressionAttributeValues={":a": account_id})["Items"]
    )


def envelope(account_id, key_id, agent="LAI-15", message="hello", data=None, at=None, mid=None, status=None):
    at = at or datetime.now(UTC)
    env = {
        "schema_version": 1,
        "message_id": mid or ulid(at),
        "account_id": account_id,
        "api_key_id": key_id,
        "received_at": iso(at),
        "agent": agent,
        "message": message,
        "data": data,
        "source": "api",
    }
    if status is not None:
        env["status"] = status
    return env


def record(env, sqs_id=None):
    return {"messageId": sqs_id or env["message_id"], "body": json.dumps(env)}


@pytest.fixture
def ctx(aws):
    acct = make_account()
    key = make_key(acct["account_id"])
    return {"account_id": acct["account_id"], "key_id": key["key_id"], "api_key": key["api_key"]}


def test_end_to_end_ingest_and_process(aws, ctx):
    for msg, data in [("Agent started", {"status": "running", "project": "LAI"}), ("Done", {"status": "released"})]:
        payload = {"agent": "LAI-15", "message": msg, "data": data}
        assert ingestion.handler(report_event(payload, ctx["api_key"]), None)["statusCode"] == 202
    result = processor.handler(sqs_event(drain_queue(aws)), None)
    assert result == {"batchItemFailures": []}
    [agent] = agents_items(ctx["account_id"])
    assert agent["agent_name"] == "LAI-15"
    assert agent["message_count"] == 2
    assert agent["latest_message"] == "Done"
    assert agent["latest_status"] == "released"
    assert agent["latest_project"] == "LAI"
    assert len(message_items(ctx["account_id"])) == 2


def test_auto_discovery_of_multiple_agents(aws, ctx):
    recs = [record(envelope(ctx["account_id"], ctx["key_id"], agent=f"Agent-{i}")) for i in range(3)]
    processor.handler(sqs_event(recs), None)
    names = sorted(a["agent_name"] for a in agents_items(ctx["account_id"]))
    assert names == ["Agent-0", "Agent-1", "Agent-2"]
    account = (
        boto3.resource("dynamodb").Table("pml-accounts").get_item(Key={"pk": f"ACCOUNT#{ctx['account_id']}"})["Item"]
    )
    assert account["agent_count"] == 3


def test_duplicate_delivery_does_not_duplicate(aws, ctx):
    env = envelope(ctx["account_id"], ctx["key_id"])
    processor.handler(sqs_event([record(env, "sqs-1")]), None)
    processor.handler(sqs_event([record(env, "sqs-1")]), None)
    processor.handler(sqs_event([record(env, "sqs-2"), record(env, "sqs-3")]), None)
    [agent] = agents_items(ctx["account_id"])
    assert agent["message_count"] == 1
    assert len(message_items(ctx["account_id"])) == 1


def test_out_of_order_delivery(aws, ctx):
    t0 = datetime(2026, 1, 1, 12, tzinfo=UTC)
    newer = envelope(ctx["account_id"], ctx["key_id"], message="newer", data={"status": "done"}, at=t0 + timedelta(1))
    older = envelope(ctx["account_id"], ctx["key_id"], message="older", data={"status": "start"}, at=t0)
    processor.handler(sqs_event([record(newer)]), None)
    processor.handler(sqs_event([record(older)]), None)
    [agent] = agents_items(ctx["account_id"])
    assert agent["latest_message"] == "newer"
    assert agent["latest_status"] == "done"
    assert agent["last_reported_at"] == newer["received_at"]
    assert agent["first_reported_at"] == older["received_at"]
    assert agent["message_count"] == 2


def test_status_preserved_when_newer_message_has_no_status(aws, ctx):
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    with_status = envelope(ctx["account_id"], ctx["key_id"], data={"status": "running", "project": "P"}, at=t0)
    plain = envelope(ctx["account_id"], ctx["key_id"], message="heartbeat", at=t0 + timedelta(minutes=1))
    processor.handler(sqs_event([record(with_status), record(plain)]), None)
    [agent] = agents_items(ctx["account_id"])
    assert agent["latest_message"] == "heartbeat"
    assert agent["latest_status"] == "running"
    assert agent["latest_project"] == "P"
    assert "latest_data_json" not in agent


def test_older_status_after_newer_status_does_not_win(aws, ctx):
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    a = envelope(ctx["account_id"], ctx["key_id"], data={"status": "old"}, at=t0)
    b = envelope(ctx["account_id"], ctx["key_id"], data={"status": "new"}, at=t0 + timedelta(minutes=2))
    c = envelope(ctx["account_id"], ctx["key_id"], message="plain", at=t0 + timedelta(minutes=3))
    processor.handler(sqs_event([record(c), record(b), record(a)]), None)
    [agent] = agents_items(ctx["account_id"])
    assert agent["latest_status"] == "new"
    assert agent["latest_message"] == "plain"


def test_out_of_order_status_newer_than_stored_status(aws, ctx):
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    a = envelope(ctx["account_id"], ctx["key_id"], data={"status": "first"}, at=t0)
    b = envelope(ctx["account_id"], ctx["key_id"], data={"status": "second"}, at=t0 + timedelta(minutes=1))
    c = envelope(ctx["account_id"], ctx["key_id"], message="plain", at=t0 + timedelta(minutes=2))
    processor.handler(sqs_event([record(a), record(c), record(b)]), None)
    [agent] = agents_items(ctx["account_id"])
    assert agent["latest_status"] == "second"


def test_top_level_status(aws, ctx):
    env = envelope(ctx["account_id"], ctx["key_id"], status="running", data={"key": "value"})
    processor.handler(sqs_event([record(env)]), None)
    [msg] = message_items(ctx["account_id"])
    assert msg["status"] == "running"
    assert json.loads(msg["data_json"]) == {"key": "value"}
    [agent] = agents_items(ctx["account_id"])
    assert agent["latest_status"] == "running"


def test_top_level_status_without_data(aws, ctx):
    processor.handler(sqs_event([record(envelope(ctx["account_id"], ctx["key_id"], status="idle"))]), None)
    assert message_items(ctx["account_id"])[0]["status"] == "idle"
    assert agents_items(ctx["account_id"])[0]["latest_status"] == "idle"


def test_top_level_status_wins_over_data_status(aws, ctx):
    env = envelope(ctx["account_id"], ctx["key_id"], status="top", data={"status": "nested"})
    processor.handler(sqs_event([record(env)]), None)
    assert message_items(ctx["account_id"])[0]["status"] == "top"


def test_data_status_still_supported(aws, ctx):
    processor.handler(sqs_event([record(envelope(ctx["account_id"], ctx["key_id"], data={"status": "legacy"}))]), None)
    assert message_items(ctx["account_id"])[0]["status"] == "legacy"


def test_partial_batch_failure(aws, ctx):
    good = envelope(ctx["account_id"], ctx["key_id"], message="good")
    flaky = envelope(ctx["account_id"], ctx["key_id"], agent="Flaky", message="flaky")
    import processor.store as store

    real = store._transact

    def failing(items):
        if any("Flaky" in json.dumps(i) for i in items):
            raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "x"}}, "Tx")
        return real(items)

    with mock.patch.object(store, "_transact", side_effect=failing):
        result = processor.handler(sqs_event([record(good, "ok-1"), record(flaky, "bad-1")]), None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "bad-1"}]}
    # Redelivery succeeds and does not duplicate the good message.
    processor.handler(sqs_event([record(good, "ok-1"), record(flaky, "bad-1")]), None)
    assert len(message_items(ctx["account_id"])) == 2


def test_permanent_failures_go_to_dlq(aws, ctx):
    bad_json = {"messageId": "m1", "body": "not json"}
    bad_schema = record({**envelope(ctx["account_id"], ctx["key_id"]), "schema_version": 99}, "m2")
    foreign_key = record(envelope(ctx["account_id"], "zzzzzzzzzzzzzzzzzzzz"), "m3")
    missing_account = record(envelope("acct_" + "f" * 32, ctx["key_id"]), "m4")
    bad_status = record({**envelope(ctx["account_id"], ctx["key_id"]), "status": 7}, "m5")
    result = processor.handler(sqs_event([bad_json, bad_schema, foreign_key, missing_account, bad_status]), None)
    assert result == {"batchItemFailures": []}
    dlq = aws["sqs"].receive_message(QueueUrl=aws["dlq_url"], MaxNumberOfMessages=10, MessageAttributeNames=["All"])
    assert len(dlq["Messages"]) == 5
    assert all("failure_reason" in m["MessageAttributes"] for m in dlq["Messages"])


def test_permanent_failure_retried_when_dlq_unavailable(aws, ctx, monkeypatch):
    monkeypatch.setenv("DLQ_URL", "")
    result = processor.handler(sqs_event([{"messageId": "m1", "body": "nope"}]), None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "m1"}]}


def test_key_from_other_account_rejected(aws, ctx):
    other = make_account("other", "o@example.com")
    other_key = make_key(other["account_id"])
    forged = envelope(ctx["account_id"], other_key["key_id"])
    processor.handler(sqs_event([record(forged)]), None)
    assert message_items(ctx["account_id"]) == []


def test_agent_limit(aws, ctx, monkeypatch):
    monkeypatch.setenv("DEFAULT_MAX_AGENTS", "2")
    recs = [record(envelope(ctx["account_id"], ctx["key_id"], agent=f"A{i}")) for i in range(3)]
    result = processor.handler(sqs_event(recs), None)
    assert result == {"batchItemFailures": []}
    assert len(agents_items(ctx["account_id"])) == 2
    # Existing agents keep reporting.
    processor.handler(sqs_event([record(envelope(ctx["account_id"], ctx["key_id"], agent="A0"))]), None)
    assert len(message_items(ctx["account_id"])) == 3


def test_revocation_policy_accepted_messages_still_processed(aws, ctx):
    from api_keys.service import revoke_key

    ingestion.handler(report_event({"agent": "A", "message": "before revoke"}, ctx["api_key"]), None)
    revoke_key(ctx["account_id"], ctx["key_id"], "t")
    processor.handler(sqs_event(drain_queue(aws)), None)
    assert len(message_items(ctx["account_id"])) == 1


def test_message_item_fields(aws, ctx):
    env = envelope(ctx["account_id"], ctx["key_id"], message="Hello World", data={"project": "P", "n": 1.5})
    processor.handler(sqs_event([record(env)]), None)
    [item] = message_items(ctx["account_id"])
    assert item["agent_id"] == agent_id_for("LAI-15")
    assert item["agent_key"] == f"{ctx['account_id']}#{item['agent_id']}"
    assert item["message_lc"] == "hello world"
    assert json.loads(item["data_json"]) == {"project": "P", "n": 1.5}
    assert item["project"] == "P"
    assert item["processed_at"] and item["received_at"] == env["received_at"]


def test_retention_ttl(aws, ctx, monkeypatch):
    monkeypatch.setenv("MESSAGE_RETENTION_DAYS", "30")
    processor.handler(sqs_event([record(envelope(ctx["account_id"], ctx["key_id"]))]), None)
    assert "expires_at" in message_items(ctx["account_id"])[0]


def test_usage_counter(aws, ctx):
    recs = [record(envelope(ctx["account_id"], ctx["key_id"], message=str(i))) for i in range(3)]
    processor.handler(sqs_event(recs), None)
    processor.handler(sqs_event(recs), None)  # duplicates are not counted
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    usage = (
        boto3.resource("dynamodb")
        .Table("pml-accounts")
        .get_item(Key={"pk": f"USAGE#{ctx['account_id']}#{day}"})["Item"]
    )
    assert usage["processed"] == 3
