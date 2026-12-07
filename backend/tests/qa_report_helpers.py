"""Helpers for automated QA report tests (ingestion, processor, dashboard routes)."""

from __future__ import annotations

import json
from typing import Any

from backend_helpers import body, dash, make_account, make_key, sqs_event


def setup_tenant(sub: str = "user-a", email: str = "a@example.com", **key_extra: Any) -> dict[str, Any]:
    acct = make_account(sub, email)
    status, data = dash("POST /v1/projects", sub, body={"name": f"Project of {sub}"})
    assert status == 201, data
    project_id = data["data"]["project_id"]
    scoped = make_key(acct["account_id"], "scoped", project_id=project_id)
    unscoped = make_key(acct["account_id"], "unscoped")
    return {
        "sub": sub,
        "account_id": acct["account_id"],
        "project_id": project_id,
        "key": scoped["api_key"],
        "key_id": scoped["key_id"],
        "unscoped_key": unscoped["api_key"],
        "unscoped_key_id": unscoped["key_id"],
    }


def qa_event(route: str, payload: Any, api_key: str | None, headers: dict | None = None) -> dict[str, Any]:
    hdrs = {"content-type": "application/json"}
    if api_key is not None:
        hdrs["x-api-key"] = api_key
    hdrs.update(headers or {})
    path = route.split(" ", 1)[1]
    return {
        "version": "2.0",
        "routeKey": route,
        "rawPath": path,
        "headers": hdrs,
        "requestContext": {"requestId": "req-qa", "http": {"method": "POST", "path": path}},
        "body": payload if isinstance(payload, str) else json.dumps(payload),
        "isBase64Encoded": False,
    }


def submit(api_key: str | None, payload: Any, headers: dict | None = None) -> tuple[int, dict[str, Any], dict]:
    from qa import ingest

    resp = ingest.handler(qa_event("POST /v1/qa/reports", payload, api_key, headers), None)
    return resp["statusCode"], body(resp), resp["headers"]


def request_upload(api_key: str, payload: Any | None = None) -> tuple[int, dict[str, Any]]:
    from qa import ingest

    resp = ingest.handler(qa_event("POST /v1/qa/reports/uploads", payload or {}, api_key), None)
    return resp["statusCode"], body(resp)


def drain_qa(aws: dict[str, Any], queue: str = "qa_queue_url") -> list[dict[str, Any]]:
    records = []
    for _ in range(20):
        resp = aws["sqs"].receive_message(QueueUrl=aws[queue], MaxNumberOfMessages=10, MessageAttributeNames=["All"])
        msgs = resp.get("Messages", [])
        if not msgs:
            break
        for m in msgs:
            records.append(
                {
                    "messageId": m["MessageId"],
                    "receiptHandle": m["ReceiptHandle"],
                    "body": m["Body"],
                    "messageAttributes": m.get("MessageAttributes", {}),
                }
            )
            aws["sqs"].delete_message(QueueUrl=aws[queue], ReceiptHandle=m["ReceiptHandle"])
    return records


def process_qa(aws: dict[str, Any], records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from qa import processor

    records = drain_qa(aws) if records is None else records
    return processor.handler(sqs_event(records), None)


def report(suite: str = "unit", results: list[dict[str, Any]] | None = None, **extra: Any) -> dict[str, Any]:
    if results is None:
        results = [
            {"name": "test_a", "classname": "pkg.mod", "status": "passed", "duration_ms": 12},
            {"name": "test_b", "status": "failed", "message": "assert False"},
            {"name": "test_c", "status": "skipped"},
        ]
    return {"schema_version": "1", "suite": suite, "results": results, **extra}
