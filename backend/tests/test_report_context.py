"""v0.5.1 structured report ``context`` object: validation, storage, tenant safety and backward compatibility."""

import json

import pytest

from backend_helpers import dash, drain_queue, process_reports, send_report
from shared.errors import ApiError
from shared.report_context import public_report_context, validate_report_context
from shared.validation import validate_report

ID26 = "0" * 26
FULL = {
    "host_id": f"hst_{ID26}",
    "agent_id": f"agp_{ID26}",
    "project_id": f"prj_{ID26}",
    "task_id": f"tsk_{ID26}",
    "job_id": f"job_{ID26}",
    "attempt": 2,
    "session_id": "run-2026-12-07",
    "repository": "https://github.com/demo-org/web.git",
    "branch": "refs/heads/feature/login",
    "commit_sha": "3F2A9C1",
    "pull_request": 42,
    "provider": "Claude",
    "model": "provider-model-1",
    "duration_seconds": 81.5,
    "resource_usage": {"cpu_seconds": 12.25, "max_memory_bytes": 104857600, "process_count": 3},
    "provider_costs": {"cost_usd": 0.42, "input_tokens": 1200, "output_tokens": 300},
}


class S:
    max_agent_name_length = 128
    max_message_length = 8192
    max_data_depth = 10


def test_full_context_is_normalised():
    issues: list = []
    out = validate_report_context(FULL, issues)
    assert issues == []
    assert out["repository"] == "demo-org/web" and out["branch"] == "feature/login"
    assert out["commit_sha"] == "3f2a9c1" and out["provider"] == "claude" and out["attempt"] == 2
    assert out["resource_usage"]["max_memory_bytes"] == 104857600
    assert public_report_context(out)["provider_costs"]["kind"] == "provider_reported"
    assert public_report_context(None) is None


@pytest.mark.parametrize(
    "ctx,field",
    [
        ({"host_id": "host-1"}, "context.host_id"),
        ({"agent_id": "agt_xyz"}, "context.agent_id"),
        ({"project_id": "prj_1"}, "context.project_id"),
        ({"task_id": "TASK-1"}, "context.task_id"),
        ({"job_id": "job_../../etc"}, "context.job_id"),
        ({"attempt": 0}, "context.attempt"),
        ({"attempt": True}, "context.attempt"),
        ({"attempt": 1001}, "context.attempt"),
        ({"session_id": "a b"}, "context.session_id"),
        ({"repository": "not a repo"}, "context.repository"),
        ({"branch": "../x"}, "context.branch"),
        ({"commit_sha": "xyz"}, "context.commit_sha"),
        ({"pull_request": -1}, "context.pull_request"),
        ({"provider": "a\nb"}, "context.provider"),
        ({"model": "m" * 129}, "context.model"),
        ({"duration_seconds": -1}, "context.duration_seconds"),
        ({"duration_seconds": "5"}, "context.duration_seconds"),
        ({"duration_seconds": float("nan")}, "context.duration_seconds"),
        ({"resource_usage": {"cpu_seconds": 1e30}}, "context.resource_usage.cpu_seconds"),
        ({"resource_usage": {"secret": 1}}, "context.resource_usage.secret"),
        ({"resource_usage": []}, "context.resource_usage"),
        ({"provider_costs": {"input_tokens": 1.5}}, "context.provider_costs.input_tokens"),
        ({"provider_costs": {"cost_usd": 10**9}}, "context.provider_costs.cost_usd"),
        ({"account_id": "acct_x"}, "context.account_id"),
        ({f"k{i}": 1 for i in range(40)}, "context"),
    ],
)
def test_invalid_context_is_rejected(ctx, field):
    with pytest.raises(ApiError) as exc:
        validate_report({"agent": "a", "message": "m", "context": ctx}, S())
    assert exc.value.status == 422
    assert any(d["field"].startswith(field) for d in exc.value.details), exc.value.details


def test_context_must_be_object():
    with pytest.raises(ApiError):
        validate_report({"agent": "a", "message": "m", "context": "x"}, S())


def test_overlapping_fields_promote_to_v02_context_and_conflicts_are_refused():
    report = validate_report({"agent": "a", "message": "m", "context": FULL}, S())
    assert report.context["project_id"] == FULL["project_id"] and report.context["session_id"] == FULL["session_id"]
    assert report.context["git"] == {
        "repository": "demo-org/web",
        "branch": "feature/login",
        "commit_sha": "3f2a9c1",
        "pull_request": 42,
    }
    assert report.context["ai"] == {"provider": "claude", "model": "provider-model-1"}
    # An explicit v0.2 git object wins (no merge); a conflicting project id is refused.
    explicit = validate_report({"agent": "a", "message": "m", "git": {"branch": "main"}, "context": FULL}, S())
    assert explicit.context["git"] == {"branch": "main"}
    with pytest.raises(ApiError):
        validate_report({"agent": "a", "message": "m", "project_id": f"prj_{'1' * 26}", "context": FULL}, S())


def test_old_payload_shapes_are_unchanged():
    r = validate_report({"agent": "LAI-15", "message": "Agent started", "status": "running", "data": {"k": 1}}, S())
    assert r.report_context == {} and r.context == {}


def test_old_payload_envelope_is_byte_compatible(aws, ctx_key):
    payload = {"agent": "LAI-15", "message": "Agent started", "status": "running", "data": {"k": "v"}}
    assert send_report(ctx_key["api_key"], payload)["http_status"] == 202
    [record] = drain_queue(aws)
    env = json.loads(record["body"])
    assert "report_context" not in env and "context" not in env
    assert set(env) == {
        "schema_version",
        "message_id",
        "account_id",
        "api_key_id",
        "received_at",
        "agent",
        "message",
        "data",
        "source",
        "status",
    }


@pytest.fixture
def ctx_key(aws):
    _status, created = dash("POST /v1/api-keys", body={"name": "ctx"})
    return created["data"]


def test_context_is_stored_and_returned(aws, ctx_key):
    res = send_report(ctx_key["api_key"], {"agent": "Builder", "message": "Opened PR", "context": FULL})
    assert res["http_status"] == 202
    assert process_reports(aws) == {"batchItemFailures": []}
    agent = dash("GET /v1/agents")[1]["data"]["items"][0]
    rc = agent["report_context"]
    assert rc["job_id"] == FULL["job_id"] and rc["host_id"] == FULL["host_id"] and rc["attempt"] == 2
    costs = {"cost_usd": 0.42, "input_tokens": 1200, "output_tokens": 300, "kind": "provider_reported"}
    assert rc["provider_costs"] == costs
    assert agent["git"]["pull_request"] == 42 and agent["ai"]["provider"] == "claude"
    status, messages = dash("GET /v1/agents/{agentId}/messages", path_params={"agentId": agent["agent_id"]})
    assert status == 200
    assert messages["data"]["items"][0]["report_context"]["task_id"] == FULL["task_id"]


def test_ids_are_labels_not_authorization(aws, ctx_key):
    """A project id from another account in the context never links the agent to that project."""
    _s, project = dash("POST /v1/projects", "user-b", body={"name": "B"})
    foreign = project["data"]["project_id"]
    ctx = {"project_id": foreign, "host_id": f"hst_{ID26}"}
    assert send_report(ctx_key["api_key"], {"agent": "Spy", "message": "x", "context": ctx})["http_status"] == 202
    process_reports(aws)
    status, got = dash("GET /v1/projects/{projectId}", "user-b", path_params={"projectId": foreign})
    assert status == 200 and got["data"]["agent_ids"] == []
    assert dash("GET /v1/agents", "user-b")[1]["data"]["items"] == []


def test_project_scoped_key_rejects_other_project_in_context(aws):
    _s, p1 = dash("POST /v1/projects", body={"name": "One"})
    _s, p2 = dash("POST /v1/projects", body={"name": "Two"})
    _s, key = dash("POST /v1/api-keys", body={"name": "k", "project_id": p1["data"]["project_id"]})
    api_key = key["data"]["api_key"]
    res = send_report(api_key, {"agent": "A", "message": "m", "context": {"project_id": p2["data"]["project_id"]}})
    assert res["http_status"] == 403 and res["error"]["code"] == "key_project_mismatch"
    ok = send_report(api_key, {"agent": "A", "message": "m", "context": {"project_id": p1["data"]["project_id"]}})
    assert ok["http_status"] == 202


def test_processor_drops_a_tampered_context_but_keeps_the_message(aws, ctx_key):
    from processor import handler as processor

    send_report(ctx_key["api_key"], {"agent": "A", "message": "m", "context": {"job_id": f"job_{ID26}"}})
    [record] = drain_queue(aws)
    env = json.loads(record["body"])
    env["report_context"] = {"job_id": "not-valid", "evil": True}
    result = processor.handler({"Records": [{"eventSource": "aws:sqs", **record, "body": json.dumps(env)}]}, None)
    assert result == {"batchItemFailures": []}
    agent = dash("GET /v1/agents")[1]["data"]["items"][0]
    assert agent["report_context"] is None and agent["latest_message"] == "m"
