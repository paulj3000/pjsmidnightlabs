"""Task Manager tasks: creation/edit, workflow transitions, history, assignment, subtasks, bulk, lists, isolation."""

from __future__ import annotations

import base64
import json

import pytest
from work_helpers import create_project, create_task, transition, work

from backend_helpers import dash
from shared import db
from work import tasks
from work.common import new_id
from work.keys import task_agent_gsi, work_partition

AGENT = "agt_" + "a" * 32
AGENT_2 = "agt_" + "b" * 32


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def seed_agent(sub="user-a", agent_id=AGENT, name="builder"):
    db.agents_table().put_item(Item={"account_id": account_of(sub), "agent_id": agent_id, "agent_name": name})


def seed_work(project, sk, sub="user-a", **fields):
    account = account_of(sub)
    db.platform_table().put_item(
        Item={"pk": work_partition(account, project), "sk": sk, "account_id": account, "project_id": project, **fields}
    )


def seed_qa(project, sk, sub="user-a", **fields):
    from qa.keys import qa_partition

    account = account_of(sub)
    db.platform_table().put_item(
        Item={"pk": qa_partition(account, project), "sk": sk, "account_id": account, "project_id": project, **fields}
    )


def get(project, task_id, sub="user-a"):
    return work("GET", "/tasks/{taskId}", project, sub, params={"taskId": task_id})


def patch(project, task_id, sub="user-a", **body):
    return work("PATCH", "/tasks/{taskId}", project, sub, params={"taskId": task_id}, body=body)


def history(project, task_id, sub="user-a", **query):
    return work("GET", "/tasks/{taskId}/history", project, sub, params={"taskId": task_id}, query=query or None)


def settings(project, sub="user-a", **body):
    status, resp = work("PUT", "/work/settings", project, sub, body=body)
    assert status == 200, resp
    return resp["data"]


def move(project, task_id, *path, **kw):
    resp: dict = {"data": None}
    for to in path:
        status, resp = transition(project, task_id, to, **kw)
        assert status == 200, (to, resp)
    return resp["data"]


def met_criteria(project, task_id):
    status, resp = patch(
        project,
        task_id,
        acceptance_criteria=[
            {"id": "ac1", "text": "Works", "met": True, "evidence": {"kind": "note", "note": "Checked manually"}}
        ],
    )
    assert status == 200, resp
    return resp["data"]


# ---------------------------------------------------------------- create / edit


def test_create_defaults_numbers_and_history(aws):
    pid = create_project()
    first = create_task(pid, description="Line 1\nLine 2", labels=["ui", "auth"])
    second = create_task(pid, title="Second")
    assert first["key"] == "TASK-1" and first["number"] == 1 and second["key"] == "TASK-2"
    assert first["status"] == "backlog" and first["priority"] == "medium" and first["type"] == "feature"
    assert first["version"] == 1 and first["pull_requests"] == [] and first["external_refs"] == []
    assert first["assigned_agent_id"] is None and first["metadata"] == {}
    assert "pk" not in first and "account_id" not in first and "created_via" not in first
    status, body = history(pid, first["task_id"])
    assert (
        status == 200 and body["data"]["items"][0]["type"] == "created" and body["data"]["items"][0]["to"] == "backlog"
    )


def test_create_with_full_payload(aws):
    pid = create_project()
    rid, mid = new_id("requirement"), new_id("milestone")
    seed_work(pid, f"REQ#{rid}", requirement_id=rid, key="REQ-1", title="Login", status="approved", version=1)
    seed_work(pid, f"MS#{mid}", milestone_id=mid, key="MS-1", name="Beta", status="active")
    from qa.common import new_id as qa_id

    did, cid, plid = qa_id("defect"), qa_id("case"), qa_id("plan")
    seed_qa(pid, f"DEFECT#{did}", defect_id=did)
    seed_qa(pid, f"CASE#{cid}", case_id=cid)
    seed_qa(pid, f"PLAN#{plid}", plan_id=plid)
    task = create_task(
        pid,
        title="Build login",
        type="security",
        priority="high",
        severity="critical",
        status="planning",
        acceptance_criteria=["Valid users can sign in", {"text": "Invalid users are rejected"}],
        repository="acme/web",
        target_branch="feature/login",
        pull_requests=[{"repository": "acme/web", "number": 4}],
        commits=[{"repository": "acme/web", "sha": "ABC1234"}],
        issues=[{"repository": "acme/web", "number": 9}],
        requirement_ids=[rid],
        milestone_id=mid,
        defect_ids=[did],
        test_case_ids=[cid],
        test_plan_ids=[plid],
        estimate_hours=3.5,
        due_date="2027-01-31",
        metadata={"source": "planning"},
        assigned_developer="dev@example.com",
    )
    assert task["status"] == "planning" and task["estimate_hours"] == 3.5
    assert task["commits"] == [{"repository": "acme/web", "sha": "abc1234"}]
    assert [c["met"] for c in task["acceptance_criteria"]] == [False, False]
    assert all(c["id"] and c["evidence"] is None for c in task["acceptance_criteria"])
    status, body = get(pid, task["task_id"])
    assert status == 200
    detail = body["data"]
    assert detail["requirements"][0]["key"] == "REQ-1" and detail["milestone"]["name"] == "Beta"
    assert detail["subtasks"] == [] and detail["blocked_by"] == []
    assert {"to": "ready_for_development", "allowed": True, "reason": None, "override_possible": False} in detail[
        "allowed_transitions"
    ]


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({}, "title"),
        ({"title": "  "}, "title"),
        ({"title": "x", "type": "story"}, "type"),
        ({"title": "x", "priority": "urgent"}, "priority"),
        ({"title": "x", "status": "in_development"}, "status"),
        ({"title": "x", "bogus": 1}, "bogus"),
        ({"title": "x", "key": "TASK-9"}, "key"),
        ({"title": "x", "external_refs": []}, "external_refs"),
        ({"title": "x", "repository": "not a repo"}, "repository"),
        ({"title": "x", "pull_requests": [{"repository": "a/b", "number": "4"}]}, "pull_requests[0]"),
        ({"title": "x", "commits": [{"repository": "a/b", "sha": "zz"}]}, "commits[0]"),
        ({"title": "x", "labels": ["<script>"]}, "labels[0]"),
        ({"title": "x", "due_date": "2027-02-30"}, "due_date"),
        ({"title": "x", "estimate_hours": -1}, "estimate_hours"),
        ({"title": "x", "assigned_agent_id": "agent-1"}, "assigned_agent_id"),
        (
            {"title": "x", "acceptance_criteria": [{"text": "a", "evidence": {"kind": "qa_run"}}]},
            "acceptance_criteria[0].evidence.ref",
        ),
        ({"title": "x", "acceptance_criteria": [{"text": "a"}] * 51}, "acceptance_criteria"),
        ({"title": "x\u0000"}, "title"),
    ],
)
def test_create_validation(aws, payload, field):
    pid = create_project()
    status, body = work("POST", "/tasks", pid, body=payload)
    assert status == 422, body
    assert field in [d["field"] for d in body["error"]["details"]]


def test_reference_ids_must_exist_in_the_project(aws):
    pid, other = create_project(), create_project(name="Other")
    rid = new_id("requirement")
    seed_work(other, f"REQ#{rid}", requirement_id=rid)  # same account, different project
    from qa.common import new_id as qa_id

    did = qa_id("defect")
    seed_qa(other, f"DEFECT#{did}", defect_id=did)
    for payload, field in (
        ({"requirement_ids": [rid]}, "requirement_ids[0]"),
        ({"requirement_ids": ["req_bad"]}, "requirement_ids[0]"),
        ({"milestone_id": new_id("milestone")}, "milestone_id"),
        ({"defect_ids": [did]}, "defect_ids[0]"),
        ({"test_case_ids": [qa_id("case")]}, "test_case_ids[0]"),
        ({"test_plan_ids": [qa_id("plan")]}, "test_plan_ids[0]"),
        ({"parent_task_id": new_id("task")}, "parent_task_id"),
    ):
        status, body = work("POST", "/tasks", pid, body={"title": "x", **payload})
        assert status == 422, (payload, body)
        assert body["error"]["details"][0]["field"] == field


def test_subsystem_catalog_enforced_when_configured(aws):
    pid = create_project()
    assert create_task(pid, subsystem="anything")["subsystem"] == "anything"
    settings(pid, subsystems=["api"])
    status, body = work("POST", "/tasks", pid, body={"title": "x", "subsystem": "frontend"})
    assert status == 422 and body["error"]["details"][0]["field"] == "subsystem"
    assert create_task(pid, subsystem="api")["subsystem"] == "api"


def test_patch_edits_history_and_clears(aws):
    pid = create_project()
    task = create_task(pid, description="old", due_date="2027-01-01")
    status, body = patch(
        pid, task["task_id"], title="New title", description=None, priority="critical", expected_version=1
    )
    assert status == 200, body
    data = body["data"]
    assert data["title"] == "New title" and data["description"] is None and data["priority"] == "critical"
    assert data["version"] == 2 and data["due_date"] == "2027-01-01"
    assert "allowed_transitions" in data and "dependencies" in data
    status, body = history(pid, task["task_id"])
    entry = body["data"]["items"][0]
    assert entry["type"] == "update"
    assert entry["changes"]["title"] == {"from": "Implement login", "to": "New title"}
    assert entry["changes"]["description"] == {"from": "old", "to": None}
    # no-op patch does not bump the version
    status, body = patch(pid, task["task_id"], priority="critical")
    assert status == 200 and body["data"]["version"] == 2


def test_patch_rejects_status_and_read_only_fields(aws):
    pid = create_project()
    task = create_task(pid)
    for body, field in (({"status": "verified"}, "status"), ({"version": 9}, "version"), ({"key": "X"}, "key")):
        status, resp = patch(pid, task["task_id"], **body)
        assert status == 422 and resp["error"]["details"][0]["field"] == field


def test_concurrent_edits_conflict(aws):
    pid = create_project()
    task = create_task(pid)
    status, _ = patch(pid, task["task_id"], title="Alice", expected_version=1)
    assert status == 200
    status, body = patch(pid, task["task_id"], title="Bob", expected_version=1)
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, body = transition(pid, task["task_id"], "planning", expected_version=1)
    assert status == 409 and body["error"]["code"] == "version_conflict"
    assert get(pid, task["task_id"])[1]["data"]["title"] == "Alice"


def test_versioned_update_rejects_stale_write_without_expected_version(aws, monkeypatch):
    pid = create_project()
    task = create_task(pid)
    account = account_of()
    stale = tasks.get_task(account, pid, task["task_id"])
    patch(pid, task["task_id"], title="Fresh")
    real_get = tasks.get_task
    monkeypatch.setattr(tasks, "get_task", lambda *a, **k: stale if k.get("consistent") else real_get(*a, **k))
    status, body = patch(pid, task["task_id"], title="Stale")
    assert status == 409 and body["error"]["code"] == "version_conflict"


def test_acceptance_criteria_edit_keeps_and_resets_evidence(aws):
    pid = create_project()
    task = create_task(pid, acceptance_criteria=[{"id": "ac1", "text": "A"}, {"id": "ac2", "text": "B"}])
    data = patch(
        pid,
        task["task_id"],
        acceptance_criteria=[
            {"id": "ac1", "text": "A", "met": True, "evidence": {"kind": "qa_run", "ref": "trn_1"}},
            {"id": "ac2", "text": "B"},
        ],
    )[1]["data"]
    ev = data["acceptance_criteria"][0]["evidence"]
    assert ev["kind"] == "qa_run" and ev["by"] == "user-a" and ev["at"]
    # resend without evidence keeps it; text change resets met/evidence
    data = patch(pid, task["task_id"], acceptance_criteria=[{"id": "ac1", "text": "A"}, {"id": "ac2", "text": "B2"}])[
        1
    ]["data"]
    assert data["acceptance_criteria"][0]["met"] is True and data["acceptance_criteria"][0]["evidence"] == ev
    data = patch(pid, task["task_id"], acceptance_criteria=[{"id": "ac1", "text": "A changed"}])[1]["data"]
    assert data["acceptance_criteria"] == [{"id": "ac1", "text": "A changed", "met": False, "evidence": None}]


# ---------------------------------------------------------------- transitions


def test_happy_path_to_completed_with_history(aws):
    pid = create_project()
    task = create_task(pid, acceptance_criteria=["Works"])
    tid = task["task_id"]
    move(pid, tid, "ready_for_development", "in_development", "code_review", "ready_for_qa", "qa_in_progress")
    status, body = transition(pid, tid, "verified")
    assert status == 409 and body["error"]["code"] == "acceptance_criteria_unmet"
    met_criteria(pid, tid)
    data = move(pid, tid, "verified", "completed")
    assert data["status"] == "completed" and data["status_changed_at"]
    assert data["actual_duration_seconds"] is not None
    status, body = history(pid, tid, limit="3")
    assert [h["to"] for h in body["data"]["items"] if h["type"] == "transition"][:2] == ["completed", "verified"]
    assert body["pagination"]["next_cursor"]
    nxt = history(pid, tid, limit="3", cursor=body["pagination"]["next_cursor"])[1]
    assert nxt["data"]["items"][0]["history_id"] != body["data"]["items"][-1]["history_id"]
    assert all(h["actor"] == "user-a" and h["actor_type"] == "user" for h in body["data"]["items"])


@pytest.mark.parametrize(
    ("path", "target", "code", "status_code"),
    [
        ([], "in_development", "invalid_transition", 409),  # not an edge
        ([], "backlog", "invalid_transition", 409),  # same status
        ([], "completed", "invalid_transition", 409),
        (["ready_for_development"], "verified", "invalid_transition", 409),
        (["ready_for_development", "in_development"], "ready_for_qa", "acceptance_criteria_required", 409),
        ([], "nonsense", "validation_error", 422),
        (["planning"], "blocked", "validation_error", 422),  # reason required
    ],
)
def test_invalid_transitions(aws, path, target, code, status_code):
    pid = create_project()
    tid = create_task(pid)["task_id"]
    move(pid, tid, *path)
    status, body = transition(pid, tid, target)
    assert status == status_code, body
    assert body["error"]["code"] == code


def test_verified_requires_evidence_not_just_met(aws):
    pid = create_project()
    tid = create_task(pid, acceptance_criteria=["Works"])["task_id"]
    move(pid, tid, "ready_for_development", "in_development", "ready_for_qa", "qa_in_progress")
    patch(pid, tid, acceptance_criteria=[{"id": "x", "text": "Works", "met": True}])
    status, body = transition(pid, tid, "verified")
    assert status == 409 and body["error"]["code"] == "acceptance_criteria_unmet"


def test_completion_requires_verification_unless_policy_relaxed(aws):
    pid = create_project()
    tid = create_task(pid, acceptance_criteria=["Works"])["task_id"]
    move(pid, tid, "ready_for_development", "in_development", "ready_for_qa")
    status, body = transition(pid, tid, "completed")
    assert status == 409 and body["error"]["code"] == "invalid_transition"
    settings(pid, require_verification_before_completion=False)
    detail = get(pid, tid)[1]["data"]
    assert any(t["to"] == "completed" and t["allowed"] for t in detail["allowed_transitions"])
    assert move(pid, tid, "completed")["status"] == "completed"


def test_policy_disabled_transition(aws):
    pid = create_project()
    tid = create_task(pid)["task_id"]
    settings(pid, disabled_transitions=[["backlog", "planning"]])
    status, body = transition(pid, tid, "planning")
    assert status == 409 and body["error"]["code"] == "invalid_transition"
    detail = get(pid, tid)[1]["data"]
    entry = next(t for t in detail["allowed_transitions"] if t["to"] == "planning")
    assert entry["allowed"] is False and entry["reason"]


def test_acceptance_criteria_policy_off_allows_qa_without_criteria(aws):
    pid = create_project()
    settings(pid, require_acceptance_criteria_for_qa=False)
    tid = create_task(pid)["task_id"]
    assert move(pid, tid, "ready_for_development", "in_development", "ready_for_qa")["status"] == "ready_for_qa"


def test_blocked_reason_stored_and_cleared(aws):
    pid = create_project()
    tid = create_task(pid)["task_id"]
    data = move(pid, tid, "planning")
    status, body = transition(pid, tid, "blocked", reason="Waiting for API keys")
    assert status == 200 and body["data"]["blocked_reason"] == "Waiting for API keys"
    assert body["data"]["status"] == "blocked"
    data = move(pid, tid, "planning")
    assert data["blocked_reason"] is None
    entries = history(pid, tid)[1]["data"]["items"]
    assert any(h["to"] == "blocked" and h["reason"] == "Waiting for API keys" for h in entries)


@pytest.mark.parametrize("actor_type", ["agent", "github", "sync", "system"])
def test_non_user_actor_cannot_verify_or_complete(aws, actor_type):
    pid = create_project()
    account = account_of()
    tid = create_task(pid, acceptance_criteria=["Works"])["task_id"]
    move(pid, tid, "ready_for_development", "in_development", "ready_for_qa", "qa_in_progress")
    met_criteria(pid, tid)
    from shared.errors import ApiError

    with pytest.raises(ApiError) as err:
        tasks.transition_task(account, pid, tid, "verified", "bot", actor_type=actor_type)
    assert err.value.status == 403 and err.value.code == "user_action_required"
    move(pid, tid, "verified")
    with pytest.raises(ApiError) as err:
        tasks.transition_task(account, pid, tid, "completed", "bot", actor_type=actor_type)
    assert err.value.status == 403
    # a non-user actor may still perform ordinary transitions
    out = tasks.transition_task(account, pid, tid, "in_development", "bot", actor_type=actor_type)
    assert out["status"] == "in_development"
    entries = history(pid, tid)[1]["data"]["items"]
    assert entries[0]["actor_type"] == actor_type


def test_non_user_source_cannot_mark_criteria_met(aws):
    pid = create_project()
    account = account_of()
    from shared.errors import ApiError

    with pytest.raises(ApiError) as err:
        tasks.create_task(
            account,
            pid,
            {
                "title": "x",
                "acceptance_criteria": [{"text": "a", "met": True, "evidence": {"kind": "note", "note": "n"}}],
            },
            "bot",
            source="agent",
        )
    assert err.value.status == 422


# ---------------------------------------------------------------- assignment


def test_agent_assignment_and_gsi(aws):
    pid = create_project()
    seed_agent()
    seed_agent(agent_id=AGENT_2, name="tester")
    account = account_of()
    task = create_task(pid, assigned_agent_id=AGENT)
    item = tasks.get_task(account, pid, task["task_id"])
    assert item["gsi1pk"] == task_agent_gsi(account, AGENT)
    assert item["gsi1sk"] == f"TASK#{pid}#{task['task_id']}"
    status, body = dash("GET /v1/tasks", query={"assigned_agent_id": AGENT})
    assert status == 200 and [t["task_id"] for t in body["data"]["items"]] == [task["task_id"]]
    patch(pid, task["task_id"], assigned_agent_id=AGENT_2)
    assert dash("GET /v1/tasks", query={"assigned_agent_id": AGENT})[1]["data"]["items"] == []
    assert len(dash("GET /v1/tasks", query={"assigned_agent_id": AGENT_2})[1]["data"]["items"]) == 1
    status, body = patch(pid, task["task_id"], assigned_agent_id=None)
    assert status == 200 and body["data"]["assigned_agent_id"] is None
    item = tasks.get_task(account, pid, task["task_id"])
    assert "gsi1pk" not in item
    assert dash("GET /v1/tasks", query={"assigned_agent_id": AGENT_2})[1]["data"]["items"] == []
    status, body = dash("GET /v1/tasks", query={"assigned_agent_id": "bogus"})
    assert status == 400


def test_agent_must_belong_to_account(aws):
    pid = create_project()
    create_project("user-b", name="B")
    seed_agent("user-b", agent_id=AGENT)  # exists, but in another account
    status, body = work("POST", "/tasks", pid, body={"title": "x", "assigned_agent_id": AGENT})
    assert status == 422 and body["error"]["details"][0]["field"] == "assigned_agent_id"


def test_developer_and_group_assignment(aws):
    pid = create_project()
    task = create_task(pid, assigned_developer="Ada Lovelace", assigned_agent_group="frontend-agents")
    assert task["assigned_developer"] == "Ada Lovelace" and task["assigned_agent_group"] == "frontend-agents"
    _, body = work("GET", "/tasks", pid, query={"assigned_developer": "ada lovelace"})
    assert [t["task_id"] for t in body["data"]["items"]] == [task["task_id"]]


# ---------------------------------------------------------------- subtasks


def test_subtasks_and_depth_limit(aws):
    pid = create_project()
    chain = [create_task(pid, title="root")]
    for depth in range(1, 6):
        chain.append(create_task(pid, title=f"d{depth}", parent_task_id=chain[-1]["task_id"]))
    status, body = work("POST", "/tasks", pid, body={"title": "too deep", "parent_task_id": chain[-1]["task_id"]})
    assert status == 409 and body["error"]["code"] == "subtask_depth_exceeded"
    detail = get(pid, chain[0]["task_id"])[1]["data"]
    assert [s["task_id"] for s in detail["subtasks"]] == [chain[1]["task_id"]]
    # moving a subtree under a deeper node is rejected too
    other = create_task(pid, title="other root")
    sub = create_task(pid, title="sub", parent_task_id=other["task_id"])
    status, body = patch(pid, other["task_id"], parent_task_id=chain[4]["task_id"])
    assert status == 409 and body["error"]["code"] == "subtask_depth_exceeded"
    assert patch(pid, sub["task_id"], parent_task_id=chain[3]["task_id"])[0] == 200
    status, body = work("GET", "/tasks", pid, query={"parent_task_id": chain[3]["task_id"]})
    assert {t["task_id"] for t in body["data"]["items"]} == {chain[4]["task_id"], sub["task_id"]}


def test_parent_cycles_rejected(aws):
    pid = create_project()
    a = create_task(pid, title="a")
    b = create_task(pid, title="b", parent_task_id=a["task_id"])
    c = create_task(pid, title="c", parent_task_id=b["task_id"])
    status, body = patch(pid, a["task_id"], parent_task_id=a["task_id"])
    assert status == 409 and body["error"]["code"] == "dependency_cycle"
    status, body = patch(pid, a["task_id"], parent_task_id=b["task_id"])  # direct
    assert status == 409 and body["error"]["code"] == "dependency_cycle"
    status, body = patch(pid, a["task_id"], parent_task_id=c["task_id"])  # indirect
    assert status == 409 and body["error"]["code"] == "dependency_cycle"
    assert body["error"]["details"][0]["path"][0] == "TASK-1"
    assert patch(pid, c["task_id"], parent_task_id=None)[0] == 200


# ---------------------------------------------------------------- duplicate / comments / links


def test_duplicate_copies_content_not_links(aws):
    pid = create_project()
    seed_agent()
    task = create_task(
        pid,
        title="Original",
        labels=["ui"],
        priority="high",
        acceptance_criteria=["A"],
        pull_requests=[{"repository": "acme/web", "number": 1}],
        assigned_agent_id=AGENT,
    )
    met_criteria(pid, task["task_id"])
    move(pid, task["task_id"], "planning")
    status, body = work("POST", "/tasks/{taskId}/duplicate", pid, params={"taskId": task["task_id"]})
    assert status == 201, body
    copy = body["data"]
    assert copy["title"] == "Original (copy)" and copy["key"] == "TASK-2" and copy["status"] == "backlog"
    assert copy["labels"] == ["ui"] and copy["priority"] == "high"
    assert copy["pull_requests"] == [] and copy["assigned_agent_id"] is None
    assert copy["acceptance_criteria"][0]["met"] is False and copy["acceptance_criteria"][0]["evidence"] is None
    entries = history(pid, copy["task_id"])[1]["data"]["items"]
    assert len(entries) == 1 and "TASK-1" in entries[0]["reason"]


def test_comments(aws):
    pid = create_project()
    tid = create_task(pid)["task_id"]
    for i in range(3):
        status, body = work(
            "POST",
            "/tasks/{taskId}/comments",
            pid,
            params={"taskId": tid},
            body={"body": f"<b>note {i}</b>", "attachments": [{"name": "log", "url": "https://example.com/l"}]},
        )
        assert status == 201, body
    status, body = work("GET", "/tasks/{taskId}/comments", pid, params={"taskId": tid}, query={"limit": "2"})
    assert [c["body"] for c in body["data"]["items"]] == ["<b>note 0</b>", "<b>note 1</b>"]
    rest = work(
        "GET",
        "/tasks/{taskId}/comments",
        pid,
        params={"taskId": tid},
        query={"cursor": body["pagination"]["next_cursor"]},
    )[1]
    assert [c["body"] for c in rest["data"]["items"]] == ["<b>note 2</b>"]
    for bad in (
        {"body": ""},
        {"body": "x", "attachments": [{"name": "a", "url": "http://x.y"}]},
        {"body": "x", "y": 1},
    ):
        assert work("POST", "/tasks/{taskId}/comments", pid, params={"taskId": tid}, body=bad)[0] == 422
    status, body = work("GET", "/tasks/{taskId}/comments", pid, params={"taskId": tid}, query={"cursor": "garbage"})
    assert status == 400 and body["error"]["code"] == "invalid_cursor"


def test_update_links_merges_and_records_history(aws):
    pid = create_project()
    account = account_of()
    tid = create_task(pid, pull_requests=[{"repository": "acme/web", "number": 1}])["task_id"]
    ref = {"provider": "trello", "connection_id": "conn_1", "external_id": "card1", "sync_status": "synced"}
    out = tasks.update_links(
        account,
        pid,
        tid,
        "sync",
        add={
            "pull_requests": [{"repository": "acme/web", "number": 1}, {"repository": "acme/web", "number": 2}],
            "external_refs": [ref],
        },
        source="sync",
    )
    assert [p["number"] for p in out["pull_requests"]] == [1, 2]
    assert out["external_refs"][0]["external_id"] == "card1"
    out = tasks.update_links(
        account, pid, tid, "sync", add={"external_refs": [{**ref, "sync_status": "conflict"}]}, source="sync"
    )
    assert len(out["external_refs"]) == 1 and out["external_refs"][0]["sync_status"] == "conflict"
    entry = history(pid, tid)[1]["data"]["items"][0]
    assert entry["type"] == "link" and entry["actor_type"] == "sync"
    from shared.errors import ApiError

    with pytest.raises(ApiError):
        tasks.update_links(account, pid, tid, "sync", add={"title": ["x"]}, source="sync")


# ---------------------------------------------------------------- bulk


def test_bulk_partial_failure(aws):
    pid = create_project()
    a = create_task(pid, title="a")
    b = create_task(pid, title="b")
    move(pid, b["task_id"], "planning")
    missing = new_id("task")
    status, body = work(
        "POST",
        "/tasks/bulk",
        pid,
        body={
            "task_ids": [a["task_id"], b["task_id"], missing, "junk"],
            "action": "transition",
            "to": "ready_for_development",
        },
    )
    assert status == 200, body
    data = body["data"]
    assert data["succeeded"] == 2 and data["failed"] == 2
    by_id = {r["task_id"]: r for r in data["results"]}
    assert by_id[missing]["error"]["code"] == "not_found" and by_id["junk"]["error"]["code"] == "not_found"
    status, body = work(
        "POST",
        "/tasks/bulk",
        pid,
        body={"task_ids": [a["task_id"], b["task_id"]], "action": "transition", "to": "backlog"},
    )
    results = {r["task_id"]: r for r in body["data"]["results"]}
    assert results[a["task_id"]]["ok"] is False and results[a["task_id"]]["error"]["code"] == "invalid_transition"


def test_bulk_field_actions(aws):
    pid = create_project()
    seed_agent()
    ids = [create_task(pid, title=f"t{i}", labels=["keep"])["task_id"] for i in range(3)]
    for body in (
        {"action": "set_priority", "priority": "critical"},
        {"action": "assign", "assigned_agent_id": AGENT},
        {"action": "add_labels", "labels": ["new"]},
        {"action": "remove_labels", "labels": ["keep"]},
    ):
        status, resp = work("POST", "/tasks/bulk", pid, body={"task_ids": ids, **body})
        assert status == 200 and resp["data"]["succeeded"] == 3, resp
    listed = work("GET", "/tasks", pid)[1]["data"]["items"]
    assert all(
        t["priority"] == "critical" and t["labels"] == ["new"] and t["assigned_agent_id"] == AGENT for t in listed
    )
    status, resp = work("POST", "/tasks/bulk", pid, body={"task_ids": ids, "action": "archive"})
    assert resp["data"]["succeeded"] == 3
    assert work("GET", "/tasks", pid)[1]["data"]["items"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"task_ids": [], "action": "archive"},
        {"task_ids": ["x"] * 101, "action": "archive"},
        {"task_ids": ["x"], "action": "delete"},
        {"task_ids": ["x"], "action": "set_priority", "priority": "urgent"},
        {"task_ids": ["x"], "action": "set_priority"},
        {"task_ids": ["x"], "action": "assign", "assigned_agent_id": "agt_" + "c" * 32},
        {"task_ids": ["x"], "action": "transition", "to": "nope"},
        {"task_ids": ["x"], "action": "add_labels"},
        {"task_ids": ["x"], "action": "archive", "priority": "high"},
    ],
)
def test_bulk_validation(aws, body):
    pid = create_project()
    status, resp = work("POST", "/tasks/bulk", pid, body=body)
    assert status == 422, resp


# ---------------------------------------------------------------- list / filters / sort / paging


def _keys(resp):
    return [t["key"] for t in resp[1]["data"]["items"]]


def test_list_filters_and_sort(aws):
    pid = create_project()
    a = create_task(
        pid, title="Login page", priority="low", labels=["ui"], due_date="2027-03-01", repository="Acme/Web"
    )
    b = create_task(pid, title="API auth", priority="critical", type="security", description="token checks")
    c = create_task(pid, title="Docs", priority="high", due_date="2027-01-01", subsystem="docs")
    move(pid, c["task_id"], "planning")
    transition(pid, c["task_id"], "blocked", reason="waiting")
    d = create_task(pid, title="Old", status="planning")
    move(pid, d["task_id"], "cancelled", "archived")
    assert _keys(work("GET", "/tasks", pid, query={"sort": "number"})) == ["TASK-1", "TASK-2", "TASK-3"]
    assert _keys(work("GET", "/tasks", pid, query={"sort": "-number", "include_archived": "true"}))[0] == "TASK-4"
    assert _keys(work("GET", "/tasks", pid, query={"sort": "priority"})) == ["TASK-2", "TASK-3", "TASK-1"]
    assert _keys(work("GET", "/tasks", pid, query={"sort": "due_date"})) == ["TASK-3", "TASK-1", "TASK-2"]
    assert _keys(work("GET", "/tasks", pid, query={"sort": "status"}))[-1] == "TASK-3"
    assert _keys(work("GET", "/tasks", pid))[0] == "TASK-3"  # -updated_at default
    assert _keys(work("GET", "/tasks", pid, query={"status": "blocked"})) == ["TASK-3"]
    assert _keys(work("GET", "/tasks", pid, query={"blocked": "true"})) == ["TASK-3"]
    assert _keys(work("GET", "/tasks", pid, query={"status": "archived"})) == ["TASK-4"]
    assert _keys(work("GET", "/tasks", pid, query={"priority": "critical,high", "sort": "number"})) == [
        "TASK-2",
        "TASK-3",
    ]
    assert _keys(work("GET", "/tasks", pid, query={"type": "security"})) == ["TASK-2"]
    assert _keys(work("GET", "/tasks", pid, query={"label": "ui"})) == ["TASK-1"]
    assert _keys(work("GET", "/tasks", pid, query={"repository": "acme/web"})) == ["TASK-1"]
    assert _keys(work("GET", "/tasks", pid, query={"subsystem": "docs"})) == ["TASK-3"]
    assert _keys(work("GET", "/tasks", pid, query={"q": "token"})) == ["TASK-2"]
    assert _keys(work("GET", "/tasks", pid, query={"q": "task-1"})) == ["TASK-1"]
    assert _keys(work("GET", "/tasks", pid, query={"q": "2"})) == ["TASK-2"]
    assert a and b
    for query in ({"status": "done"}, {"priority": "urgent"}, {"type": "story"}):
        status, body = work("GET", "/tasks", pid, query=query)
        assert status == 400 and body["error"]["code"] == "invalid_filter"
    status, body = work("GET", "/tasks", pid, query={"sort": "title"})
    assert status == 400 and body["error"]["code"] == "invalid_sort"


def test_paging_and_tampered_cursor(aws):
    pid = create_project()
    for i in range(5):
        create_task(pid, title=f"t{i}")
    status, body = work("GET", "/tasks", pid, query={"limit": "2", "sort": "number"})
    assert _keys((status, body)) == ["TASK-1", "TASK-2"] and body["pagination"]["total"] == 5
    seen = _keys((status, body))
    cursor = body["pagination"]["next_cursor"]
    while cursor:
        status, body = work("GET", "/tasks", pid, query={"limit": "2", "sort": "number", "cursor": cursor})
        seen += _keys((status, body))
        cursor = body["pagination"]["next_cursor"]
    assert seen == [f"TASK-{i}" for i in range(1, 6)]
    tampered = base64.urlsafe_b64encode(json.dumps({"v": 1, "t": "off", "p": 10**9}).encode()).decode().rstrip("=")
    wrong_kind = base64.urlsafe_b64encode(json.dumps({"v": 1, "t": "msg", "p": 2}).encode()).decode().rstrip("=")
    for cursor in (tampered, wrong_kind, "!!!", "x" * 600):
        status, body = work("GET", "/tasks", pid, query={"cursor": cursor})
        assert status == 400 and body["error"]["code"] == "invalid_cursor"
    assert work("GET", "/tasks", pid, query={"limit": "101"})[0] == 400
    status, body = dash("GET /v1/tasks", query={"cursor": tampered})
    assert status == 400


def test_account_wide_tasks(aws):
    p1, p2 = create_project(), create_project(name="Second")
    create_task(p1, title="one", assigned_developer="ada")
    t2 = create_task(p2, title="two")
    move(p2, t2["task_id"], "planning")
    pb = create_project("user-b", name="B")
    create_task(pb, "user-b", title="theirs")
    status, body = dash("GET /v1/tasks")
    assert status == 200 and {t["title"] for t in body["data"]["items"]} == {"one", "two"}
    assert [t["title"] for t in dash("GET /v1/tasks", query={"project_id": p2})[1]["data"]["items"]] == ["two"]
    assert [t["title"] for t in dash("GET /v1/tasks", query={"status": "planning"})[1]["data"]["items"]] == ["two"]
    assert [t["title"] for t in dash("GET /v1/tasks", query={"assigned_developer": "ADA"})[1]["data"]["items"]] == [
        "one"
    ]
    assert dash("GET /v1/tasks", query={"project_id": pb})[0] == 404
    assert dash("GET /v1/tasks", query={"project_id": "nope"})[0] == 404
    assert [t["title"] for t in dash("GET /v1/tasks", "user-b")[1]["data"]["items"]] == ["theirs"]


# ---------------------------------------------------------------- isolation


def test_cross_account_isolation_every_task_route(aws):
    pid = create_project()
    tid = create_task(pid)["task_id"]
    create_project("user-b", name="Mine")
    tp = {"taskId": tid}
    calls = [
        ("GET", "/tasks", {}, None),
        ("POST", "/tasks", {}, {"title": "x"}),
        ("POST", "/tasks/bulk", {}, {"task_ids": [tid], "action": "archive"}),
        ("GET", "/tasks/{taskId}", tp, None),
        ("PATCH", "/tasks/{taskId}", tp, {"title": "hijack"}),
        ("POST", "/tasks/{taskId}/transition", tp, {"to": "planning"}),
        ("POST", "/tasks/{taskId}/duplicate", tp, None),
        ("GET", "/tasks/{taskId}/history", tp, None),
        ("GET", "/tasks/{taskId}/comments", tp, None),
        ("POST", "/tasks/{taskId}/comments", tp, {"body": "hi"}),
        ("GET", "/work/settings", {}, None),
        ("PUT", "/work/settings", {}, {"allow_dependency_override": True}),
    ]
    for method, path, params, body in calls:
        status, resp = work(method, path, pid, "user-b", params=params, body=body)
        assert status == 404, (method, path, resp)
    # Malformed / unknown ids inside the owner's own project are 404 too.
    for bad in ("tsk_123", new_id("task"), "../x"):
        assert get(pid, bad)[0] == 404
    assert get(pid, tid)[1]["data"]["title"] == "Implement login"
    assert work("GET", "/tasks", pid)[1]["pagination"]["total"] == 1
