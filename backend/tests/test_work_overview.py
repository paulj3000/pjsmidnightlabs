"""Task dashboard: per-project and account-wide counts, requirement coverage, milestones and sync failures."""

from __future__ import annotations

from work_helpers import create_project, create_task, work

from backend_helpers import dash
from integrations.keys import integ_partition
from shared import db
from work.keys import work_partition


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def set_task(project, task, sub="user-a", **fields):
    db.platform_table().update_item(
        Key={"pk": work_partition(account_of(sub), project), "sk": f"TASK#{task['task_id']}"},
        UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(fields))),
        ExpressionAttributeNames={f"#k{i}": k for i, k in enumerate(fields)},
        ExpressionAttributeValues={f":v{i}": v for i, v in enumerate(fields.values())},
    )


def overview(pid=None, sub="user-a"):
    if pid is None:
        return dash("GET /v1/work/overview", sub)
    return work("GET", "/work/overview", pid, sub)


def test_empty_project_overview(aws):
    pid = create_project()
    status, body = overview(pid)
    assert status == 200, body
    data = body["data"]
    assert data["open"] == 0 and data["sync_failures"] == 0
    assert data["requirements"] == {"total": 0, "verified": 0, "with_tasks": 0, "coverage_percent": None}
    assert data["milestones"] == []
    assert data["links"]["blocked"] == "blocked=true"


def _populate(pid, sub="user-a"):
    statuses = [
        "backlog",
        "ready_for_development",
        "assigned",
        "in_development",
        "in_development",
        "blocked",
        "code_review",
        "ready_for_qa",
        "qa_in_progress",
        "qa_failed",
        "verified",
        "completed",
        "cancelled",
        "archived",
    ]
    _, body = work("POST", "/requirements", pid, sub, body={"title": "R1"})
    req1 = body["data"]["requirement_id"]
    work("POST", "/requirements", pid, sub, body={"title": "R2"})
    _, body = work("POST", "/milestones", pid, sub, body={"name": "Beta", "status": "active"})
    ms_id = body["data"]["milestone_id"]
    work("POST", "/milestones", pid, sub, body={"name": "Done", "status": "completed"})
    tasks = []
    for idx, status_name in enumerate(statuses):
        extra = {"requirement_ids": [req1]} if idx == 0 else {}
        if idx < 3:
            extra["milestone_id"] = ms_id
        task = create_task(pid, sub, title=f"T{idx}", **extra)
        set_task(pid, task, sub, status=status_name)
        tasks.append(task)
    return tasks


def test_project_counts_requirements_and_milestones(aws):
    pid = create_project()
    _populate(pid)
    status, body = overview(pid)
    assert status == 200, body
    data = body["data"]
    # open = everything except completed/cancelled/archived (11 of 14)
    assert data["open"] == 11
    assert data["ready_for_development"] == 1 and data["assigned"] == 1 and data["in_development"] == 2
    assert data["blocked"] == 1 and data["code_review"] == 1
    assert data["ready_for_qa"] == 2  # ready_for_qa + qa_in_progress
    assert data["qa_failed"] == 1 and data["verified"] == 1
    assert data["requirements"] == {"total": 2, "verified": 0, "with_tasks": 1, "coverage_percent": 50.0}
    assert [m["name"] for m in data["milestones"]] == ["Beta"]  # completed milestones are not listed
    assert data["milestones"][0]["progress"]["counts"]["total"] == 3
    assert data["milestones"][0]["progress"]["development_percent"] == 0.0


def test_sync_failures_from_integration_data(aws):
    pid = create_project()
    other = create_project(name="Other")
    account = account_of()
    pk = integ_partition(account)
    for cid, status in (("c1", "error"), ("c2", "revoked"), ("c3", "active")):
        db.platform_table().put_item(
            Item={"pk": pk, "sk": f"CONN#{cid}", "account_id": account, "connection_id": cid, "status": status}
        )
    db.platform_table().put_item(
        Item={"pk": pk, "sk": "BIND#c1#b1", "account_id": account, "connection_id": "c1", "project_id": pid}
    )
    db.platform_table().put_item(
        Item={"pk": pk, "sk": "BIND#c3#b2", "account_id": account, "connection_id": "c3", "project_id": pid}
    )
    task = create_task(pid)
    set_task(
        pid,
        task,
        external_refs=[
            {"provider": "trello", "connection_id": "c3", "external_id": "x1", "sync_status": "error"},
            {"provider": "trello", "connection_id": "c3", "external_id": "x2", "sync_status": "synced"},
        ],
    )
    assert overview(pid)[1]["data"]["sync_failures"] == 2  # failed bound connection c1 + one errored ref
    assert overview(other)[1]["data"]["sync_failures"] == 0
    assert overview()[1]["data"]["sync_failures"] == 3  # c1 + c2 + the errored ref


def test_account_overview_sums_projects_and_is_isolated(aws):
    first = create_project()
    second = create_project(name="Second")
    _populate(first)
    create_task(second, title="Extra")
    status, body = overview()
    assert status == 200, body
    data = body["data"]
    assert data["open"] == 12 and data["projects_included"] == 2 and data["truncated"] is False
    assert data["requirements"]["total"] == 2
    assert data["milestones"][0]["project_id"] == first
    status, body = overview(sub="user-b")
    assert status == 200
    assert body["data"]["open"] == 0 and body["data"]["projects_included"] == 0


def test_cross_account_project_overview_is_404(aws):
    pid = create_project("user-a")
    dash("GET /v1/account", "user-b")
    status, _ = overview(pid, "user-b")
    assert status == 404
    status, _ = overview("not-a-project", "user-b")
    assert status == 404
