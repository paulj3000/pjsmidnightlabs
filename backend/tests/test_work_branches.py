"""Task ↔ Git branch associations (v0.5.1): CRUD and validation, job/GitHub population, warnings, isolation."""

from __future__ import annotations

from work_helpers import create_project, create_task, transition, work

from backend_helpers import dash
from execution_helpers import (
    approve,
    claim,
    complete,
    create_agent_profile,
    create_job,
    job_call,
    make_task,
    second_host,
    setup_env,
)

AGENT = "agt_" + "a" * 32
AGENT_2 = "agt_" + "b" * 32


def seed_agent(agent_id, name, sub="user-a"):
    from accounts.service import find_account_id_for_user
    from shared import db

    db.agents_table().put_item(
        Item={"account_id": find_account_id_for_user(sub), "agent_id": agent_id, "agent_name": name}
    )


def patch(pid, task_id, body, sub="user-a"):
    return work("PATCH", "/tasks/{taskId}", pid, sub, params={"taskId": task_id}, body=body)


def branches(pid, task_id, sub="user-a"):
    return work("GET", "/tasks/{taskId}/branches", pid, sub, params={"taskId": task_id})


def codes(warnings):
    return sorted({w["code"] for w in warnings})


# ---------------------------------------------------------------- CRUD / validation


def test_new_and_legacy_tasks_read_an_empty_list(aws):
    pid = create_project()
    assert create_task(pid)["branches"] == []
    from accounts.service import find_account_id_for_user

    legacy = make_task(find_account_id_for_user("user-a"), pid)  # stored without the field
    status, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": legacy["task_id"]})
    assert status == 200 and body["data"]["branches"] == []


def test_user_edits_are_validated_and_deduplicated(aws):
    pid = create_project()
    task = create_task(pid)
    entries = [
        {"repository": "acme/app", "branch": "feature/login", "base_branch": "main", "source": "job"},
        {"repository": "ACME/app", "branch": "feature/login", "worktree_id": "wt-1"},
        {"repository": "acme/api", "branch": "fix/token"},
    ]
    status, body = patch(pid, task["task_id"], {"branches": entries})
    assert status == 200, body
    stored = body["data"]["branches"]
    assert len(stored) == 2
    login = stored[0]
    assert login["source"] == "user"  # a client cannot claim another source
    assert login["base_branch"] == "main" and login["worktree_id"] == "wt-1" and login["added_at"]
    history = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": task["task_id"]})[1]["data"]["items"]
    assert history[0]["type"] == "link" and "branches" in history[0]["changes"]

    bad = [
        ({"branches": [{"repository": "nope", "branch": "x"}]}, "branches[0].repository"),
        ({"branches": [{"repository": "a/b"}]}, "branches[0].branch"),
        ({"branches": [{"repository": "a/b", "branch": "../evil"}]}, "branches[0].branch"),
        ({"branches": [{"repository": "a/b", "branch": "x", "job_ids": ["job_1"]}]}, "branches[0].job_ids"),
        ({"branches": [{"repository": "a/b", "branch": "x", "extra": 1}]}, "branches[0]"),
        ({"branches": [{"repository": "a/b", "branch": f"b{i}"} for i in range(21)]}, "branches"),
        ({"branches": [{"repository": "a/b", "branch": "x", "job_ids": ["job_" + "0" * 26]}]}, "branches[0].job_ids"),
    ]
    for payload, field in bad:
        status, body = patch(pid, task["task_id"], payload)
        assert status == 422, (payload, body)
        assert field in {d["field"] for d in body["error"]["details"]}, body
    status, body = patch(pid, task["task_id"], {"branches": None})
    assert status == 200 and body["data"]["branches"] == []


def test_add_and_remove_routes(aws):
    pid = create_project()
    task = create_task(pid)
    path = "/tasks/{taskId}/branches"
    status, body = work("POST", path, pid, params={"taskId": task["task_id"]}, body={"repository": "acme/app"})
    assert status == 422
    body_in = {"repository": "acme/app", "branch": "feature/x", "base_branch": "main"}
    status, body = work("POST", path, pid, params={"taskId": task["task_id"]}, body=body_in)
    assert status == 200, body
    assert [e["branch"] for e in body["data"]["items"]] == ["feature/x"]
    assert body["data"]["items"][0]["source"] == "user"
    status, body = work(
        "POST",
        path + "/remove",
        pid,
        params={"taskId": task["task_id"]},
        body={"repository": "acme/app", "branch": "y"},
    )
    assert status == 404
    status, body = work(
        "POST",
        path + "/remove",
        pid,
        params={"taskId": task["task_id"]},
        body={"repository": "ACME/app", "branch": "feature/x"},
    )
    assert status == 200 and body["data"]["items"] == []


def test_branches_are_tenant_isolated(aws):
    pid = create_project()
    task = create_task(pid)
    dash("GET /v1/account", "user-b")
    assert branches(pid, task["task_id"], "user-b")[0] == 404
    assert work("GET", "/branches", pid, "user-b")[0] == 404
    status, _ = work("POST", "/tasks/{taskId}/branches", pid, "user-b", params={"taskId": task["task_id"]}, body={})
    assert status == 404


def test_job_ids_from_another_account_are_rejected(aws):
    env_b = setup_env("user-b")
    job_b = create_job(env_b, "user-b")
    pid = create_project()
    task = create_task(pid)
    payload = {"branches": [{"repository": "acme/app", "branch": "x", "job_ids": [job_b["job_id"]]}]}
    status, body = patch(pid, task["task_id"], payload)
    assert status == 422 and body["error"]["details"][0]["field"] == "branches[0].job_ids"


# ---------------------------------------------------------------- population from jobs / GitHub


def test_job_creation_and_completion_record_the_branch_and_worktree(aws):
    env = setup_env()
    job = create_job(env, base_branch="main")
    data = branches(env["project_id"], env["task"]["task_id"])[1]["data"]
    entry = data["items"][0]
    assert entry["source"] == "job" and entry["repository"] == "acme/app"
    assert entry["branch"] == job["target_branch"] and entry["base_branch"] == "main"
    assert entry["job_ids"] == [job["job_id"]]
    approve(job)
    assert job_call("POST", "/dispatch", job["job_id"], body={})[0] == 200
    assignment = claim(env["credential"])[0]
    tree = {"worktree_id": "wt_login", "repository_ref": "app", "branch": job["target_branch"], "dirty": False}
    status, body = complete(env["credential"], assignment, worktree=tree, branch=job["target_branch"])
    assert status == 200, body
    data = branches(env["project_id"], env["task"]["task_id"])[1]["data"]
    entry = data["items"][0]
    assert entry["worktree_id"] == "wt_login" and entry["job_ids"] == [job["job_id"]]
    assert entry["jobs"][0]["status"] == "completed"


def test_sync_from_github_adds_detected_branches(aws, monkeypatch):
    from work import task_github

    pid = create_project()
    task = create_task(pid)
    detected = {
        "linked": {},
        "detected": {
            "branches": [{"repository": "acme/app", "name": "feature/task-1-login"}],
            "pull_requests": [{"repository": "acme/app", "branch": "fix/task-1", "number": 4}],
            "commits": [],
        },
    }
    monkeypatch.setattr(task_github, "task_github", lambda *a: detected)
    path = "/tasks/{taskId}/branches/sync-github"
    status, body = work("POST", path, pid, params={"taskId": task["task_id"]}, body={})
    assert status == 200, body
    assert body["data"]["added"] == 2
    assert {e["source"] for e in body["data"]["items"]} == {"github"}
    status, body = work("POST", path, pid, params={"taskId": task["task_id"]}, body={})
    assert body["data"]["added"] == 0  # idempotent


# ---------------------------------------------------------------- warnings


def test_development_task_without_branch_warning(aws):
    pid = create_project()
    task = create_task(pid, status="ready_for_development")
    assert transition(pid, task["task_id"], "in_development")[0] == 200
    data = branches(pid, task["task_id"])[1]["data"]
    assert codes(data["warnings"]) == ["development_task_without_branch"]
    patch(pid, task["task_id"], {"branches": [{"repository": "acme/app", "branch": "feature/a"}]})
    assert branches(pid, task["task_id"])[1]["data"]["warnings"] == []


def test_multiple_agents_on_the_same_branch(aws):
    pid = create_project()
    seed_agent(AGENT, "builder")
    seed_agent(AGENT_2, "reviewer")
    entry = [{"repository": "acme/app", "branch": "feature/shared"}]
    a = create_task(pid, assigned_agent_id=AGENT, branches=entry)
    b = create_task(pid, assigned_agent_id=AGENT_2, branches=entry)
    warnings = branches(pid, a["task_id"])[1]["data"]["warnings"]
    assert codes(warnings) == ["branch_multiple_agents"]
    assert sorted(warnings[0]["task_ids"]) == sorted([a["task_id"], b["task_id"]])
    project = work("GET", "/branches", pid)[1]["data"]
    row = project["items"][0]
    assert row["branch"] == "feature/shared" and len(row["tasks"]) == 2
    assert codes(row["warnings"]) == ["branch_multiple_agents"]
    assert project["warning_counts"]["branch_multiple_agents"] == 1


def test_multiple_active_jobs_on_one_worktree(aws):
    env = setup_env()
    second_host(env)
    other = create_agent_profile("user-a", env["project_id"], env["execution"]["execution_profile_id"], name="B")
    first = create_job(env, target_branch="feature/same")
    approve(first)
    other_task = make_task(env["account_id"], env["project_id"])
    second = create_job({**env, "agent": other}, task=other_task, target_branch="feature/same")
    approve(second)
    assert job_call("POST", "/dispatch", first["job_id"], body={})[0] == 200
    assert job_call("POST", "/dispatch", second["job_id"], body={})[0] == 200
    project = work("GET", "/branches", env["project_id"])[1]["data"]
    found = codes(project["warnings"])
    assert "worktree_multiple_active_jobs" in found and "branch_multiple_agents" in found
    tree = next(w for w in project["warnings"] if w["code"] == "worktree_multiple_active_jobs")
    assert sorted(tree["job_ids"]) == sorted([first["job_id"], second["job_id"]])


def test_completed_job_with_uncommitted_changes(aws):
    env = setup_env()
    job = create_job(env)
    approve(job)
    job_call("POST", "/dispatch", job["job_id"], body={})
    assignment = claim(env["credential"])[0]
    tree = {"worktree_id": "wt_1", "repository_ref": "app", "dirty": True, "uncommitted_files": 3}
    assert complete(env["credential"], assignment, worktree=tree)[0] == 200
    data = branches(env["project_id"], env["task"]["task_id"])[1]["data"]
    warning = next(w for w in data["warnings"] if w["code"] == "job_uncommitted_changes")
    assert "3 uncommitted file(s)" in warning["message"] and warning["job_ids"] == [job["job_id"]]
    assert data["items"][0]["jobs"][0]["uncommitted_files"] == 3


def test_task_branch_conflicting_with_the_approved_job(aws):
    env = setup_env()
    job = create_job(env, target_branch="feature/approved")
    approve(job)
    pid, tid = env["project_id"], env["task"]["task_id"]
    assert codes(branches(pid, tid)[1]["data"]["warnings"]) == []
    status, body = patch(pid, tid, {"branches": [{"repository": "acme/app", "branch": "feature/renamed"}]})
    assert status == 200, body
    warnings = branches(pid, tid)[1]["data"]["warnings"]
    conflict = next(w for w in warnings if w["code"] == "branch_conflicts_with_execution")
    assert "feature/approved is not one of the task's branches" in conflict["message"]
    assert conflict["job_ids"] == [job["job_id"]]
