import base64
import json
from unittest import mock

import boto3
import pytest
from botocore.exceptions import ClientError

from api_keys.service import revoke_key
from backend_helpers import body, make_account, make_key, report_event
from ingestion import handler as ingestion


def queued(aws):
    resp = aws["sqs"].receive_message(QueueUrl=aws["queue_url"], MaxNumberOfMessages=10)
    return [json.loads(m["Body"]) for m in resp.get("Messages", [])]


@pytest.fixture
def key(aws):
    acct = make_account()
    created = make_key(acct["account_id"], "LAI Orchestrator")
    return {"account_id": acct["account_id"], "key_id": created["key_id"], "api_key": created["api_key"]}


def test_minimal_report_accepted(aws, key):
    resp = ingestion.handler(report_event({"agent": "LAI-15", "message": "Agent started"}, key["api_key"]), None)
    assert resp["statusCode"] == 202
    data = body(resp)
    assert data["success"] is True and data["status"] == "accepted" and data["message_id"]
    [msg] = queued(aws)
    assert msg["message_id"] == data["message_id"]
    assert msg["account_id"] == key["account_id"]
    assert msg["api_key_id"] == key["key_id"]
    assert msg["agent"] == "LAI-15" and msg["message"] == "Agent started" and msg["data"] is None
    assert msg["received_at"].endswith("Z")


def test_report_with_data_and_no_raw_key_in_queue(aws, key):
    payload = {
        "agent": "LAI-15",
        "message": "Platforming QA completed",
        "data": {"project": "Learning Adventure Island", "steps": 107, "nested": {"list": [1, None, True]}},
    }
    resp = ingestion.handler(report_event(payload, key["api_key"]), None)
    assert resp["statusCode"] == 202
    raw = aws["sqs"].receive_message(QueueUrl=aws["queue_url"])["Messages"][0]["Body"]
    assert key["api_key"] not in raw
    assert json.loads(raw)["data"] == payload["data"]


def test_top_level_status_in_envelope(aws, key):
    payload = {"agent": "LAI-15", "message": "Agent started", "status": "running", "data": {"key": "value"}}
    assert ingestion.handler(report_event(payload, key["api_key"]), None)["statusCode"] == 202
    env = json.loads(aws["sqs"].receive_message(QueueUrl=aws["queue_url"])["Messages"][0]["Body"])
    assert env["status"] == "running" and env["data"] == {"key": "value"}


def test_status_absent_from_envelope_when_not_sent(aws, key):
    ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"]), None)
    env = json.loads(aws["sqs"].receive_message(QueueUrl=aws["queue_url"])["Messages"][0]["Body"])
    assert "status" not in env


def test_client_supplied_account_is_rejected(aws, key):
    resp = ingestion.handler(
        report_event({"agent": "a", "message": "m", "account_id": "acct_" + "0" * 32}, key["api_key"]), None
    )
    assert resp["statusCode"] == 422
    assert queued(aws) == []


@pytest.mark.parametrize(
    "api_key,code",
    [
        (None, "missing_api_key"),
        ("", "missing_api_key"),
        ("not-a-key", "invalid_api_key"),
        ("pml_live_aaaaaaaaaaaaaaaaaaaa_" + "A" * 43, "invalid_api_key"),
    ],
)
def test_invalid_credentials(aws, key, api_key, code):
    resp = ingestion.handler(report_event({"agent": "a", "message": "m"}, api_key), None)
    assert resp["statusCode"] == 401
    assert body(resp)["error"]["code"] == code
    assert queued(aws) == []


def test_revoked_key_cannot_submit(aws, key):
    assert ingestion.handler(report_event({"agent": "a", "message": "1"}, key["api_key"]), None)["statusCode"] == 202
    revoke_key(key["account_id"], key["key_id"], "t")
    resp = ingestion.handler(report_event({"agent": "a", "message": "2"}, key["api_key"]), None)
    assert resp["statusCode"] == 401
    assert body(resp)["error"]["code"] == "api_key_revoked"
    assert len(queued(aws)) == 1


def test_malformed_json(aws, key):
    resp = ingestion.handler(report_event("{bad", key["api_key"]), None)
    assert resp["statusCode"] == 400
    assert body(resp)["error"]["code"] == "invalid_json"


def test_auth_checked_before_validation(aws):
    resp = ingestion.handler(report_event("{bad", "nope"), None)
    assert resp["statusCode"] == 401


def test_oversized_request(aws, key):
    payload = {"agent": "a", "message": "m", "data": {"blob": "x" * 40000}}
    resp = ingestion.handler(report_event(payload, key["api_key"]), None)
    assert resp["statusCode"] == 413


def test_oversized_base64_request(aws, key):
    raw = base64.b64encode(json.dumps({"agent": "a", "message": "x" * 50000}).encode()).decode()
    event = report_event("", key["api_key"])
    event.update(body=raw, isBase64Encoded=True)
    assert ingestion.handler(event, None)["statusCode"] == 413


def test_base64_body(aws, key):
    event = report_event("", key["api_key"])
    event.update(body=base64.b64encode(b'{"agent":"a","message":"m"}').decode(), isBase64Encoded=True)
    assert ingestion.handler(event, None)["statusCode"] == 202


def test_wrong_content_type(aws, key):
    resp = ingestion.handler(
        report_event({"agent": "a", "message": "m"}, key["api_key"], {"content-type": "text/plain"}), None
    )
    assert resp["statusCode"] == 415


def test_validation_errors_are_422(aws, key):
    resp = ingestion.handler(report_event({"agent": "", "message": ""}, key["api_key"]), None)
    assert resp["statusCode"] == 422
    fields = {d["field"] for d in body(resp)["error"]["details"]}
    assert {"agent", "message"} <= fields


def test_rate_limit(aws, key, monkeypatch):
    monkeypatch.setenv("DEFAULT_RATE_LIMIT_PER_MINUTE", "3")
    codes = [
        ingestion.handler(report_event({"agent": "a", "message": str(i)}, key["api_key"]), None)["statusCode"]
        for i in range(5)
    ]
    assert codes[:3] == [202, 202, 202]
    assert codes[3:] == [429, 429]
    resp = ingestion.handler(report_event({"agent": "a", "message": "x"}, key["api_key"]), None)
    assert "Retry-After" in resp["headers"]
    assert body(resp)["error"]["code"] == "rate_limited"


def test_daily_quota(aws, key, monkeypatch):
    monkeypatch.setenv("DEFAULT_DAILY_MESSAGE_QUOTA", "2")
    codes = [
        ingestion.handler(report_event({"agent": "a", "message": str(i)}, key["api_key"]), None)["statusCode"]
        for i in range(3)
    ]
    assert codes == [202, 202, 429]


def test_per_account_limit_override(aws, key):
    boto3.resource("dynamodb").Table("pml-accounts").update_item(
        Key={"pk": f"ACCOUNT#{key['account_id']}"},
        UpdateExpression="SET usage_limits = :l",
        ExpressionAttributeValues={":l": {"rate_limit_per_minute": 1}},
    )
    assert ingestion.handler(report_event({"agent": "a", "message": "1"}, key["api_key"]), None)["statusCode"] == 202
    assert ingestion.handler(report_event({"agent": "a", "message": "2"}, key["api_key"]), None)["statusCode"] == 429


def test_suspended_account(aws, key):
    boto3.resource("dynamodb").Table("pml-accounts").update_item(
        Key={"pk": f"ACCOUNT#{key['account_id']}"},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "suspended"},
    )
    resp = ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"]), None)
    assert resp["statusCode"] == 403


def test_idempotency_key(aws, key):
    headers = {"idempotency-key": "run-42-step-1"}
    r1 = ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"], headers), None)
    r2 = ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"], headers), None)
    assert r1["statusCode"] == r2["statusCode"] == 202
    assert body(r1)["message_id"] == body(r2)["message_id"]
    assert body(r2)["duplicate"] is True
    assert len(queued(aws)) == 1


def test_idempotency_key_released_on_failure(aws, key):
    headers = {"idempotency-key": "retry-me"}
    error = ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "x"}}, "SendMessage")
    with mock.patch.object(ingestion.db.sqs_client(), "send_message", side_effect=error):
        r1 = ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"], headers), None)
    assert r1["statusCode"] == 503
    assert "Retry-After" in r1["headers"]
    r2 = ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"], headers), None)
    assert r2["statusCode"] == 202 and "duplicate" not in body(r2)


def test_invalid_idempotency_key(aws, key):
    resp = ingestion.handler(
        report_event({"agent": "a", "message": "m"}, key["api_key"], {"idempotency-key": "x" * 200}), None
    )
    assert resp["statusCode"] == 400


def test_unexpected_error_is_safe(aws, key):
    with mock.patch.object(ingestion, "validate_report", side_effect=RuntimeError(key["api_key"])):
        resp = ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"]), None)
    assert resp["statusCode"] == 500
    assert key["api_key"] not in resp["body"]


def test_raw_key_never_logged(aws, key, capsys):
    ingestion.handler(report_event({"agent": "a", "message": "m"}, key["api_key"]), None)
    ingestion.handler(report_event("{bad", key["api_key"]), None)
    assert key["api_key"] not in capsys.readouterr().out
