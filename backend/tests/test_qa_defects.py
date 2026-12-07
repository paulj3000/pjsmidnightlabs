"""QA Manager defects: workflow policy, creation from executions, retests, GitHub correlation, issue drafts."""

from __future__ import annotations

import pytest

from backend_helpers import dash
from qa import common
from qa.keys import qa_partition
from shared import db

SHA = "a" * 40
FIX = "b" * 40
BASE = "/v1/qa/projects/{projectId}/defects"


def new_project(sub="user-a", name="QA project"):
    status, body = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, body
    return body["data"]["project_id"]


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def put(account, project, sk, **fields):
    db.platform_table().put_item(
        Item={"pk": qa_partition(account, project), "sk": sk, "account_id": account, "project_id": project, **fields}
    )


def seed_execution(sub, project, *, result="failed", finalized=True, commit=SHA, env="staging"):
    account = account_of(sub)
    run_id, case_id = common.new_id("run"), common.new_id("case")
    put(
        account,
        project,
        f"RUN#{run_id}",
        run_id=run_id,
        plan_id=common.new_id("plan"),
        status="completed",
        commit_sha=commit,
        repository="acme/web",
        environment=env,
        completed_at="2026-12-01T10:00:00.000Z",
    )
    put(
        account,
        project,
        f"EXEC#{run_id}#{case_id}",
        run_id=run_id,
        case_id=case_id,
        case_version=3,
        result=result,
        finalized=finalized,
        defect_ids=[],
        case_snapshot={
            "case_id": case_id,
            "version": 3,
            "title": "Login works",
            "priority": "high",
            "test_type": "manual",
            "steps": [
                {"index": 1, "instruction": "Open login page", "expected_result": "Form shown"},
                {"index": 2, "instruction": "Submit credentials", "expected_result": "Dashboard shown"},
            ],
        },
        steps=[
            {"index": 1, "result": "passed", "evidence_ids": []},
            {"index": 2, "result": result, "actual_result": "Error 500", "evidence_ids": []},
        ],
    )
    return run_id, case_id


def create(project, sub="user-a", **fields):
    payload = {"title": "Broken button", **fields}
    status, body = dash(f"POST {BASE}", sub, path_params={"projectId": project}, body=payload)
    assert status == 201, body
    return body["data"]


def patch(project, defect_id, sub="user-a", **payload):
    return dash(
        f"PATCH {BASE}/{{defectId}}", sub, path_params={"projectId": project, "defectId": defect_id}, body=payload
    )


def get(project, defect_id, sub="user-a"):
    return dash(f"GET {BASE}/{{defectId}}", sub, path_params={"projectId": project, "defectId": defect_id})


def retest(project, defect_id, run_id, case_id, sub="user-a"):
    return dash(
        f"POST {BASE}/{{defectId}}/retest",
        sub,
        path_params={"projectId": project, "defectId": defect_id},
        body={"run_id": run_id, "case_id": case_id, "note": "retested"},
    )


def move(project, defect, *statuses):
    for target in statuses:
        status, body = patch(project, defect["defect_id"], status=target)
        assert status == 200, (target, body)
    return body["data"]


# ---------------------------------------------------------------- creation


def test_create_assigns_sequential_keys_and_defaults(aws):
    project = new_project()
    first = create(project, severity="critical", tags=["ui"])
    second = create(project)
    assert first["key"] == "DEF-1" and second["key"] == "DEF-2"
    assert first["status"] == "open" and first["priority"] == "medium" and first["severity"] == "critical"
    assert first["pull_requests"] == [] and first["evidence_ids"] == [] and first["version"] == 1
    status, body = get(project, first["defect_id"])
    assert status == 200
    assert body["data"]["history"][0]["action"] == "created"
    assert "closed" not in body["data"]["allowed_transitions"]
    assert "verified" not in body["data"]["allowed_transitions"]


@pytest.mark.parametrize(
    "payload,field",
    [
        ({}, "title"),
        ({"title": "x" * 201}, "title"),
        ({"title": "ok", "severity": "huge"}, "severity"),
        ({"title": "ok", "status": "closed"}, "status"),
        ({"title": "ok", "affected_commit": "zzz"}, "affected_commit"),
        ({"title": "ok", "repository": "not a repo"}, "repository"),
        ({"title": "ok", "github_issue": "javascript:alert(1)"}, "github_issue"),
        ({"title": "ok", "pull_requests": ["https://evil.test/pull/1"]}, "pull_requests[0]"),
        ({"title": "ok", "duplicate_of": "def_" + "0" * 26}, "duplicate_of"),
        ({"title": "ok", "account_id": "acct_x"}, "account_id"),
    ],
)
def test_create_validation(aws, payload, field):
    project = new_project()
    status, body = dash(f"POST {BASE}", path_params={"projectId": project}, body=payload)
    assert status == 422, body
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_create_from_failed_execution_prefills_and_links(aws):
    project = new_project()
    run_id, case_id = seed_execution("user-a", project)
    defect = create(project, title=None, run_id=run_id, case_id=case_id)
    assert defect["title"] == "Login works failed"
    assert defect["case_id"] == case_id and defect["case_version"] == 3 and defect["run_id"] == run_id
    assert defect["environment"] == "staging" and defect["affected_commit"] == SHA
    assert defect["repository"] == "acme/web" and defect["priority"] == "high"
    assert "1. Open login page" in defect["reproduction_steps"]
    assert "Dashboard shown" in defect["expected_behavior"] and "Error 500" in defect["actual_behavior"]
    account = account_of()
    item = common.get_item(qa_partition(account, project), f"EXEC#{run_id}#{case_id}")
    assert item["defect_ids"] == [defect["defect_id"]]
    # filter by run/case
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"run_id": run_id})
    assert [d["defect_id"] for d in body["data"]["items"]] == [defect["defect_id"]]


@pytest.mark.parametrize("result,finalized", [("passed", True), ("skipped", True), ("failed", False)])
def test_create_from_execution_requires_finalized_failure(aws, result, finalized):
    project = new_project()
    run_id, case_id = seed_execution("user-a", project, result=result, finalized=finalized)
    status, body = dash(f"POST {BASE}", path_params={"projectId": project}, body={"run_id": run_id, "case_id": case_id})
    assert status == 422, body


def test_create_from_execution_in_other_project_rejected(aws):
    project, other = new_project(), new_project(name="Other")
    run_id, case_id = seed_execution("user-a", other)
    status, _ = dash(f"POST {BASE}", path_params={"projectId": project}, body={"run_id": run_id, "case_id": case_id})
    assert status == 422


# ---------------------------------------------------------------- workflow


def test_cannot_close_open_defect_under_policy(aws):
    project = new_project()
    defect = create(project)
    status, body = patch(project, defect["defect_id"], status="closed")
    assert status == 409 and body["error"]["code"] == "verification_required"
    status, body = patch(project, defect["defect_id"], status="verified")
    assert status == 409


def test_close_allowed_without_policy(aws):
    project = new_project()
    put(account_of(), project, "SETTINGS", require_verification_to_close=False, version=1)
    defect = create(project)
    status, body = get(project, defect["defect_id"])
    assert "closed" in body["data"]["allowed_transitions"]
    status, body = patch(project, defect["defect_id"], status="closed", note="won't fix")
    assert status == 200 and body["data"]["status"] == "closed" and body["data"]["closed_at"]


def test_full_lifecycle_requires_passing_retest(aws):
    project = new_project()
    defect = create(project)
    move(project, defect, "assigned", "in_development", "ready_for_retest", "retesting")
    status, body = patch(project, defect["defect_id"], status="verified")
    assert status == 409 and body["error"]["code"] == "retest_required"

    failed_run, failed_case = seed_execution("user-a", project, result="failed")
    status, body = retest(project, defect["defect_id"], failed_run, failed_case)
    assert status == 200
    data = body["data"]
    assert data["retest_result"] == "failed" and data["status"] == "retesting"  # never moved automatically
    assert "verified" not in data["allowed_transitions"]
    assert patch(project, defect["defect_id"], status="verified")[0] == 409

    passed_run, passed_case = seed_execution("user-a", project, result="passed")
    status, body = retest(project, defect["defect_id"], passed_run, passed_case)
    assert body["data"]["retest_result"] == "passed" and body["data"]["status"] == "retesting"
    assert "verified" in body["data"]["allowed_transitions"]
    data = move(project, defect, "verified", "closed")
    assert data["status"] == "closed" and data["closed_at"]
    assert data["allowed_transitions"] == ["reopened"]
    actions = [h["action"] for h in data["history"]]
    assert actions.count("status_changed") == 6 and actions.count("retest_recorded") == 2

    # Reopening clears the old retest, so it cannot verify a new fix.
    data = move(project, defect, "reopened")
    assert "retest_result" not in data and "closed_at" not in data


def test_retest_requires_retest_status_and_finalized_execution(aws):
    project = new_project()
    defect = create(project)
    run_id, case_id = seed_execution("user-a", project, result="passed")
    status, body = retest(project, defect["defect_id"], run_id, case_id)
    assert status == 409 and body["error"]["code"] == "invalid_state"
    move(project, defect, "assigned", "ready_for_retest")
    pending_run, pending_case = seed_execution("user-a", project, result="passed", finalized=False)
    assert retest(project, defect["defect_id"], pending_run, pending_case)[0] == 422


def test_invalid_transition_and_duplicate_rules(aws):
    project = new_project()
    original = create(project, title="Original")
    defect = create(project)
    status, body = patch(project, defect["defect_id"], status="retesting")
    assert status == 409 and body["error"]["code"] == "invalid_transition"
    status, body = patch(project, defect["defect_id"], status="duplicate")
    assert status == 422 and body["error"]["details"][0]["field"] == "duplicate_of"
    status, body = patch(project, defect["defect_id"], duplicate_of=defect["defect_id"], status="duplicate")
    assert status == 422
    status, body = patch(project, defect["defect_id"], status="duplicate", duplicate_of=original["defect_id"])
    assert status == 200 and body["data"]["status"] == "duplicate"
    assert set(body["data"]["allowed_transitions"]) == {"reopened", "closed"}
    assert patch(project, defect["defect_id"], status="closed")[0] == 200


def test_optimistic_concurrency_and_field_history(aws):
    project = new_project()
    defect = create(project)
    status, body = patch(project, defect["defect_id"], description="More detail", expected_version=1)
    assert status == 200 and body["data"]["version"] == 2
    status, body = patch(project, defect["defect_id"], description="Stale", expected_version=1)
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, body = patch(project, defect["defect_id"], description=None)
    assert status == 200 and "description" not in body["data"]
    entries = [h for h in body["data"]["history"] if h["action"] == "updated"]
    assert entries and entries[-1]["fields"] == ["description"]
    status, body = patch(project, defect["defect_id"], run_id=common.new_id("run"))
    assert status == 422


def test_agent_assignee_indexed_for_agent_summary(aws):
    project = new_project()
    agent = "agt_" + "0123456789abcdef" * 2
    defect = create(project, assignee=agent)
    assert defect["assignee_type"] == "agent"
    status, body = dash("GET /v1/qa/agents/{agentId}", path_params={"agentId": agent})
    assert status == 200 and [d["defect_id"] for d in body["data"]["defects"]] == [defect["defect_id"]]
    assert dash("GET /v1/qa/agents/{agentId}", "user-b", path_params={"agentId": agent})[1]["data"]["defects"] == []
    status, body = patch(project, defect["defect_id"], assignee="dev@example.com")
    assert body["data"]["assignee_type"] == "developer"
    assert dash("GET /v1/qa/agents/{agentId}", path_params={"agentId": agent})[1]["data"]["defects"] == []
    assert dash("GET /v1/qa/agents/{agentId}", path_params={"agentId": "not-an-agent"})[0] == 404


def test_list_filters_and_sorting(aws):
    project = new_project()
    low = create(project, title="Low one", severity="low")
    crit = create(project, title="Crit one", severity="critical")
    mid = create(project, title="Mid one", severity="medium", assignee="Dana")
    move(project, mid, "deferred")
    q = {"sort": "severity"}
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query=q)
    assert [d["key"] for d in body["data"]["items"]] == [crit["key"], mid["key"], low["key"]]
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"open": "true", "sort": "key"})
    assert [d["key"] for d in body["data"]["items"]] == [low["key"], crit["key"]]
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"status": "deferred,open"})
    assert len(body["data"]["items"]) == 3
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"assignee": "dana"})
    assert [d["key"] for d in body["data"]["items"]] == [mid["key"]]
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"q": "crit"})
    assert [d["key"] for d in body["data"]["items"]] == [crit["key"]]
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"limit": "2", "sort": "key"})
    assert len(body["data"]["items"]) == 2 and body["pagination"]["next_cursor"]
    cursor = body["pagination"]["next_cursor"]
    _status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"cursor": cursor, "sort": "key"})
    assert [d["key"] for d in body["data"]["items"]] == [mid["key"]]
    assert dash(f"GET {BASE}", path_params={"projectId": project}, query={"status": "bogus"})[0] == 400
    assert dash(f"GET {BASE}", path_params={"projectId": project}, query={"sort": "bogus"})[0] == 400


def test_account_isolation(aws):
    project = new_project()
    defect = create(project)
    new_project("user-b", "B project")
    assert get(project, defect["defect_id"], sub="user-b")[0] == 404
    assert patch(project, defect["defect_id"], sub="user-b", title="hijack")[0] == 404
    assert dash(f"GET {BASE}", "user-b", path_params={"projectId": project})[0] == 404
    path = {"projectId": project, "defectId": defect["defect_id"]}
    assert dash(f"GET {BASE}/{{defectId}}/github", "user-b", path_params=path)[0] == 404
    assert dash(f"GET {BASE}/{{defectId}}/issue-draft", "user-b", path_params=path)[0] == 404
    assert get(project, "def_bogus")[0] == 404


# ---------------------------------------------------------------- GitHub correlation (read-only)


def seed_repo(account, repo_id=4242, full_name="acme/web", tracked=True):
    from github import store

    store.save_repository(
        account,
        {"id": repo_id, "full_name": full_name, "name": full_name.split("/")[1], "owner": {"login": "acme"}},
        1,
        tracked=tracked,
        access="active",
    )
    return repo_id


def test_github_correlation_signals_without_changing_defect(aws):
    from github import store

    project = new_project()
    account = account_of()
    rid = seed_repo(account)
    store.save_issue(
        account,
        rid,
        {"number": 7, "title": "Button broken", "state": "open", "html_url": "https://github.com/acme/web/issues/7"},
    )
    store.save_pull_request(
        account,
        rid,
        {
            "number": 9,
            "title": "Fix button",
            "state": "closed",
            "merged": True,
            "merged_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-01T00:00:00Z",
            "head": {"sha": FIX, "ref": "fix"},
            "html_url": "https://github.com/acme/web/pull/9",
        },
    )
    store.save_check_run(
        account,
        rid,
        {"id": 1, "name": "ci", "status": "completed", "conclusion": "success", "head_sha": FIX},
    )
    store.save_run(
        account,
        rid,
        {"id": 77, "name": "CI", "status": "completed", "conclusion": "success", "head_sha": FIX},
    )
    defect = create(
        project,
        github_issue="acme/web#7",
        pull_requests=["acme/web#9", "other/repo#1"],
        fix_commit=FIX,
    )
    path = {"projectId": project, "defectId": defect["defect_id"]}
    status, body = dash(f"GET {BASE}/{{defectId}}/github", path_params=path)
    assert status == 200, body
    data = body["data"]
    assert data["repository_tracked"] is True and data["possible_retest_ready"] is True
    kinds = {link["kind"] for link in data["links"]}
    assert kinds == {"issue", "pull_request", "commit", "check_run", "workflow_run"}
    pr = next(link for link in data["links"] if link["kind"] == "pull_request")
    assert pr["state"] == "merged"
    assert any("merged" in s for s in data["signals"]) and any("check runs" in s for s in data["signals"])
    assert any("other/repo#1" in n for n in data["notes"])
    # Never auto-moved or closed.
    assert get(project, defect["defect_id"])[1]["data"]["status"] == "open"


def test_github_correlation_gaps(aws):
    project = new_project()
    account = account_of()
    defect = create(project, repository="acme/web")
    path = {"projectId": project, "defectId": defect["defect_id"]}
    data = dash(f"GET {BASE}/{{defectId}}/github", path_params=path)[1]["data"]
    assert data["repository_tracked"] is False and data["possible_retest_ready"] is False
    assert any("not tracked" in n for n in data["notes"])
    seed_repo(account)
    data = dash(f"GET {BASE}/{{defectId}}/github", path_params=path)[1]["data"]
    assert data["repository_tracked"] is True and data["possible_retest_ready"] is False
    assert any("No fix commit" in n for n in data["notes"])
    # Another account's tracked repo with the same name is never used.
    other = create(project, title="no repo")
    data = dash(f"GET {BASE}/{{defectId}}/github", path_params={**path, "defectId": other["defect_id"]})[1]["data"]
    assert data["repository_tracked"] is False


def test_github_correlation_pending_checks_not_ready(aws):
    from github import store

    project = new_project()
    account = account_of()
    rid = seed_repo(account)
    store.save_check_run(account, rid, {"id": 1, "name": "ci", "status": "in_progress", "head_sha": FIX})
    defect = create(project, repository="acme/web", fix_commit=FIX)
    path = {"projectId": project, "defectId": defect["defect_id"]}
    data = dash(f"GET {BASE}/{{defectId}}/github", path_params=path)[1]["data"]
    assert data["possible_retest_ready"] is False and any("still running" in n for n in data["notes"])


def test_issue_draft_plain_markdown_without_secrets(aws):
    project = new_project()
    defect = create(
        project,
        title="Crash on save",
        repository="acme/web",
        description="Token ghp_" + "x" * 36 + " leaked; password=hunter2",
        reproduction_steps="1. Click save",
    )
    path = {"projectId": project, "defectId": defect["defect_id"]}
    status, body = dash(f"GET {BASE}/{{defectId}}/issue-draft", path_params=path)
    assert status == 200
    draft = body["data"]
    assert draft["title"] == f"[{defect['key']}] Crash on save"
    assert "ghp_" not in draft["body"] and "hunter2" not in draft["body"] and "[redacted]" in draft["body"]
    assert "### Steps to reproduce" in draft["body"]
    assert draft["new_issue_url"].startswith("https://github.com/acme/web/issues/new?title=%5BDEF-1%5D")
    no_repo = create(project, title="Elsewhere")
    draft = dash(f"GET {BASE}/{{defectId}}/issue-draft", path_params={**path, "defectId": no_repo["defect_id"]})[1]
    assert "new_issue_url" not in draft["data"]
