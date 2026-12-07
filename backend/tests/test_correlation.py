"""Correlation and warnings: agents ↔ GitHub, project overview and the platform dashboard."""

from __future__ import annotations

from datetime import timedelta

import pytest
from test_github import INST, REPO, connect

from accounts.service import find_account_id_for_user
from backend_helpers import dash, make_key, process_github, process_reports, send_report
from shared import db
from shared.timeutil import now


@pytest.fixture
def ws(aws, github_app):
    github_app.add_installation(INST, "acme", codes=("code-a",))
    github_app.add_repo(INST, REPO, "acme/web")
    assert connect(github_app)[0] == 201
    assert dash("POST /v1/github/repositories", body={"repo_ids": [str(REPO)]})[0] == 202
    process_github(aws)
    account_id = find_account_id_for_user("user-a")
    return {"account_id": account_id, "key": make_key(account_id)["api_key"], "aws": aws}


def report(ws, **payload):
    res = send_report(ws["key"], {"agent": "Builder", "message": "update", **payload})
    assert res["http_status"] == 202, res
    process_reports(ws["aws"])


def correlation(name: str = "Builder") -> dict:
    _, agents = dash("GET /v1/agents")
    agent_id = next(a["agent_id"] for a in agents["data"]["items"] if a["agent_name"] == name)
    status, body = dash("GET /v1/agents/{agentId}/correlation", path_params={"agentId": agent_id})
    assert status == 200
    return body["data"]


def codes(data: dict) -> set[str]:
    return {w["code"] for w in data["correlation"]["warnings"]}


def test_branch_derives_pull_request_and_warnings(ws):
    report(ws, status="working", git={"repository": "acme/web", "branch": "feature/login"})
    data = correlation()
    c = data["correlation"]
    assert c["match"]["repository"] == "explicit"
    assert c["match"]["branch"] == "explicit"
    assert c["match"]["pull_request"] == "derived"
    assert c["pull_request"]["number"] == 1
    assert c["pull_request"]["checks"]["state"] == "failure"
    assert {"pr_checks_failing", "pr_merge_conflicts", "pr_awaiting_review"} <= codes(data)
    assert {r["run_id"] for r in c["workflow_runs"]} == {502}
    assert data["agent"]["agent_name"] == "Builder"


def test_explicit_pull_request_and_issue(ws):
    report(ws, status="working", git={"repository": "acme/web", "pull_request": 3, "issue": 4})
    c = correlation()["correlation"]
    assert c["match"]["pull_request"] == "explicit" and c["pull_request"]["draft"] is True
    assert c["match"]["issue"] == "explicit" and c["issue"]["title"] == "Login page crashes"
    report(ws, status="working", git={"repository": "acme/web", "pull_request": 99})
    c = correlation()["correlation"]
    assert c["match"]["pull_request"] == "not_found" and c["pull_request"] is None


def test_completed_without_push(ws):
    report(ws, status="completed", git={"repository": "acme/web", "branch": "feature/login", "commit_sha": "f" * 40})
    data = correlation()
    assert data["correlation"]["match"]["commit"] == "not_found"
    assert "completed_without_push" in codes(data)
    report(ws, status="completed", git={"repository": "acme/web", "branch": "feature/missing"})
    assert "completed_without_push" in codes(correlation())


def test_completed_with_pushed_commit_but_failing_checks(ws):
    report(ws, status="completed", git={"repository": "acme/web", "branch": "feature/login", "commit_sha": "b" * 40})
    data = correlation()
    assert data["correlation"]["match"]["commit"] == "explicit"
    assert "completed_without_push" not in codes(data)
    assert "status_inconsistent" in codes(data)


def test_completed_without_push_since_execution_start(ws):
    later = (now() + timedelta(minutes=1)).isoformat()
    report(
        ws,
        status="completed",
        git={"repository": "acme/web", "branch": "feature/login"},
        execution={"started_at": later},
    )
    assert "completed_without_push" in codes(correlation())


def test_repository_not_connected_and_insufficient_information(ws):
    report(ws, status="working", git={"repository": "someone/else"})
    data = correlation()
    assert data["correlation"]["match"]["repository"] == "not_connected"
    assert "repository_not_connected" in codes(data)
    report(ws, status="working", git={"branch": "x"})
    # Context groups are replaced as a unit: the repository is no longer reported.
    data = correlation()
    assert "insufficient_information" in codes(data)
    assert data["correlation"]["match"]["repository"] == "not_reported"


def test_blocked_failed_and_heartbeat_lost(ws):
    report(ws, status="blocked", assignment="Waiting for credentials")
    assert "agent_blocked" in codes(correlation())
    report(ws, status="failed")
    assert "agent_failed" in codes(correlation())
    report(ws, status="working")
    _, agents = dash("GET /v1/agents")
    agent_id = agents["data"]["items"][0]["agent_id"]
    db.agents_table().update_item(
        Key={"account_id": ws["account_id"], "agent_id": agent_id},
        UpdateExpression="SET last_reported_at = :o",
        ExpressionAttributeValues={":o": (now() - timedelta(hours=1)).isoformat()},
    )
    assert "heartbeat_lost" in codes(correlation())


def test_active_agent_on_merged_pull_request(ws):
    report(ws, status="working", git={"repository": "acme/web", "pull_request": 2})
    assert "status_inconsistent" in codes(correlation())


def test_no_inference_without_explicit_data(ws):
    # Agent says nothing about git: nothing is guessed from names or timing.
    report(ws, status="idle")
    data = correlation()
    c = data["correlation"]
    assert c["repository"] is None and c["pull_request"] is None
    assert set(c["match"].values()) == {"not_reported"}
    assert codes(data) == set()


def test_project_overview(ws):
    _, project = dash("POST /v1/projects", body={"name": "Web", "status": "active_development"})
    pid = project["data"]["project_id"]
    dash("PUT /v1/projects/{projectId}/repositories/{repoId}", path_params={"projectId": pid, "repoId": str(REPO)})
    report(ws, status="working", project_id=pid, git={"repository": "acme/web", "branch": "feature/login"})
    res = send_report(
        ws["key"],
        {
            "agent": "Explorer",
            "message": "m",
            "status": "working",
            "project_id": pid,
            "git": {"repository": "acme/web", "branch": "old/experiment"},
        },
    )
    assert res["http_status"] == 202
    process_reports(ws["aws"])
    status, body = dash("GET /v1/projects/{projectId}/overview", path_params={"projectId": pid})
    assert status == 200, body
    data = body["data"]
    assert sorted(a["agent_name"] for a in data["agents"]) == ["Builder", "Explorer"]
    assert {p["number"] for p in data["pull_requests"] if p["state"] == "open"} == {1, 3}
    warning_codes = {w["code"] for w in data["warnings"]}
    assert "branch_inactive" in warning_codes  # an agent works on old/experiment: 30 days without commits
    assert "pr_checks_failing" in warning_codes
    assert data["builds"]["failing"] >= 1
    # Project settings change the inactive-branch threshold.
    dash(
        "PATCH /v1/projects/{projectId}",
        path_params={"projectId": pid},
        body={"settings": {"branch_inactive_days": 60}},
    )
    _, body = dash("GET /v1/projects/{projectId}/overview", path_params={"projectId": pid})
    assert "branch_inactive" not in {w["code"] for w in body["data"]["warnings"]}


def test_platform_dashboard(ws):
    report(ws, status="blocked", git={"repository": "acme/web", "branch": "feature/login"})
    status, body = dash("GET /v1/overview")
    assert status == 200
    data = body["data"]
    t = data["totals"]
    assert t["connected_repositories"] == 1 and t["agents"] == 1 and t["agents_blocked"] == 1
    _, agents = dash("GET /v1/agents")
    assert agents["data"]["facets"]["effective_statuses"] == ["blocked"]
    assert t["open_pull_requests"] == 2
    assert t["builds_failing"] + t["builds_passing"] >= 1
    assert any(w["code"] == "agent_blocked" for w in data["attention"])
    # The agent-level and repository-level copies of a PR warning are merged (agent reference kept).
    failing = [w for w in data["attention"] if w["code"] == "pr_checks_failing"]
    assert len(failing) == 1 and failing[0].get("agent_id")
    assert data["options"]["repositories"][0]["full_name"] == "acme/web"
    _, filtered = dash("GET /v1/overview", query={"repo_id": "123"})
    assert filtered["data"]["totals"]["open_pull_requests"] == 0
    # Another account sees nothing.
    _, other = dash("GET /v1/overview", "user-b")
    assert other["data"]["totals"]["connected_repositories"] == 0 and other["data"]["attention"] == []


def test_dashboard_with_no_github(aws):
    status, body = dash("GET /v1/overview")
    assert status == 200
    assert body["data"]["totals"]["connected_repositories"] == 0
    assert body["data"]["builds"] == []
