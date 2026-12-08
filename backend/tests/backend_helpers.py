"""Shared helpers for backend tests (events, accounts, keys, queue draining)."""

from __future__ import annotations

import json
from typing import Any

from accounts.service import provision_account
from api_keys.service import create_key

CLIENT_ID = "test-client-id"
WEBHOOK_SECRET = "test-webhook-secret-0123456789abcdef"
ISSUER = "https://cognito-idp.us-west-1.amazonaws.com/us-west-1_TEST"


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


# ---------------------------------------------------------------- v0.2 helpers


def dash(route_key: str, sub: str = "user-a", **kw: Any) -> tuple[int, dict[str, Any]]:
    """Call the dashboard Lambda as a signed-in user; returns (status, body)."""
    from dashboard import handler as dashboard

    resp = dashboard.handler(api_event(route_key, sub, **kw), None)
    return resp["statusCode"], body(resp)


def drain(aws_ctx: dict[str, Any], queue: str = "queue_url") -> list[dict[str, Any]]:
    original = aws_ctx["queue_url"]
    aws_ctx["queue_url"] = aws_ctx[queue]
    try:
        return drain_queue(aws_ctx)
    finally:
        aws_ctx["queue_url"] = original


def process_reports(aws_ctx: dict[str, Any]) -> dict[str, Any]:
    from processor import handler as processor

    return processor.handler(sqs_event(drain(aws_ctx)), None)


def process_github(aws_ctx: dict[str, Any], rounds: int = 5) -> list[dict[str, Any]]:
    """Run the GitHub queue consumer until the queue is empty (jobs may enqueue jobs)."""
    from github import processor

    results = []
    for _ in range(rounds):
        records = drain(aws_ctx, "github_queue_url")
        if not records:
            break
        results.append(processor.handler(sqs_event(records), None))
    return results


def signed_webhook(
    event_name: str, payload: dict[str, Any], delivery: str, secret: str = WEBHOOK_SECRET, signature: str | None = None
) -> dict[str, Any]:
    import hashlib
    import hmac

    raw = json.dumps(payload)
    sig = signature or "sha256=" + hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return {
        "version": "2.0",
        "routeKey": "POST /v1/github/webhook",
        "rawPath": "/v1/github/webhook",
        "headers": {
            "content-type": "application/json",
            "x-github-event": event_name,
            "x-github-delivery": delivery,
            "x-hub-signature-256": sig,
        },
        "requestContext": {"requestId": "req-webhook", "http": {"method": "POST"}},
        "body": raw,
        "isBase64Encoded": False,
    }


def send_report(api_key: str, payload: dict[str, Any], headers: dict | None = None) -> dict[str, Any]:
    from ingestion import handler as ingestion

    resp = ingestion.handler(report_event(payload, api_key, headers), None)
    return {**body(resp), "http_status": resp["statusCode"]}


def serialize_moto(monkeypatch) -> None:
    """moto is not thread-safe (its request parsing and its backends share state). Make each whole AWS request
    atomic, as DynamoDB makes each request atomic, so threaded tests race only *between* requests."""
    import threading

    from moto.core.botocore_stubber import BotocoreStubber

    lock = threading.RLock()
    real_call = BotocoreStubber.__call__

    def locked(self, *args, **kwargs):
        with lock:
            return real_call(self, *args, **kwargs)

    monkeypatch.setattr(BotocoreStubber, "__call__", locked)
