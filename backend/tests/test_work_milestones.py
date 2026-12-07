"""Milestones: keys, validation, dependency cycles and explainable progress (null when there is no data)."""

from __future__ import annotations

from work_helpers import create_project, create_task, work

from backend_helpers import dash
from qa.keys import qa_partition
from shared import db
from shared.platform_keys import acct, repo_partition
from work.keys import work_partition

QA = "/v1/qa/projects/{projectId}"


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def set_task(project, task, sub="user-a", **fields):
    account = account_of(sub)
    db.platform_table().update_item(
        Key={"pk": work_partition(account, project), "sk": f"TASK#{task['task_id']}"},
        UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(fields))),
        ExpressionAttributeNames={f"#k{i}": k for i, k in enumerate(fields)},
        ExpressionAttributeValues={f":v{i}": v for i, v in enumerate(fields.values())},
    )


def qa_call(method, path, project, sub="user-a", params=None, **kw):
    return dash(f"{method} {QA}{path}", sub, path_params={"projectId": project, **(params or {})}, **kw)


def create_ms(project, sub="user-a", **fields):
    status, body = work("POST", "/milestones", project, sub, body={"name": "Beta", **fields})
    assert status == 201, body
    return body["data"]


def ms_call(method, project, ms_id, sub="user-a", **kw):
    return work(method, "/milestones/{milestoneId}", project, sub, params={"milestoneId": ms_id}, **kw)


def test_create_keys_defaults_and_validation(aws):
    pid = create_project()
    first = create_ms(pid, target_date="2027-01-31", completion_criteria=["Docs published"])
    second = create_ms(pid, name="GA")
    assert (first["key"], second["key"]) == ("MS-1", "MS-2")
    assert first["status"] == "planned" and first["version"] == 1
    assert first["completion_criteria"] == [{"id": "cc1", "text": "Docs published", "met": False}]
    for payload, field in (
        ({"name": ""}, "name"),
        ({"name": "x", "target_date": "2027-02-30"}, "target_date"),
        ({"name": "x", "status": "done"}, "status"),
        ({"name": "x", "test_plan_ids": ["tpl_nope"]}, "test_plan_ids[0]"),
        ({"name": "x", "release_candidate_id": "rc_bad"}, "release_candidate_id"),
        ({"name": "x", "extra": 1}, "extra"),
    ):
        status, body = work("POST", "/milestones", pid, body=payload)
        assert status == 422, (payload, body)
        assert field in [d["field"] for d in body["error"]["details"]]
    missing_req = "req_" + "0" * 26
    status, body = work("POST", "/milestones", pid, body={"name": "x", "requirement_ids": [missing_req]})
    assert status == 422 and body["error"]["details"][0]["field"] == "requirement_ids[0]"


def test_no_data_progress_is_null_not_zero(aws):
    pid = create_project()
    ms = create_ms(pid)
    status, body = ms_call("GET", pid, ms["milestone_id"])
    assert status == 200, body
    progress = body["data"]["progress"]
    assert progress["counts"]["total"] == 0
    assert progress["development_percent"] is None and progress["verification_percent"] is None
    assert progress["outstanding_defects"] == 0 and progress["qa_progress"] == [] and progress["readiness"] is None
    assert any("progress are unknown" in line for line in progress["explanation"])
    # All tasks cancelled: still unknown, never 0% or 100%.
    task = create_task(pid, milestone_id=ms["milestone_id"])
    set_task(pid, task, status="cancelled")
    status, body = ms_call("GET", pid, ms["milestone_id"])
    assert body["data"]["progress"]["development_percent"] is None
    assert body["data"]["progress"]["counts"]["cancelled"] == 1


def test_progress_counts_percentages_defects_prs_and_qa(aws):
    pid = create_project()
    account = account_of()
    ms = create_ms(pid)
    mid = ms["milestone_id"]
    statuses = ["backlog", "in_development", "blocked", "ready_for_qa", "verified", "completed", "cancelled"]
    tasks = []
    for idx, status in enumerate(statuses):
        task = create_task(pid, title=f"T{idx}", milestone_id=mid)
        set_task(pid, task, status=status)
        tasks.append(task)
    create_task(pid, title="Unrelated")  # not in the milestone
    archived = create_task(pid, title="Old", milestone_id=mid)
    set_task(pid, archived, status="archived")
    # Defects linked via tasks: one open, one closed.
    status, body = qa_call("POST", "/defects", pid, body={"title": "Crash"})
    open_defect = body["data"]
    status, body = qa_call("POST", "/defects", pid, body={"title": "Typo"})
    closed_defect = body["data"]
    db.platform_table().update_item(
        Key={"pk": qa_partition(account, pid), "sk": f"DEFECT#{closed_defect['defect_id']}"},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "closed"},
    )
    set_task(pid, tasks[1], defect_ids=[open_defect["defect_id"], closed_defect["defect_id"]])
    # Pull requests: one merged (synced), one not synchronized.
    db.platform_table().put_item(
        Item={
            "pk": acct(account),
            "sk": "REPO#5",
            "account_id": account,
            "repo_id": 5,
            "full_name": "acme/web",
            "tracked": True,
        }
    )
    db.platform_table().put_item(
        Item={
            "pk": repo_partition(account, 5),
            "sk": "PR#0000000003",
            "account_id": account,
            "number": 3,
            "merged": True,
        }
    )
    set_task(
        pid,
        tasks[3],
        pull_requests=[{"repository": "acme/web", "number": 3}, {"repository": "acme/web", "number": 4}],
    )
    # QA plan with one passed and one not-run case.
    cases = []
    for title in ("A", "B"):
        status, body = qa_call(
            "POST", "/cases", pid, body={"title": title, "steps": [{"instruction": "x", "expected_result": "y"}]}
        )
        cases.append(body["data"]["case_id"])
    status, body = qa_call("POST", "/plans", pid, body={"name": "Beta plan", "case_ids": cases})
    plan_id = body["data"]["plan_id"]
    status, body = qa_call("POST", "/runs", pid, body={"plan_id": plan_id, "environment": "staging"})
    run_id = body["data"]["run_id"]
    status, body = qa_call(
        "POST",
        "/runs/{runId}/executions/{caseId}/finalize",
        pid,
        params={"runId": run_id, "caseId": cases[0]},
        body={"result": "passed"},
    )
    assert status == 200, body
    status, body = ms_call("PATCH", pid, mid, body={"test_plan_ids": [plan_id], "expected_version": 1})
    assert status == 200, body
    progress = body["data"]["progress"]
    assert progress["counts"] == {
        "total": 7,
        "open": 1,
        "in_development": 1,
        "blocked": 1,
        "ready_for_qa": 1,
        "verified": 1,
        "completed": 1,
        "cancelled": 1,
    }
    assert progress["development_percent"] == 50.0  # 3 of 6 non-cancelled
    assert progress["verification_percent"] == 33.3  # 2 of 6
    assert progress["outstanding_defects"] == 1
    assert progress["pull_requests"] == {"open": 0, "merged": 1, "closed": 0, "unknown": 1}
    assert progress["qa_progress"] == [
        {
            "plan_id": plan_id,
            "name": "Beta plan",
            "status": progress["qa_progress"][0]["status"],
            "pass_rate": 100.0,
            "total": 2,
            "passed": 1,
            "failed": 0,
            "not_run": 1,
        }
    ]
    text = " ".join(progress["explanation"])
    assert "3 of 6" in text and "2 of 6" in text and "1 not synchronized" in text
    assert len(body["data"]["tasks"]) == 7
    status, body = work("GET", "/milestones", pid)
    assert status == 200 and body["data"]["items"][0]["progress"]["verification_percent"] == 33.3


def test_readiness_from_release_candidate(aws):
    pid = create_project()
    status, body = qa_call("POST", "/releases", pid, body={"name": "1.0", "environment": "staging"})
    assert status == 201, body
    rc_id = body["data"]["rc_id"]
    ms = create_ms(pid, release_candidate_id=rc_id)
    status, body = ms_call("GET", pid, ms["milestone_id"])
    readiness = body["data"]["progress"]["readiness"]
    assert readiness["release_candidate_id"] == rc_id and readiness["status"] == "not_assessed"
    assert readiness["assessed_at"] is None
    status, body = qa_call("POST", "/releases/{rcId}/assess", pid, params={"rcId": rc_id})
    assert status in (200, 201), body
    status, body = ms_call("GET", pid, ms["milestone_id"])
    assert body["data"]["progress"]["readiness"]["assessed_at"]


def test_dependencies_and_cycles(aws):
    pid = create_project()
    a = create_ms(pid, name="A")
    b = create_ms(pid, name="B", depends_on=[a["milestone_id"]])
    c = create_ms(pid, name="C", depends_on=[b["milestone_id"]])
    status, body = ms_call("PATCH", pid, a["milestone_id"], body={"depends_on": [c["milestone_id"]]})
    assert status == 409 and body["error"]["code"] == "dependency_cycle"
    assert "MS-1 -> MS-3 -> MS-2 -> MS-1" in body["error"]["message"]
    status, body = ms_call("PATCH", pid, a["milestone_id"], body={"depends_on": [a["milestone_id"]]})
    assert status == 422
    status, body = ms_call("GET", pid, c["milestone_id"])
    assert [d["key"] for d in body["data"]["dependencies"]] == ["MS-2"]
    other = create_project(name="Other")
    foreign = create_ms(other, name="F")
    status, body = ms_call("PATCH", pid, a["milestone_id"], body={"depends_on": [foreign["milestone_id"]]})
    assert status == 422


def test_optimistic_concurrency_and_filters(aws):
    pid = create_project()
    ms = create_ms(pid)
    status, body = ms_call("PATCH", pid, ms["milestone_id"], body={"status": "active", "expected_version": 1})
    assert status == 200 and body["data"]["version"] == 2
    status, body = ms_call("PATCH", pid, ms["milestone_id"], body={"name": "x", "expected_version": 1})
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, body = work("GET", "/milestones", pid, query={"status": "planned"})
    assert body["data"]["items"] == []
    status, body = work("GET", "/milestones", pid, query={"status": "bogus"})
    assert status == 400


def test_cross_account_access_is_404(aws):
    pid = create_project("user-a")
    mid = create_ms(pid)["milestone_id"]
    dash("GET /v1/account", "user-b")
    for method, path, params, body in (
        ("GET", "/milestones", {}, None),
        ("POST", "/milestones", {}, {"name": "x"}),
        ("GET", "/milestones/{milestoneId}", {"milestoneId": mid}, None),
        ("PATCH", "/milestones/{milestoneId}", {"milestoneId": mid}, {"name": "x"}),
    ):
        status, resp = work(method, path, pid, "user-b", params=params, body=body)
        assert status == 404, (method, path, resp)
    own = create_project("user-b", name="B")
    status, _ = ms_call("GET", own, mid, "user-b")
    assert status == 404
