"""Requirements Manager: numbering, immutable versions, workflow, verification rules and traceability."""

from __future__ import annotations

import pytest
from work_helpers import create_project, create_task, work

from backend_helpers import dash
from qa.keys import qa_partition
from shared import db
from shared.platform_keys import acct, repo_partition
from work.keys import work_partition

SHA = "c" * 40


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def set_task(project, task, sub="user-a", **fields):
    """Test-only: put a task into a state directly (workflow rules are covered by the tasks tests)."""
    account = account_of(sub)
    names = {f"#k{i}": k for i, k in enumerate(fields)}
    vals = {f":v{i}": v for i, v in enumerate(fields.values())}
    db.platform_table().update_item(
        Key={"pk": work_partition(account, project), "sk": f"TASK#{task['task_id']}"},
        UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(fields))),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=vals,
    )


def create_req(project, sub="user-a", **fields):
    status, body = work("POST", "/requirements", project, sub, body={"title": "Users can sign in", **fields})
    assert status == 201, body
    return body["data"]


def req_call(method, path, project, req_id, sub="user-a", **kw):
    return work(method, "/requirements/{requirementId}" + path, project, sub, params={"requirementId": req_id}, **kw)


def create_case(project, sub="user-a", latest=None):
    status, body = dash(
        "POST /v1/qa/projects/{projectId}/cases",
        sub,
        path_params={"projectId": project},
        body={"title": "Sign in", "steps": [{"instruction": "Sign in", "expected_result": "Signed in"}]},
    )
    assert status == 201, body
    case = body["data"]
    if latest:
        set_case_result(project, case["case_id"], latest, sub)
    return case


def set_case_result(project, case_id, result, sub="user-a"):
    db.platform_table().update_item(
        Key={"pk": qa_partition(account_of(sub), project), "sk": f"CASE#{case_id}"},
        UpdateExpression="SET latest_result = :r, latest_result_at = :at",
        ExpressionAttributeValues={":r": result, ":at": "2026-12-01T00:00:00Z"},
    )


def test_create_numbers_and_snapshots(aws):
    pid = create_project()
    first = create_req(pid, acceptance_criteria=[{"text": "Password works"}, "SSO works"], priority="high")
    second = create_req(pid, title="Audit log", type="security")
    assert (first["key"], second["key"]) == ("REQ-1", "REQ-2")
    assert first["status"] == "draft" and first["version"] == 1 and first["type"] == "functional"
    assert [c["id"] for c in first["acceptance_criteria"]] == ["ac1", "ac2"]
    status, body = req_call("GET", "/versions", pid, first["requirement_id"])
    assert status == 200 and [v["version"] for v in body["data"]["items"]] == [1]
    assert body["data"]["items"][0]["title"] == "Users can sign in"


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"title": ""}, "title"),
        ({"title": "x", "type": "nope"}, "type"),
        ({"title": "x", "priority": "backlog"}, "priority"),
        ({"title": "x", "status": "verified"}, "status"),
        ({"title": "x", "test_case_ids": ["tc_bad"]}, "test_case_ids[0]"),
        ({"title": "x", "repositories": ["not a repo"]}, "repositories[0]"),
        ({"title": "x", "acceptance_criteria": [{"text": "a", "bogus": 1}]}, "acceptance_criteria[0]"),
    ],
)
def test_create_validation(aws, payload, field):
    pid = create_project()
    status, body = work("POST", "/requirements", pid, body=payload)
    assert status == 422, body
    assert field in [d["field"] for d in body["error"]["details"]]


def test_links_must_exist_in_project(aws):
    pid = create_project()
    other = create_project(name="Other")
    case = create_case(other)
    status, body = work("POST", "/requirements", pid, body={"title": "x", "test_case_ids": [case["case_id"]]})
    assert status == 422 and body["error"]["details"][0]["field"] == "test_case_ids[0]"


def test_content_change_creates_immutable_version_links_do_not(aws):
    pid = create_project()
    req = create_req(pid, description="v1 text")
    rid = req["requirement_id"]
    status, body = req_call("PATCH", "", pid, rid, body={"description": "v2 text", "expected_version": 1})
    assert status == 200 and body["data"]["version"] == 2
    case = create_case(pid)
    status, body = req_call("PATCH", "", pid, rid, body={"test_case_ids": [case["case_id"]], "expected_version": 2})
    assert status == 200 and body["data"]["version"] == 2  # link-only change: no new snapshot
    assert body["data"]["test_cases"][0]["latest_result"] == "not_run"
    status, body = req_call("PATCH", "", pid, rid, body={"title": "x", "expected_version": 1})
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, body = req_call("GET", "/versions", pid, rid)
    assert [v["version"] for v in body["data"]["items"]] == [2, 1]
    status, body = work(
        "GET", "/requirements/{requirementId}/versions/{version}", pid, params={"requirementId": rid, "version": "1"}
    )
    assert status == 200 and body["data"]["description"] == "v1 text"
    for bad in ("9", "abc", "0"):
        status, _ = work(
            "GET",
            "/requirements/{requirementId}/versions/{version}",
            pid,
            params={"requirementId": rid, "version": bad},
        )
        assert status == 404
    # No-op patch keeps the version; history records the changes.
    status, body = req_call("PATCH", "", pid, rid, body={"description": "v2 text"})
    assert status == 200 and body["data"]["version"] == 2
    assert [h["type"] for h in body["data"]["history"]] == ["update", "update", "created"]


def test_transitions_follow_workflow_and_record_history(aws):
    pid = create_project()
    rid = create_req(pid)["requirement_id"]
    status, body = req_call("POST", "/transition", pid, rid, body={"to": "implemented"})
    assert status == 409 and body["error"]["code"] == "invalid_transition"
    for target in ("proposed", "approved", "in_development", "implemented", "awaiting_verification"):
        status, body = req_call("POST", "/transition", pid, rid, body={"to": target, "reason": "go"})
        assert status == 200, body
    assert body["data"]["status"] == "awaiting_verification"
    assert body["data"]["version"] == 1  # status changes are not content versions
    verified = next(t for t in body["data"]["allowed_transitions"] if t["to"] == "verified")
    assert verified["allowed"] is False and "No tasks are linked" in verified["reason"]
    history = body["data"]["history"]
    assert history[0]["type"] == "transition" and history[0]["to"] == "awaiting_verification"
    assert history[0]["reason"] == "go"
    status, body = req_call("PATCH", "", pid, rid, body={"status": "verified"})
    assert status == 422


def _ready_for_verification(pid, sub="user-a"):
    rid = create_req(pid, sub)["requirement_id"]
    for target in ("approved", "in_development", "implemented", "awaiting_verification"):
        status, body = req_call("POST", "/transition", pid, rid, sub, body={"to": target})
        assert status == 200, body
    return rid


def test_verified_requires_verified_tasks_and_passing_tests(aws):
    pid = create_project()
    rid = _ready_for_verification(pid)
    # Code alone never verifies: a task with a merged PR and commits but still in development.
    task = create_task(pid, requirement_ids=[rid], commits=[{"repository": "acme/web", "sha": SHA}])
    set_task(pid, task, status="in_development")
    status, body = req_call("POST", "/transition", pid, rid, body={"to": "verified"})
    assert status == 409 and body["error"]["code"] == "verification_incomplete"
    assert "TASK-1 is in_development" in body["error"]["message"]
    set_task(pid, task, status="verified")
    case = create_case(pid, latest="failed")
    req_call("PATCH", "", pid, rid, body={"test_case_ids": [case["case_id"]]})
    status, body = req_call("POST", "/transition", pid, rid, body={"to": "verified"})
    assert status == 409 and "latest QA result is failed" in body["error"]["message"]
    set_case_result(pid, case["case_id"], "passed")
    # A cancelled task does not block verification, but does not count either.
    cancelled = create_task(pid, title="Dropped", requirement_ids=[rid])
    set_task(pid, cancelled, status="cancelled")
    status, body = req_call("POST", "/transition", pid, rid, body={"to": "verified"})
    assert status == 200 and body["data"]["status"] == "verified"
    assert {t["key"] for t in body["data"]["tasks"]} == {"TASK-1", "TASK-2"}


def test_only_cancelled_tasks_cannot_verify(aws):
    pid = create_project()
    rid = _ready_for_verification(pid)
    task = create_task(pid, requirement_ids=[rid])
    set_task(pid, task, status="cancelled")
    status, body = req_call("POST", "/transition", pid, rid, body={"to": "verified"})
    assert status == 409 and "cancelled or archived" in body["error"]["message"]


def _seed_github(account, *, merged=True):
    db.platform_table().put_item(
        Item={
            "pk": acct(account),
            "sk": "REPO#101",
            "account_id": account,
            "repo_id": 101,
            "full_name": "acme/web",
            "tracked": True,
            "access": "active",
        }
    )
    db.platform_table().put_item(
        Item={
            "pk": repo_partition(account, 101),
            "sk": "PR#0000000007",
            "account_id": account,
            "number": 7,
            "title": "TASK-1 login",
            "state": "closed" if merged else "open",
            "merged": merged,
            "head_sha": SHA,
            "head_ref": "feature/login",
            "html_url": "https://github.com/acme/web/pull/7",
        }
    )


def _seed_report(account, project, report_id, outcome, *, sha=SHA, suite="unit"):
    db.platform_table().put_item(
        Item={
            "pk": qa_partition(account, project),
            "sk": f"AREPORT#{report_id}",
            "account_id": account,
            "project_id": project,
            "report_id": report_id,
            "repository": "acme/web",
            "suite": suite,
            "commit_sha": sha,
            "branch": "feature/login",
            "outcome": outcome,
        }
    )


def test_traceability_chain_and_verdicts(aws):
    pid = create_project()
    account = account_of()
    _seed_github(account)
    _seed_report(account, pid, "aqr_01", "failed")
    _seed_report(account, pid, "aqr_02", "passed")  # newer report of the same suite wins
    rid = create_req(pid)["requirement_id"]
    case = create_case(pid, latest="passed")
    req_call("PATCH", "", pid, rid, body={"test_case_ids": [case["case_id"]]})
    task = create_task(
        pid,
        requirement_ids=[rid],
        pull_requests=[{"repository": "acme/web", "number": 7}, {"repository": "acme/other", "number": 1}],
        test_case_ids=[case["case_id"]],
    )
    set_task(pid, task, status="code_review")
    status, body = req_call("GET", "/traceability", pid, rid)
    assert status == 200, body
    trace = body["data"]
    row = trace["tasks"][0]
    assert row["task"]["key"] == "TASK-1" and row["verified"] is False
    prs = {p["number"]: p for p in row["pull_requests"]}
    assert prs[7]["state"] == "merged" and prs[7]["merged"] is True
    assert prs[1]["synced"] is False and prs[1]["state"] is None
    assert row["automated"] == {"passed": 1, "failed": 0, "reports": 2}
    assert row["manual"] == {"passed": 1, "failed": 0, "not_run": 0}
    assert trace["verdict"] == "in_progress"  # merged code and green tests are not verification
    assert any("TASK-1 is code_review" in line for line in trace["explanation"])
    set_task(pid, task, status="verified")
    status, body = work("GET", "/traceability", pid)
    assert status == 200 and body["data"]["items"][0]["verdict"] == "verified"
    set_case_result(pid, case["case_id"], "failed")
    status, body = req_call("GET", "/traceability", pid, rid)
    assert body["data"]["verdict"] == "failing"


def test_traceability_without_tasks_is_not_started(aws):
    pid = create_project()
    rid = create_req(pid)["requirement_id"]
    status, body = req_call("GET", "/traceability", pid, rid)
    assert status == 200
    assert body["data"]["verdict"] == "not_started" and body["data"]["tasks"] == []
    assert "code alone never verifies" in body["data"]["explanation"][0]


def test_list_filters(aws):
    pid = create_project()
    create_req(pid, title="Alpha", type="security", priority="high")
    create_req(pid, title="Beta")
    status, body = work("GET", "/requirements", pid, query={"type": "security"})
    assert status == 200 and [r["title"] for r in body["data"]["items"]] == ["Alpha"]
    status, body = work("GET", "/requirements", pid, query={"q": "req-2"})
    assert [r["title"] for r in body["data"]["items"]] == ["Beta"]
    status, body = work("GET", "/requirements", pid, query={"status": "bogus"})
    assert status == 400
    status, body = work("GET", "/requirements", pid, query={"limit": "1"})
    assert len(body["data"]["items"]) == 1 and body["pagination"]["next_cursor"]


def test_cross_account_access_is_404(aws):
    pid = create_project("user-a")
    rid = create_req(pid)["requirement_id"]
    dash("GET /v1/account", "user-b")
    calls = [
        ("GET", "/requirements", {}, None),
        ("POST", "/requirements", {}, {"title": "x"}),
        ("GET", "/requirements/{requirementId}", {"requirementId": rid}, None),
        ("PATCH", "/requirements/{requirementId}", {"requirementId": rid}, {"title": "x"}),
        ("POST", "/requirements/{requirementId}/transition", {"requirementId": rid}, {"to": "proposed"}),
        ("GET", "/requirements/{requirementId}/versions", {"requirementId": rid}, None),
        ("GET", "/requirements/{requirementId}/versions/{version}", {"requirementId": rid, "version": "1"}, None),
        ("GET", "/requirements/{requirementId}/traceability", {"requirementId": rid}, None),
        ("GET", "/traceability", {}, None),
    ]
    for method, path, params, body in calls:
        status, resp = work(method, path, pid, "user-b", params=params, body=body)
        assert status == 404, (method, path, resp)
    # Own project but malformed id: also 404.
    own = create_project("user-b", name="B")
    status, _ = work("GET", "/requirements/{requirementId}", own, "user-b", params={"requirementId": rid})
    assert status == 404
    status, _ = work("GET", "/requirements/{requirementId}", own, "user-b", params={"requirementId": "nope"})
    assert status == 404
