"""Task GitHub association: linked state, read-only detection by task key, and the issue draft."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from work_helpers import create_project, create_task, work

from backend_helpers import dash
from shared import db
from shared.platform_keys import acct, repo_partition

SHA_DETECTED = "d" * 40
SHA_LINKED = "e" * 40
SHA_OTHER = "f" * 40


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def put(pk, sk, account, **fields):
    db.platform_table().put_item(Item={"pk": pk, "sk": sk, "account_id": account, **fields})


def seed_repo(account, project_id, repo_id=101, full_name="acme/web", *, link=True):
    put(acct(account), f"REPO#{repo_id}", account, repo_id=repo_id, full_name=full_name, tracked=True, access="active")
    if link:
        db.platform_table().update_item(
            Key={"pk": acct(account), "sk": f"PROJECT#{project_id}"},
            UpdateExpression="ADD repository_ids :r",
            ExpressionAttributeValues={":r": {str(repo_id)}},
        )


def seed_activity(account, repo_id=101):
    rp = repo_partition(account, repo_id)
    prs = [
        (7, "TASK-1: login form", "feature/login", False, "open"),
        (8, "UI polish", "feature/task-1-ui", True, "closed"),
        (9, "TASK-12 unrelated", "feature/other", False, "open"),
        (10, "Linked already TASK-1", "feature/linked", True, "closed"),
    ]
    for number, title, ref, merged, state in prs:
        put(
            rp,
            f"PR#{number:010d}",
            account,
            number=number,
            title=title,
            head_ref=ref,
            merged=merged,
            state=state,
            html_url=f"https://github.com/acme/web/pull/{number}",
            updated_at=f"2026-12-0{number % 9 + 1}T00:00:00Z",
        )
    put(rp, f"COMMIT#{SHA_DETECTED}", account, sha=SHA_DETECTED, message="Fix task-1 validation", branch="main")
    put(rp, f"COMMIT#{SHA_LINKED}", account, sha=SHA_LINKED, message="TASK-1 initial", branch="main")
    put(rp, f"COMMIT#{SHA_OTHER}", account, sha=SHA_OTHER, message="TASK-10 and TASK-100", branch="main")
    put(rp, "BRANCH#feature/task-1-ui", account, name="feature/task-1-ui", deleted=False)
    put(rp, "BRANCH#feature/TASK-1-old", account, name="feature/TASK-1-old", deleted=True)
    put(rp, "ISSUE#0000000003", account, number=3, title="Login broken", state="open")


def github(pid, task_id, sub="user-a"):
    return work("GET", "/tasks/{taskId}/github", pid, sub, params={"taskId": task_id})


def draft(pid, task_id, sub="user-a"):
    return work("GET", "/tasks/{taskId}/github-issue-draft", pid, sub, params={"taskId": task_id})


def test_linked_and_detected_activity(aws):
    pid = create_project()
    account = account_of()
    seed_repo(account, pid)
    seed_activity(account)
    task = create_task(
        pid,
        pull_requests=[{"repository": "acme/web", "number": 10}, {"repository": "acme/gone", "number": 1}],
        commits=[{"repository": "acme/web", "sha": SHA_LINKED[:7]}],
        issues=[{"repository": "acme/web", "number": 3}],
    )
    assert task["key"] == "TASK-1"
    before = dict(task)
    status, body = github(pid, task["task_id"])
    assert status == 200, body
    data = body["data"]
    assert data["repositories_synced"] is True and data["repositories"] == ["acme/web"]
    linked_prs = {p["number"]: p for p in data["linked"]["pull_requests"]}
    assert linked_prs[10]["state"] == "merged" and linked_prs[10]["synced"] is True
    assert linked_prs[1]["synced"] is False
    assert data["linked"]["commits"][0]["message"] == "TASK-1 initial"
    assert data["linked"]["issues"][0]["title"] == "Login broken"
    detected = data["detected"]
    assert sorted(p["number"] for p in detected["pull_requests"]) == [7, 8]  # not 9 (TASK-12) nor linked 10
    assert [cm["sha"] for cm in detected["commits"]] == [SHA_DETECTED]
    assert detected["branches"] == [{"repository": "acme/web", "name": "feature/task-1-ui"}]
    # Detection is read-only: the task's links are unchanged.
    status, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]})
    assert body["data"]["pull_requests"] == before["pull_requests"]
    assert body["data"]["version"] == before["version"]


def test_no_repositories(aws):
    pid = create_project()
    task = create_task(pid)
    status, body = github(pid, task["task_id"])
    assert status == 200
    assert body["data"]["repositories_synced"] is False
    assert body["data"]["detected"] == {"pull_requests": [], "commits": [], "branches": []}


def test_other_accounts_repositories_are_never_read(aws):
    pid = create_project("user-a")
    task = create_task(pid)
    dash("GET /v1/account", "user-b")
    other = account_of("user-b")
    # Same repo id, other account: must not leak into user-a's detection even if the project lists it.
    seed_repo(other, "unused", link=False)
    seed_activity(other)
    db.platform_table().update_item(
        Key={"pk": acct(account_of()), "sk": f"PROJECT#{pid}"},
        UpdateExpression="ADD repository_ids :r",
        ExpressionAttributeValues={":r": {"101"}},
    )
    status, body = github(pid, task["task_id"])
    assert status == 200
    assert body["data"]["repositories_synced"] is False
    assert body["data"]["detected"]["pull_requests"] == []


def test_issue_draft_plain_text_and_url(aws):
    pid = create_project()
    account = account_of()
    seed_repo(account, pid)
    task = create_task(
        pid,
        title="Login fails <script>",
        description="Steps: sign in\ntoken=ghp_abcdefghijklmnopqrstuvwxyz0123",
        acceptance_criteria=[{"text": "User can sign in"}],
        labels=["auth"],
        type="bug",
    )
    status, body = draft(pid, task["task_id"])
    assert status == 200, body
    data = body["data"]
    assert data["title"] == "[TASK-1] Login fails <script>"
    assert "ghp_" not in data["body"] and "[redacted]" in data["body"]
    assert "- User can sign in" in data["body"] and "**" not in data["body"] and "###" not in data["body"]
    assert data["labels"] == ["bug", "auth"] and data["repository"] == "acme/web"
    parts = urlsplit(data["new_issue_url"])
    assert parts.scheme == "https" and parts.path == "/acme/web/issues/new"
    query = parse_qs(parts.query)
    assert query["title"] == [data["title"]] and query["labels"] == ["bug,auth"]
    assert query["body"][0] == data["body"]
    assert " " not in data["new_issue_url"] and "<" not in data["new_issue_url"]


def test_issue_draft_without_repository(aws):
    pid = create_project()
    task = create_task(pid)
    status, body = draft(pid, task["task_id"])
    assert status == 200 and body["data"]["new_issue_url"] is None and body["data"]["repository"] is None


def test_cross_account_access_is_404(aws):
    pid = create_project("user-a")
    task = create_task(pid)
    dash("GET /v1/account", "user-b")
    assert github(pid, task["task_id"], "user-b")[0] == 404
    assert draft(pid, task["task_id"], "user-b")[0] == 404
    own = create_project("user-b", name="B")
    assert github(own, task["task_id"], "user-b")[0] == 404
    assert draft(own, task["task_id"], "user-b")[0] == 404
    assert github(own, "bad-id", "user-b")[0] == 404
