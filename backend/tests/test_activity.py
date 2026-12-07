"""Unified activity timeline and audit log: filters, pagination, dedupe and isolation."""

from __future__ import annotations

import base64
import json
from datetime import timedelta

import pytest

from accounts.service import find_account_id_for_user
from activity.service import record_activity, record_audit
from backend_helpers import dash
from shared.timeutil import now


@pytest.fixture
def account(aws):
    dash("GET /v1/account")
    dash("GET /v1/account", "user-b")
    return find_account_id_for_user("user-a")


def items(**query) -> list[dict]:
    status, body = dash("GET /v1/activity", query={k: str(v) for k, v in query.items()} or None)
    assert status == 200, body
    return body["data"]["items"]


def test_filters(account):
    base = now()
    record_activity(
        account,
        type="agent.message",
        title="Builder: compiled",
        agent_id="a1",
        agent_name="Builder",
        project_ids=["prj_1"],
        occurred_at=base - timedelta(days=3),
    )
    record_activity(
        account,
        type="github.push",
        title="dev pushed to main",
        repo_id=10,
        repo_name="acme/web",
        severity="info",
        occurred_at=base - timedelta(days=1),
    )
    record_activity(
        account, type="github.workflow_run.completed", title="CI failed", repo_id=10, severity="error", occurred_at=base
    )
    assert [e["title"] for e in items()] == ["CI failed", "dev pushed to main", "Builder: compiled"]
    assert [e["title"] for e in items(type="github")] == ["CI failed", "dev pushed to main"]
    assert [e["title"] for e in items(category="agent")] == ["Builder: compiled"]
    assert [e["title"] for e in items(severity="error")] == ["CI failed"]
    assert [e["title"] for e in items(repo_id=10)] == ["CI failed", "dev pushed to main"]
    assert [e["title"] for e in items(agent_id="a1")] == ["Builder: compiled"]
    assert [e["title"] for e in items(project_id="prj_1")] == ["Builder: compiled"]
    assert [e["title"] for e in items(q="COMPILED")] == ["Builder: compiled"]
    since = (base - timedelta(days=2)).strftime("%Y-%m-%d")
    assert len(items(**{"from": since})) == 2
    until = (base - timedelta(days=2)).strftime("%Y-%m-%d")
    assert [e["title"] for e in items(to=until)] == ["Builder: compiled"]


def test_invalid_filters(account):
    assert dash("GET /v1/activity", query={"severity": "catastrophic"})[0] == 400
    assert dash("GET /v1/activity", query={"from": "2026-12-05", "to": "2026-12-01"})[0] == 400
    assert dash("GET /v1/activity", query={"from": "yesterday"})[0] == 400
    assert dash("GET /v1/activity", query={"q": "x" * 500})[0] == 400
    assert dash("GET /v1/activity", query={"cursor": "garbage"})[0] == 400


def test_pagination(account):
    for i in range(7):
        record_activity(account, type="project.updated", title=f"E{i}")
    _, body = dash("GET /v1/activity", query={"limit": "3"})
    seen = [e["title"] for e in body["data"]["items"]]
    while body["pagination"]["next_cursor"]:
        _status, body = dash("GET /v1/activity", query={"limit": "3", "cursor": body["pagination"]["next_cursor"]})
        seen += [e["title"] for e in body["data"]["items"]]
    assert sorted(seen) == [f"E{i}" for i in range(7)] and len(seen) == 7


def test_cursor_cannot_reach_another_account(account):
    other = find_account_id_for_user("user-b")
    for i in range(3):
        record_activity(other, type="project.updated", title=f"secret {i}")
    _, body = dash("GET /v1/activity", "user-b", query={"limit": "1"})
    cursor = body["pagination"]["next_cursor"]
    assert cursor
    _, mine = dash("GET /v1/activity", query={"cursor": cursor})
    assert all("secret" not in e["title"] for e in mine["data"]["items"])
    assert items() == []


def test_dedupe_key(account):
    for _ in range(3):
        record_activity(account, type="agent.message", title="same", dedupe_key="msg:1")
    assert len(items()) == 1


def test_details_are_data_and_urls_are_https_only(account):
    record_activity(
        account,
        type="github.push",
        title="<img src=x onerror=alert(1)>",
        url="javascript:alert(1)",
        details={"html": "<script>x</script>"},
    )
    record_activity(account, type="github.push", title="ok", url="https://github.com/acme/web")
    events = {e["title"]: e for e in items()}
    assert events["<img src=x onerror=alert(1)>"]["url"] is None
    assert events["<img src=x onerror=alert(1)>"]["details"]["html"] == "<script>x</script>"
    assert events["ok"]["url"] == "https://github.com/acme/web"


def test_audit_log(account):
    record_audit(account, "user-a", "project.created", "project", "prj_x", {"name": "X"})
    status, body = dash("GET /v1/audit")
    assert status == 200
    assert body["data"]["items"][0]["action"] == "project.created"
    _, other = dash("GET /v1/audit", "user-b")
    assert other["data"]["items"] == []


def test_forged_cursor_kind_rejected(account):
    forged = base64.urlsafe_b64encode(json.dumps({"k": "aud", "v": "x"}).encode()).decode().rstrip("=")
    assert dash("GET /v1/activity", query={"cursor": forged})[0] == 400
