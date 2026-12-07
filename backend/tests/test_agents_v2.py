"""Enhanced Agent Manager: backward compatibility, context, heartbeats, status and connectivity."""

from __future__ import annotations

from datetime import timedelta

import pytest

from backend_helpers import dash, make_account, make_key, process_reports, send_report
from shared import db
from shared.agent_status import connectivity, effective_status, normalize_status
from shared.timeutil import now


@pytest.fixture
def key(aws):
    account = make_account("user-a")
    return make_key(account["account_id"])["api_key"]


def report(aws, key, payload):
    res = send_report(key, payload)
    assert res["http_status"] == 202, res
    process_reports(aws)
    return res


def agent(name: str = "Builder", sub: str = "user-a") -> dict:
    _, body = dash("GET /v1/agents", sub)
    return next(a for a in body["data"]["items"] if a["agent_name"] == name)


def messages(agent_id: str) -> list:
    _, body = dash("GET /v1/agents/{agentId}/messages", path_params={"agentId": agent_id})
    return body["data"]["items"]


def test_legacy_payload_still_works(aws, key):
    report(aws, key, {"agent": "Builder", "message": "Started", "data": {"status": "running", "step": 1}})
    a = agent()
    assert a["latest_message"] == "Started"
    assert a["latest_status"] == "running" and a["agent_status"] == "working"
    assert a["latest_data"] == {"status": "running", "step": 1}
    assert a["connectivity"] == "online" and a["effective_status"] == "working"
    assert a["git"] is None and a["host"] is None and a["project_id"] is None


def test_top_level_status_still_works(aws, key):
    report(aws, key, {"agent": "Builder", "message": "Done", "status": "Succeeded"})
    assert agent()["agent_status"] == "completed"


def test_full_context(aws, key):
    report(
        aws,
        key,
        {
            "agent": "Builder",
            "message": "Working on login",
            "status": "working",
            "assignment": "Implement login form",
            "session_id": "sess-42",
            "host": {"hostname": "build-01.local", "os": "Ubuntu 24.04"},
            "ai": {"provider": "anthropic", "model": "claude-x"},
            "git": {
                "repository": "https://github.com/Acme/Web.git",
                "branch": "refs/heads/feature/login",
                "commit_sha": "ABCDEF1",
                "pull_request": 1,
                "issue": "4",
            },
            "execution": {"started_at": "2026-12-01T10:00:00Z"},
            "metadata": {"ticket": "PML-1", "attempt": 2, "dry_run": False},
        },
    )
    a = agent()
    assert a["assignment"] == "Implement login form" and a["session_id"] == "sess-42"
    assert a["host"] == {"hostname": "build-01.local", "os": "Ubuntu 24.04"}
    assert a["ai"] == {"provider": "anthropic", "model": "claude-x"}
    assert a["git"] == {
        "repository": "Acme/Web",
        "branch": "feature/login",
        "commit_sha": "abcdef1",
        "pull_request": 1,
        "issue": 4,
    }
    assert a["execution"]["started_at"].startswith("2026-12-01T10:00:00")
    assert a["metadata"] == {"ticket": "PML-1", "attempt": 2, "dry_run": False}
    _, executions = dash("GET /v1/agents/{agentId}/executions", path_params={"agentId": a["agent_id"]})
    items = executions["data"]["items"]
    assert len(items) == 1 and items[0]["session_id"] == "sess-42"


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"git": {"repository": "not a repo"}}, "git.repository"),
        ({"git": {"branch": "bad..branch"}}, "git.branch"),
        ({"git": {"commit_sha": "xyz"}}, "git.commit_sha"),
        ({"git": {"pull_request": -1}}, "git.pull_request"),
        ({"git": {"unknown": 1}}, "git.unknown"),
        ({"host": {"hostname": "bad host!"}}, "host.hostname"),
        ({"project_id": "nope"}, "project_id"),
        ({"session_id": "a b"}, "session_id"),
        ({"execution": {"started_at": "yesterday"}}, "execution.started_at"),
        (
            {"execution": {"started_at": "2026-12-02T00:00:00Z", "completed_at": "2026-12-01T00:00:00Z"}},
            "execution.completed_at",
        ),
        ({"metadata": {"bad key!": 1}}, "metadata"),
        ({"metadata": {"nested": {"a": 1}}}, "metadata.nested"),
        ({"metadata": {f"k{i}": i for i in range(51)}}, "metadata"),
        ({"event": "explode"}, "event"),
    ],
)
def test_context_validation(aws, key, payload, field):
    res = send_report(key, {"agent": "Builder", "message": "m", **payload})
    assert res["http_status"] == 422, res
    fields = [d["field"] for d in res["error"]["details"]]
    assert any(f.startswith(field) for f in fields), fields


def test_heartbeat_updates_connectivity_without_message(aws, key):
    report(aws, key, {"agent": "Builder", "message": "Started", "status": "working"})
    a = agent()
    before = len(messages(a["agent_id"]))
    report(aws, key, {"agent": "Builder", "event": "heartbeat"})
    a2 = agent()
    assert a2["last_heartbeat_at"] is not None
    assert a2["latest_message"] == "Started"  # heartbeats do not replace the latest message
    assert len(messages(a["agent_id"])) == before
    assert a2["agent_status"] == "working"


def test_heartbeat_can_register_agent(aws, key):
    report(aws, key, {"agent": "Watcher", "event": "heartbeat", "status": "idle"})
    a = agent("Watcher")
    assert a["agent_status"] == "idle" and a["connectivity"] == "online"


def test_heartbeats_do_not_flood_activity(aws, key):
    report(aws, key, {"agent": "Builder", "message": "Started"})
    for _ in range(3):
        report(aws, key, {"agent": "Builder", "event": "heartbeat"})
    _, body = dash("GET /v1/activity")
    assert "agent.heartbeat" not in [e["type"] for e in body["data"]["items"]]


def test_reconnect_after_offline_is_recorded(aws, key):
    report(aws, key, {"agent": "Builder", "message": "Started", "status": "working"})
    a = agent()
    account_id = a and db.agents_table().scan()["Items"][0]["account_id"]
    old = (now() - timedelta(hours=2)).isoformat()
    db.agents_table().update_item(
        Key={"account_id": account_id, "agent_id": a["agent_id"]},
        UpdateExpression="SET last_reported_at = :o REMOVE last_heartbeat_at",
        ExpressionAttributeValues={":o": old},
    )
    stale = agent()
    assert stale["connectivity"] == "offline" and stale["effective_status"] == "offline"
    assert stale["agent_status"] == "working"  # reported status is kept separately
    report(aws, key, {"agent": "Builder", "event": "heartbeat"})
    _, body = dash("GET /v1/activity", query={"include_heartbeats": "true"})
    assert "agent.heartbeat" in [e["type"] for e in body["data"]["items"]]


def test_status_change_activity(aws, key):
    report(aws, key, {"agent": "Builder", "message": "a", "status": "working"})
    report(aws, key, {"agent": "Builder", "message": "b", "status": "blocked"})
    _, body = dash("GET /v1/activity")
    types = [e["type"] for e in body["data"]["items"]]
    assert "agent.registered" in types and "agent.status_changed" in types
    changed = next(e for e in body["data"]["items"] if e["type"] == "agent.status_changed")
    assert changed["severity"] == "warning"


def test_context_groups_are_replaced_as_units(aws, key):
    report(
        aws,
        key,
        {"agent": "Builder", "message": "a", "git": {"repository": "acme/web", "branch": "x", "pull_request": 3}},
    )
    report(aws, key, {"agent": "Builder", "message": "b", "git": {"repository": "acme/api"}})
    assert agent()["git"] == {"repository": "acme/api"}
    # Groups not sent are kept.
    report(aws, key, {"agent": "Builder", "message": "c", "host": {"hostname": "h1"}})
    report(aws, key, {"agent": "Builder", "message": "d"})
    a = agent()
    assert a["host"] == {"hostname": "h1"} and a["git"] == {"repository": "acme/api"}


def test_out_of_order_context_is_ignored(aws, key):
    from backend_helpers import drain, sqs_event
    from processor import handler as processor

    send_report(key, {"agent": "Builder", "message": "first", "git": {"branch": "one"}})
    send_report(key, {"agent": "Builder", "message": "second", "git": {"branch": "two"}})
    records = drain(aws)
    processor.handler(sqs_event(list(reversed(records))), None)
    assert agent()["git"] == {"branch": "two"}
    assert agent()["latest_message"] == "second"


def test_connectivity_thresholds_follow_preferences(aws, key):
    report(aws, key, {"agent": "Builder", "message": "a", "status": "working"})
    status, body = dash(
        "PATCH /v1/account", body={"preferences": {"heartbeat_warning_minutes": 1, "heartbeat_offline_minutes": 2}}
    )
    assert status == 200, body
    a = agent()
    account_id = db.agents_table().scan()["Items"][0]["account_id"]
    db.agents_table().update_item(
        Key={"account_id": account_id, "agent_id": a["agent_id"]},
        UpdateExpression="SET last_reported_at = :o",
        ExpressionAttributeValues={":o": (now() - timedelta(minutes=3)).isoformat()},
    )
    assert agent()["connectivity"] == "offline"
    status, body = dash("PATCH /v1/account", body={"preferences": {"heartbeat_offline_minutes": 0}})
    assert status == 422


def test_filter_agents_by_effective_status(aws, key):
    report(aws, key, {"agent": "A1", "message": "x", "status": "blocked"})
    report(aws, key, {"agent": "A2", "message": "x", "status": "idle"})
    _, body = dash("GET /v1/agents", query={"status": "blocked"})
    assert [a["agent_name"] for a in body["data"]["items"]] == ["A1"]


def test_cross_account_agent_access(aws, key):
    report(aws, key, {"agent": "Builder", "message": "x"})
    a = agent()
    for route in ("/correlation", "/executions", ""):
        status, _ = dash(f"GET /v1/agents/{{agentId}}{route}", "user-b", path_params={"agentId": a["agent_id"]})
        assert status == 404


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Running", "working"),
        ("in progress", "working"),
        ("done", "completed"),
        ("ERROR", "failed"),
        ("stuck", "blocked"),
        ("ready", "idle"),
        ("queued", "assigned"),
        ("qa", "testing"),
        ("in-review", "reviewing"),
        ("something odd", "unknown"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_status(raw, expected):
    assert normalize_status(raw) == expected


def test_connectivity_and_effective_status():
    t = now()
    assert connectivity(None) == "unknown"
    assert connectivity((t - timedelta(minutes=1)).isoformat(), at=t) == "online"
    assert connectivity((t - timedelta(minutes=10)).isoformat(), at=t) == "late"
    assert connectivity((t - timedelta(minutes=20)).isoformat(), at=t) == "offline"
    assert effective_status("working", "offline") == "offline"
    assert effective_status("completed", "offline") == "completed"
    assert effective_status(None, "online") == "online"
    assert effective_status(None, "unknown") == "unknown"
    assert effective_status("blocked", "late") == "blocked"
