"""Integration engine: GitHub Issues (read-only, over the synchronized GitHub store) -> tasks."""

from __future__ import annotations

from work_helpers import create_project, work

from backend_helpers import dash
from github import store as gh_store
from integrations.providers import registry
from integrations.providers.base import ProviderError

REPO_ID = 555001


def _issue(number: int, title: str, state: str = "open", labels=(), updated="2026-12-01T10:00:00Z") -> dict:
    return {
        "number": number,
        "title": title,
        "state": state,
        "user": {"login": "qa"},
        "labels": [{"name": n} for n in labels],
        "assignees": [{"login": "dev1"}],
        "comments": 0,
        "created_at": "2026-11-01T10:00:00Z",
        "updated_at": updated,
        "closed_at": None if state == "open" else updated,
        "html_url": f"https://github.com/acme/app/issues/{number}",
    }


def _setup(sub: str = "user-a", repo_id: int = REPO_ID) -> tuple[str, str]:
    pid = create_project(sub, f"Issues {sub}")
    account_id = dash("GET /v1/account", sub)[1]["data"]["account_id"]
    repo = {
        "id": repo_id,
        "name": "app",
        "full_name": "acme/app",
        "owner": {"login": "acme"},
        "html_url": "https://github.com/acme/app",
    }
    gh_store.save_repository(account_id, repo, 99, tracked=True, access="active")
    gh_store.save_issue(account_id, repo_id, _issue(1, "Crash on login", labels=("bug",)))
    gh_store.save_issue(
        account_id, repo_id, _issue(2, "Add dark mode", labels=("enhancement",), updated="2026-12-02T10:00:00Z")
    )
    gh_store.save_issue(account_id, repo_id, _issue(3, "Old closed issue", state="closed"))
    gh_store.save_issue(account_id, repo_id, {**_issue(4, "A pull request"), "pull_request": {"url": "x"}})
    status, body = dash(
        "PUT /v1/projects/{projectId}/repositories/{repoId}",
        sub,
        path_params={"projectId": pid, "repoId": str(repo_id)},
    )
    assert status == 200, body
    return pid, account_id


def _list(pid: str, sub: str = "user-a", **query):
    return dash("GET /v1/projects/{projectId}/github-issues", sub, path_params={"projectId": pid}, query=query or None)


def _import(pid: str, numbers: list[int], sub: str = "user-a", repo_id: int = REPO_ID):
    return dash(
        "POST /v1/projects/{projectId}/tasks/import/github-issues",
        sub,
        path_params={"projectId": pid},
        body={"repo_id": repo_id, "numbers": numbers},
    )


def test_list_issues_with_link_state(aws):
    pid, _ = _setup()
    status, body = _list(pid)
    assert status == 200
    rows = body["data"]["items"]
    assert [r["number"] for r in rows] == [2, 1]  # open by default, newest first; PRs excluded
    assert rows[0]["repository"] == "acme/app" and rows[0]["linked_task"] is None
    assert rows[1]["labels"] == ["bug"] and rows[1]["url"] == "https://github.com/acme/app/issues/1"
    status, body = _list(pid, state="all")
    assert [r["number"] for r in body["data"]["items"]] == [2, 3, 1]
    status, body = _list(pid, q="dark")
    assert [r["number"] for r in body["data"]["items"]] == [2]
    status, body = _list(pid, repo_id="123")
    assert status == 404


def test_import_issues_as_tasks_is_deduplicated(aws):
    pid, _account_id = _setup()
    status, body = _import(pid, [1, 2, 99])
    assert status == 200, body
    result = body["data"]
    assert [c["number"] for c in result["created"]] == [1, 2]
    assert result["skipped"] == [{"number": 99, "reason": "not_found"}]
    task_id = result["created"][0]["task_id"]
    task = work("GET", "/tasks/{taskId}", pid, params={"taskId": task_id})[1]["data"]
    assert task["title"] == "Crash on login" and task["type"] == "bug" and task["labels"] == ["bug"]
    assert task["issues"] == [{"repository": "acme/app", "number": 1}]
    assert task["external_refs"][0]["provider"] == "github_issues"
    assert task["status"] == "backlog"  # importing never moves a task further
    # importing again (retry / double click) never duplicates
    status, body = _import(pid, [1, 2])
    assert body["data"]["created"] == [] and [e["number"] for e in body["data"]["existing"]] == [1, 2]
    status, tasks = work("GET", "/tasks", pid)
    data = tasks["data"]
    assert len(data["items"] if isinstance(data, dict) else data) == 2
    rows = {r["number"]: r for r in _list(pid, state="all")[1]["data"]["items"]}
    assert rows[1]["linked_task"]["task_id"] == task_id and rows[3]["linked_task"] is None
    # an issue already linked to a task by a user counts as existing too
    status, created = work(
        "POST", "/tasks", pid, body={"title": "Manual", "issues": [{"repository": "acme/app", "number": 3}]}
    )
    assert status == 201, created
    status, body = _import(pid, [3])
    assert body["data"]["existing"][0]["task_id"] == created["data"]["task_id"]


def test_import_validation(aws):
    pid, _ = _setup()
    assert _import(pid, [])[0] == 422
    assert _import(pid, list(range(1, 60)))[0] == 422
    assert _import(pid, ["1"])[0] == 422
    assert _import(pid, [1], repo_id=42)[0] == 404


def test_github_issues_cross_account(aws):
    pid, _ = _setup()
    create_project("user-b", "B")
    assert _list(pid, "user-b")[0] == 404
    assert _import(pid, [1], "user-b")[0] == 404
    # user-b cannot import user-a's repository into their own project
    pid_b = create_project("user-b", "B2")
    status, _ = _import(pid_b, [1], "user-b")
    assert status == 404


def test_read_only_adapter(aws):
    _pid, account_id = _setup()
    adapter = registry.adapter_for("github_issues", account_id)
    assert adapter.discover_capabilities() == ["read"]
    items = adapter.list_items(str(REPO_ID))
    assert {i.number for i in items} == {1, 2, 3}
    assert adapter.get_item(f"{REPO_ID}:1").title == "Crash on login"
    for call in (
        lambda: adapter.create_item(str(REPO_ID), {"title": "x"}),
        lambda: adapter.update_item(f"{REPO_ID}:1", {"title": "x"}),
        lambda: adapter.add_comment(f"{REPO_ID}:1", "x"),
    ):
        try:
            call()
        except ProviderError as exc:
            assert exc.code == "unsupported"
        else:  # pragma: no cover
            raise AssertionError("writes must be unsupported")
    other = registry.adapter_for("github_issues", "acct_" + "0" * 32)
    try:
        other.get_item(f"{REPO_ID}:1")
    except ProviderError as exc:
        assert exc.code == "not_found"
