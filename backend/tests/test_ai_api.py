"""v0.5.2 AI foundation: the AI API Lambda (ai_api/handler.py) and the AI request worker (ai_api/worker.py).

No test here (or code path under test) may call an AI provider: Bedrock/OpenAI clients, Secrets Manager reads and
outbound HTTP are trapped and fail the test if touched.
"""

from __future__ import annotations

import http.client
import json
import urllib.request

import boto3
import pytest

from ai_api import handler as ai_handler
from ai_api import worker as ai_worker
from ai_api.config import get_ai_settings, usage_partition
from backend_helpers import api_event, body, dash, make_account, sqs_event
from shared import db

FORBIDDEN_SERVICES = {"bedrock", "bedrock-runtime", "bedrock-agent", "bedrock-agent-runtime", "secretsmanager"}


@pytest.fixture
def no_provider_calls(monkeypatch):
    """Fail loudly if anything tries to reach an AI provider, read a secret or open an HTTP connection."""
    calls: list[str] = []
    real_client = boto3.client
    real_session_client = boto3.session.Session.client

    def guard(service, *args, **kwargs):
        if service in FORBIDDEN_SERVICES:
            calls.append(service)
            raise AssertionError(f"provider/secret client created: {service}")

    def client(service_name, *args, **kwargs):
        guard(service_name)
        return real_client(service_name, *args, **kwargs)

    def session_client(self, service_name, *args, **kwargs):
        guard(service_name)
        return real_session_client(self, service_name, *args, **kwargs)

    def no_http(*args, **kwargs):
        calls.append("http")
        raise AssertionError("outbound HTTP attempted")

    monkeypatch.setattr(boto3, "client", client)
    monkeypatch.setattr(boto3.session.Session, "client", session_client)
    monkeypatch.setattr(http.client.HTTPConnection, "request", no_http)
    monkeypatch.setattr(urllib.request, "urlopen", no_http)
    db.reset_clients()
    yield calls
    db.reset_clients()


def call(route_key: str, sub: str | None = "user-a", **kw):
    resp = ai_handler.handler(api_event(route_key, sub, **kw), None)
    return resp, body(resp)


def envelope(account_id: str, **overrides):
    msg = {
        "version": 1,
        "account_id": account_id,
        "request_id": "req_0001",
        "kind": "pm.summary",
        "created_at": "2026-12-07T10:00:00.000Z",
    }
    msg.update(overrides)
    return msg


def record(msg, message_id: str = "m-1") -> dict:
    return {"messageId": message_id, "receiptHandle": "rh", "body": msg if isinstance(msg, str) else json.dumps(msg)}


def usage_items(account_id: str) -> list[dict]:
    from boto3.dynamodb.conditions import Key

    return db.platform_table().query(KeyConditionExpression=Key("pk").eq(usage_partition(account_id)))["Items"]


# ---------------------------------------------------------------- API: routes, auth, envelope


def test_health_is_data_free_and_versioned(aws, no_provider_calls):
    resp, data = call("GET /v1/ai/health", sub=None)
    assert resp["statusCode"] == 200
    assert data == {"success": True, "data": {"status": "ok", "service": "ai", "api_version": "v1", "release": "0.6.0"}}
    assert no_provider_calls == []


def test_status_requires_jwt_claims_like_core(aws):
    resp, data = call("GET /v1/ai/status", sub=None)
    core_status, core_body = dash("GET /v1/readiness", sub=None)
    assert resp["statusCode"] == 401 == core_status
    assert data["error"]["code"] == core_body["error"]["code"] == "unauthorized"
    assert data["request_id"] == "req-test"


@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"token_use": "id"}, "invalid_token"),
        ({"client_id": "someone-else"}, "invalid_token"),
        ({"exp": "1"}, "token_expired"),
    ],
)
def test_status_rechecks_claims(aws, overrides, code):
    make_account("user-a")
    resp, data = call("GET /v1/ai/status", claim_overrides=overrides)
    assert resp["statusCode"] == 401
    assert data["error"]["code"] == code


def test_unknown_route_is_404_in_standard_envelope(aws):
    for key in (
        "GET /v1/ai/secrets",
        "POST /v1/ai/status",
        "PATCH /v1/ai/settings",
        "GET /v1/ai/{proxy+}",
        "ANY /{proxy+}",
    ):
        resp, data = call(key)
        assert resp["statusCode"] == 404, key
        assert data == {
            "success": False,
            "error": {"code": "not_found", "message": "Unknown route."},
            "request_id": "req-test",
        }


def test_missing_route_key_is_404(aws):
    resp = ai_handler.handler({}, None)
    assert resp["statusCode"] == 404 and body(resp)["error"]["code"] == "not_found"


def test_route_table_is_explicit(aws):
    assert set(ai_handler.ROUTES) == {
        "GET /v1/ai/health",
        "GET /v1/ai/status",
        "GET /v1/ai/settings",
        "PUT /v1/ai/settings",
        "GET /v1/ai/providers",
        "GET /v1/ai/providers/{provider}/credentials",
        "PUT /v1/ai/providers/{provider}/credentials",
        "DELETE /v1/ai/providers/{provider}/credentials",
        "POST /v1/ai/providers/{provider}/test",
        "GET /v1/ai/routes",
        "PUT /v1/ai/routes",
        "GET /v1/ai/budgets",
        "PUT /v1/ai/budgets",
        "GET /v1/ai/usage",
        "GET /v1/ai/features",
        "POST /v1/ai/runs",
        "GET /v1/ai/runs",
        "GET /v1/ai/runs/{runId}",
        "GET /v1/ai/runs/{runId}/body",
        "GET /v1/ai/projects/{projectId}/knowledge",
        "POST /v1/ai/projects/{projectId}/knowledge",
        "GET /v1/ai/projects/{projectId}/knowledge/{docId}",
        "PUT /v1/ai/projects/{projectId}/knowledge/{docId}",
        "DELETE /v1/ai/projects/{projectId}/knowledge/{docId}",
        "GET /v1/ai/pm/report-schedule",
        "PUT /v1/ai/pm/report-schedule",
        # v0.6 PML03: Recommendation Center, operating policy, Command Center
        "GET /v1/ai/recommendations",
        "GET /v1/ai/recommendations/{recommendationId}",
        "POST /v1/ai/recommendations/{recommendationId}/approve",
        "POST /v1/ai/recommendations/{recommendationId}/reject",
        "POST /v1/ai/recommendations/{recommendationId}/apply",
        "POST /v1/ai/recommendations/{recommendationId}/dismiss",
        "POST /v1/ai/recommendations/{recommendationId}/expire",
        "GET /v1/ai/policy",
        "PUT /v1/ai/policy",
        "POST /v1/ai/command",
        "GET /v1/ai/conversations",
        "GET /v1/ai/conversations/{conversationId}",
        "DELETE /v1/ai/conversations/{conversationId}",
        # v0.7 PML05: AI Code Review Manager
        "GET /v1/ai/reviews",
        "POST /v1/ai/reviews",
        "GET /v1/ai/reviews/{reviewId}",
        "GET /v1/ai/reviews/{reviewId}/report",
        "GET /v1/ai/reviews/{reviewId}/verification",
        "GET /v1/ai/reviews/{reviewId}/findings/{findingId}/source",
        "POST /v1/ai/reviews/{reviewId}/findings/{findingId}/status",
        "POST /v1/ai/reviews/{reviewId}/findings/{findingId}/propose",
        "GET /v1/ai/review/dashboard",
        "GET /v1/ai/review/workflow-templates",
        "GET /v1/ai/projects/{projectId}/releases/{rcId}/readiness",
        "POST /v1/ai/projects/{projectId}/releases/{rcId}/readiness",
        # v0.7 PML04: AI QA Manager
        "GET /v1/ai/qa/settings",
        "PUT /v1/ai/qa/settings",
        "GET /v1/ai/qa/projects/{projectId}/dashboard",
    }
    assert all("ANY" not in key and "proxy+" not in key for key in ai_handler.ROUTES)
    assert ai_handler.ROUTES["GET /v1/ai/health"].authenticated is False
    assert all(route.authenticated for key, route in ai_handler.ROUTES.items() if key != "GET /v1/ai/health")


def test_status_defaults_disabled_and_not_configured(aws, monkeypatch, no_provider_calls):
    for name in ("PML_AI_ENABLED", "PML_AI_BEDROCK_ENABLED", "PML_AI_QUEUE_URL"):
        monkeypatch.delenv(name, raising=False)
    make_account("user-a")
    resp, data = call("GET /v1/ai/status")
    assert resp["statusCode"] == 200, data
    status = data["data"]
    assert status["ai_enabled"] is False
    assert status["processing_available"] is False
    assert status["providers"] == [] and status["provider_status"] == "not_configured"
    assert status["bedrock_enabled"] is False and status["queue_configured"] is False
    assert status["limits"]["paid_calls"] == "disabled" and "budget" in status["limits"]["budget_boundary"]
    assert status["usage"] == {"refused_requests": 0, "cost_usd": 0, "cost_kind": "estimated"}
    assert status["account_enabled"] is False and status["mode"] == "advisory"
    assert no_provider_calls == []


def test_status_reflects_flags_but_never_secrets_or_urls(aws, monkeypatch, no_provider_calls):
    queue = "https://sqs.us-west-1.amazonaws.com/123456789012/pjsmidnightlabs-ai-requests"
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    monkeypatch.setenv("PML_AI_BEDROCK_ENABLED", "true")
    monkeypatch.setenv("PML_AI_QUEUE_URL", queue)
    monkeypatch.setenv("PML_AI_SECRET_PREFIX", "pjsmidnightlabs/test/ai/")
    account = make_account("user-a")
    resp, data = call("GET /v1/ai/status")
    status = data["data"]
    assert status["ai_enabled"] is True and status["bedrock_enabled"] is True and status["queue_configured"] is True
    # Enabled is not the same as available: no provider ships in v0.5.2.
    assert status["processing_available"] is False and status["providers"] == []
    text = resp["body"].lower()
    for needle in (
        "arn:",
        "amazonaws",
        "123456789012",
        "https://",
        "secret",
        "pjsmidnightlabs/",
        account["account_id"],
    ):
        assert needle not in text, needle
    assert no_provider_calls == []


def test_status_is_tenant_isolated(aws, monkeypatch):
    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    a = make_account("user-a", "a@example.com")
    b = make_account("user-b", "b@example.com")
    for i in range(3):
        result = ai_worker.handler(sqs_event([record(envelope(b["account_id"], request_id=f"b{i}"))]), None)
        assert result == {"batchItemFailures": []}
    _, data_a = call("GET /v1/ai/status", sub="user-a")
    _, data_b = call("GET /v1/ai/status", sub="user-b")
    assert data_a["data"]["usage"]["refused_requests"] == 0
    assert data_b["data"]["usage"]["refused_requests"] == 3
    assert b["account_id"] not in json.dumps(data_a) and a["account_id"] not in json.dumps(data_b)


def test_status_without_account_does_not_provision(aws):
    from accounts.service import find_account_id_for_user

    resp, data = call("GET /v1/ai/status", sub="brand-new-user")
    assert resp["statusCode"] == 403 and data["error"]["code"] == "account_not_found"
    assert find_account_id_for_user("brand-new-user") is None


def test_suspended_account_is_forbidden(aws):
    account = make_account("user-a")
    db.accounts_table().update_item(
        Key={"pk": account["pk"]},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "suspended"},
    )
    resp, data = call("GET /v1/ai/status")
    assert resp["statusCode"] == 403 and data["error"]["code"] == "account_suspended"


def test_headers_and_correlation_id_match_core_api(aws):
    make_account("user-a")
    ai_ok, _ = call("GET /v1/ai/status")
    from dashboard import handler as dashboard

    core_ok = dashboard.handler(api_event("GET /v1/account", "user-a"), None)
    assert ai_ok["headers"] == core_ok["headers"]
    # CORS is answered by API Gateway (same policy for both APIs); neither Lambda sets its own CORS headers.
    assert not any(h.lower().startswith("access-control-") for h in ai_ok["headers"])
    ai_err = ai_handler.handler(api_event("GET /v1/ai/nope", "user-a"), None)
    core_err = dashboard.handler(api_event("GET /v1/nope", "user-a"), None)
    assert ai_err["headers"] == core_err["headers"]
    assert set(body(ai_err)) == set(body(core_err)) == {"success", "error", "request_id"}
    assert body(ai_err)["request_id"] == body(core_err)["request_id"] == "req-test"


def test_request_id_is_logged(aws, log_lines):
    make_account("user-a")
    call("GET /v1/ai/health", sub=None)
    lines = [json.loads(line) for line in log_lines]
    assert any(line.get("request_id") == "req-test" and line.get("route") == "GET /v1/ai/health" for line in lines)


def test_dependency_failure_is_503_without_details(aws, monkeypatch):
    from botocore.exceptions import ClientError

    make_account("user-a")

    def boom(*a, **k):
        raise ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "arn:aws:x"}}, "Query"
        )

    monkeypatch.setattr(ai_handler, "_refused_count", boom)
    resp, data = call("GET /v1/ai/status")
    assert resp["statusCode"] == 503 and data["error"]["code"] == "service_unavailable"
    assert "arn:" not in resp["body"]


def test_settings_secret_prefix_default_is_environment_scoped(monkeypatch):
    monkeypatch.delenv("PML_AI_SECRET_PREFIX", raising=False)
    monkeypatch.setenv("PML_ENVIRONMENT", "prod")
    assert get_ai_settings().secret_prefix == "pjsmidnightlabs/prod/ai/"
    assert get_ai_settings().configured_providers == ()


# ---------------------------------------------------------------- worker


def test_worker_refuses_when_disabled_and_acks(aws, monkeypatch, no_provider_calls, log_lines):
    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    account = make_account("user-a")
    msg = envelope(account["account_id"], payload={"prompt": "do something with pml_live_abc_secretvalue"})
    result = ai_worker.handler(sqs_event([record(msg)]), None)
    assert result == {"batchItemFailures": []}
    items = usage_items(account["account_id"])
    assert len(items) == 1
    item = items[0]
    assert item["event"] == "ai.request_refused" and item["reason"] == "ai_disabled"
    assert item["sk"] == "REFUSED#req_0001" and item["cost_usd"] == 0
    assert "payload" not in item and "prompt" not in json.dumps(item, default=str)
    out = "\n".join(log_lines)
    assert "ai request refused" in out and "do something" not in out and "secretvalue" not in out
    assert no_provider_calls == []


def test_worker_refuses_unsupported_kind_when_enabled(aws, monkeypatch, no_provider_calls):
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    monkeypatch.setenv("PML_AI_BEDROCK_ENABLED", "true")
    account = make_account("user-a")
    assert ai_worker.handler(sqs_event([record(envelope(account["account_id"]))]), None) == {"batchItemFailures": []}
    (item,) = usage_items(account["account_id"])
    assert item["reason"] == "unsupported_kind"
    assert no_provider_calls == []


def test_worker_redelivery_is_idempotent(aws, monkeypatch):
    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    account = make_account("user-a")
    msg = envelope(account["account_id"])
    for _ in range(3):
        assert ai_worker.handler(sqs_event([record(msg)]), None) == {"batchItemFailures": []}
    assert len(usage_items(account["account_id"])) == 1


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: "not json",
        lambda m: "",
        lambda m: json.dumps([m]),
        lambda m: {**m, "version": 2},
        lambda m: {**m, "version": "1"},
        lambda m: {**m, "version": True},
        lambda m: {k: v for k, v in m.items() if k != "account_id"},
        lambda m: {**m, "account_id": "ACCT#x#AIUSAGE"},
        lambda m: {**m, "request_id": ""},
        lambda m: {**m, "request_id": "a" * 200},
        lambda m: {**m, "kind": "Bad Kind"},
        lambda m: {**m, "created_at": "yesterday"},
        lambda m: {k: v for k, v in m.items() if k != "created_at"},
        lambda m: {**m, "payload": "text"},
        lambda m: {**m, "provider_key": "sk-123"},
        lambda m: {**m, "payload": {"x": "y" * (70 * 1024)}},
    ],
)
def test_worker_malformed_messages_go_to_batch_item_failures(aws, monkeypatch, mutate, no_provider_calls):
    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    account = make_account("user-a")
    msg = mutate(envelope(account["account_id"]))
    result = ai_worker.handler(sqs_event([record(msg, "bad-1")]), None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "bad-1"}]}
    assert usage_items(account["account_id"]) == []
    assert no_provider_calls == []


def test_worker_mixed_batch_only_fails_bad_records(aws, monkeypatch):
    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    account = make_account("user-a")
    good = record(envelope(account["account_id"]), "good")
    bad = record("{", "bad")
    result = ai_worker.handler(sqs_event([good, bad]), None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "bad"}]}


def test_worker_retries_transient_storage_failures(aws, monkeypatch):
    from botocore.exceptions import ClientError

    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    account = make_account("user-a")

    class Table:
        def put_item(self, **kwargs):
            raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "PutItem")

    monkeypatch.setattr(db, "platform_table", lambda: Table())
    result = ai_worker.handler(sqs_event([record(envelope(account["account_id"]), "t-1")]), None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "t-1"}]}


def test_worker_handles_empty_and_odd_events(aws):
    assert ai_worker.handler(None, None) == {"batchItemFailures": []}
    assert ai_worker.handler({"Records": []}, None) == {"batchItemFailures": []}
    odd = {"Records": [{"messageId": "x", "eventSource": "aws:s3", "body": "{}"}]}
    assert ai_worker.handler(odd, None) == {"batchItemFailures": [{"itemIdentifier": "x"}]}
