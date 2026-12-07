from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

from accounts.service import provision_account
from api_keys.service import create_key
from shared import db
from shared.config import get_settings
from shared.schema import create_tables

CLIENT_ID = "test-client-id"
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TEST"


@pytest.fixture
def aws(monkeypatch) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("COGNITO_ISSUER", ISSUER)
    monkeypatch.setenv("PML_ENVIRONMENT", "test")
    monkeypatch.delenv("API_KEY_PEPPER", raising=False)
    with mock_aws():
        db.reset_clients()
        sqs = boto3.client("sqs", region_name="us-east-1")
        dlq_url = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events-dlq")["QueueUrl"]
        queue_url = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events")["QueueUrl"]
        monkeypatch.setenv("QUEUE_URL", queue_url)
        monkeypatch.setenv("DLQ_URL", dlq_url)
        create_tables(boto3.client("dynamodb", region_name="us-east-1"), get_settings())
        yield {"sqs": sqs, "queue_url": queue_url, "dlq_url": dlq_url}
        db.reset_clients()


def claims(subject: str, **overrides: Any) -> dict[str, Any]:
    base = {
        "sub": subject,
        "token_use": "access",
        "client_id": CLIENT_ID,
        "iss": ISSUER,
        "exp": "4102444800",
        "username": subject,
    }
    base.update(overrides)
    return base


def api_event(
    route_key: str,
    sub: str | None = None,
    *,
    path_params: dict | None = None,
    query: dict | None = None,
    body: Any = None,
    claim_overrides: dict | None = None,
) -> dict[str, Any]:
    method, path = route_key.split(" ", 1)
    ctx: dict[str, Any] = {"requestId": "req-test", "http": {"method": method, "path": path}}
    if sub is not None:
        ctx["authorizer"] = {"jwt": {"claims": claims(sub, **(claim_overrides or {})), "scopes": None}}
    event: dict[str, Any] = {
        "version": "2.0",
        "routeKey": route_key,
        "rawPath": path,
        "headers": {"content-type": "application/json"},
        "requestContext": ctx,
        "pathParameters": path_params,
        "queryStringParameters": query,
        "isBase64Encoded": False,
    }
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body)
    return event


def report_event(body: Any, api_key: str | None, headers: dict | None = None) -> dict[str, Any]:
    hdrs = {"content-type": "application/json"}
    if api_key is not None:
        hdrs["x-api-key"] = api_key
    hdrs.update(headers or {})
    return {
        "version": "2.0",
        "routeKey": "POST /v1/report",
        "rawPath": "/v1/report",
        "headers": hdrs,
        "requestContext": {"requestId": "req-report", "http": {"method": "POST"}},
        "body": body if isinstance(body, str) else json.dumps(body),
        "isBase64Encoded": False,
    }


def body(response: dict[str, Any]) -> dict[str, Any]:
    return json.loads(response["body"])


def make_account(sub: str = "user-a", email: str = "a@example.com") -> dict[str, Any]:
    return provision_account(sub, email=email)


def make_key(account_id: str, name: str = "Test key", **payload: Any) -> dict[str, Any]:
    return create_key(account_id, {"name": name, **payload}, "tester", 25)


def drain_queue(aws_ctx: dict[str, Any], max_batches: int = 20) -> list[dict[str, Any]]:
    """Receive all queued messages as Lambda SQS records."""
    records: list[dict[str, Any]] = []
    for _ in range(max_batches):
        resp = aws_ctx["sqs"].receive_message(
            QueueUrl=aws_ctx["queue_url"], MaxNumberOfMessages=10, MessageAttributeNames=["All"]
        )
        msgs = resp.get("Messages", [])
        if not msgs:
            break
        for m in msgs:
            records.append({"messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"]})
            aws_ctx["sqs"].delete_message(QueueUrl=aws_ctx["queue_url"], ReceiptHandle=m["ReceiptHandle"])
    return records


def sqs_event(records: list[dict[str, Any]]) -> dict[str, Any]:
    return {"Records": [{"eventSource": "aws:sqs", **r} for r in records]}
