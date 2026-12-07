"""Task ↔ GitHub association (v0.4): linked and detected activity, and a read-only issue draft.

Everything here reads the synchronized GitHub store (``github.store``); nothing calls GitHub
and nothing is written. *Linked* items are the task's own ``pull_requests``/``commits``/
``issues`` lists with their synced state. *Detected* items are pull requests (title or head
branch), commits (message or branch) and branches (name) of the project's tracked
repositories that mention the task key (``TASK-12``, case-insensitive, not ``TASK-123``).
Detected items are only shown; a user links them by editing the task (PATCH lists).

Bounds: at most ``MAX_REPOS`` repositories, and per repository the newest ``MAX_PRS`` pull
requests, ``MAX_COMMITS`` commits and ``MAX_BRANCHES`` branches are examined.

The issue draft (``github-issue-draft``) is a plain-text title/body plus a GitHub
``issues/new`` link with URL-encoded query parameters, so a user can open the issue
themselves; no write permission is needed or used. Secrets are redacted from the text.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlencode

from projects.service import get_project
from qa.defects import redact
from shared.config import get_settings
from shared.platform_keys import acct, num
from shared.responses import ok

from . import common as c
from .requirements import ProjectData, batch_get, plain, safe_https

MAX_REPOS = 20
MAX_PRS = 300
MAX_COMMITS = 500
MAX_BRANCHES = 300
MAX_DETECTED = 50
MAX_URL_BODY = 4000  # characters of body carried in the new-issue link (GitHub truncates long URLs)


def key_pattern(key: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(key)}(?![0-9])", re.IGNORECASE)


def project_repositories(account_id: str, project_id: str, task: dict[str, Any], data: ProjectData) -> list[dict]:
    """Tracked, accessible repositories of the project (plus the task's repository when tracked)."""
    project = get_project(account_id, project_id)
    ids = [str(r) for r in project.get("repository_ids") or []][:MAX_REPOS]
    found = batch_get(acct(account_id), [f"REPO#{int(r)}" for r in ids if r.isdigit()])
    repos: dict[str, dict[str, Any]] = {}
    for item in found.values():
        if item.get("account_id") == account_id and item.get("tracked") and item.get("access", "active") == "active":
            repos[str(item.get("repo_id"))] = item
    extra = data.repo(task.get("repository"))
    if extra and len(repos) < MAX_REPOS:
        repos.setdefault(str(extra.get("repo_id")), extra)
    return list(repos.values())


def _pr_entry(repo_name: str, pr: dict[str, Any]) -> dict[str, Any]:
    merged = bool(pr.get("merged"))
    return {
        "repository": repo_name,
        "number": int(pr["number"]),
        "title": pr.get("title"),
        "state": "merged" if merged else pr.get("state"),
        "merged": merged,
        "branch": pr.get("head_ref"),
        "url": safe_https(pr.get("html_url")),
        "updated_at": pr.get("updated_at"),
    }


def _commit_entry(repo_name: str, commit: dict[str, Any]) -> dict[str, Any]:
    return {
        "repository": repo_name,
        "sha": commit.get("sha"),
        "message": commit.get("message"),
        "branch": commit.get("branch"),
        "url": safe_https(commit.get("html_url")),
        "committed_at": commit.get("committed_at"),
    }


def task_github(account_id: str, project_id: str, task_id: str) -> dict[str, Any]:
    from github import store

    from . import tasks

    task = tasks.get_task(account_id, project_id, task_id)
    data = ProjectData(account_id, project_id)
    notes: list[str] = []

    # Linked items with their synchronized state.
    linked_prs = []
    for pr in data.task_pull_requests(task):
        entry = {k: pr.get(k) for k in ("repository", "number", "title", "state", "merged", "url", "synced")}
        linked_prs.append(entry)
        if pr.get("note"):
            notes.append(pr["note"])
    linked_commits = []
    for ref in (task.get("commits") or [])[:100]:
        if not isinstance(ref, dict) or not ref.get("sha"):
            continue
        entry: dict[str, Any] = {"repository": ref.get("repository"), "sha": ref["sha"], "synced": False}
        repo = data.repo(ref.get("repository"))
        if repo:
            sha = str(ref["sha"]).lower()
            rid = int(repo["repo_id"])
            commit = store.get_entity(account_id, rid, f"COMMIT#{sha}") if len(sha) == 40 else None
            if commit is None and len(sha) < 40:
                matches = store.query_prefix(account_id, rid, f"COMMIT#{sha}", cap=2)
                commit = matches[0] if len(matches) == 1 else None
            if commit:
                entry.update({**_commit_entry(str(repo["full_name"]), commit), "synced": True})
        linked_commits.append(entry)
    linked_issues = []
    for ref in (task.get("issues") or [])[:50]:
        if not isinstance(ref, dict) or ref.get("number") is None:
            continue
        entry = {"repository": ref.get("repository"), "number": int(ref["number"]), "synced": False}
        repo = data.repo(ref.get("repository"))
        issue = store.get_entity(account_id, int(repo["repo_id"]), f"ISSUE#{num(int(ref['number']))}") if repo else None
        if issue:
            entry.update(
                {
                    "title": issue.get("title"),
                    "state": issue.get("state"),
                    "url": safe_https(issue.get("html_url")),
                    "synced": True,
                }
            )
        linked_issues.append(entry)

    # Detection over the project's tracked repositories (read-only, bounded).
    pattern = key_pattern(str(task.get("key") or ""))
    linked_pr_keys = {(str(p.get("repository") or "").lower(), int(p["number"])) for p in linked_prs}
    linked_shas = {str(cm.get("sha") or "").lower() for cm in linked_commits}
    detected: dict[str, list[dict[str, Any]]] = {"pull_requests": [], "commits": [], "branches": []}
    repos = project_repositories(account_id, project_id, task, data) if task.get("key") else []
    if not repos:
        notes.append("The project has no tracked GitHub repositories with synchronized data.")
    for repo in repos:
        rid = int(repo["repo_id"])
        name = str(repo.get("full_name"))
        for pr in store.query_prefix(account_id, rid, "PR#", cap=MAX_PRS):
            if (name.lower(), int(pr.get("number", 0))) in linked_pr_keys:
                continue
            if pattern.search(str(pr.get("title") or "")) or pattern.search(str(pr.get("head_ref") or "")):
                detected["pull_requests"].append(_pr_entry(name, pr))
        for commit in store.query_prefix(account_id, rid, "COMMIT#", cap=MAX_COMMITS):
            sha = str(commit.get("sha") or "").lower()
            if not sha or any(sha.startswith(s) for s in linked_shas if len(s) >= 7):
                continue
            if pattern.search(str(commit.get("message") or "")) or pattern.search(str(commit.get("branch") or "")):
                detected["commits"].append(_commit_entry(name, commit))
        for branch in store.query_prefix(account_id, rid, "BRANCH#", cap=MAX_BRANCHES):
            if branch.get("deleted"):
                continue
            if pattern.search(str(branch.get("name") or "")):
                detected["branches"].append({"repository": name, "name": branch.get("name")})
    detected["pull_requests"].sort(key=lambda p: p.get("updated_at") or "", reverse=True)
    detected["commits"].sort(key=lambda cm: cm.get("committed_at") or "", reverse=True)
    for kind in detected:
        detected[kind] = detected[kind][:MAX_DETECTED]
    if any(detected.values()):
        notes.append("Detected items mention the task key; they are not linked until a user links them.")
    return plain(
        {
            "linked": {"pull_requests": linked_prs, "commits": linked_commits, "issues": linked_issues},
            "detected": detected,
            "repositories_synced": bool(repos),
            "repositories": [str(r.get("full_name")) for r in repos],
            "notes": notes,
        }
    )


# ---------------------------------------------------------------- issue draft


def _clip(value: Any, limit: int) -> str:
    text = redact(str(value or "").strip())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def issue_draft(account_id: str, project_id: str, task_id: str) -> dict[str, Any]:
    from . import tasks

    task = plain(tasks.get_task(account_id, project_id, task_id))
    key = task.get("key") or "TASK"
    title = _clip(f"[{key}] {task.get('title') or ''}", 240)
    lines = [
        f"Midnight Labs task {key}",
        f"Type: {task.get('type')}",
        f"Priority: {task.get('priority')}",
        f"Status: {task.get('status')}",
    ]
    for label, name in (("Severity", "severity"), ("Target branch", "target_branch"), ("Due date", "due_date")):
        if task.get(name):
            lines.append(f"{label}: {_clip(task[name], 200)}")
    if task.get("description"):
        lines += ["", "Description:", _clip(task["description"], 6000)]
    criteria = task.get("acceptance_criteria") or []
    if criteria:
        lines += ["", "Acceptance criteria:"]
        lines += [f"- {_clip(cr.get('text'), 500)}" for cr in criteria[:50] if isinstance(cr, dict)]
    body = "\n".join(lines)[:20000]
    labels = [str(task.get("type"))] if task.get("type") else []
    labels += [str(label) for label in (task.get("labels") or [])[:10] if str(label) not in labels]
    repository = task.get("repository")
    if not repository:
        data = ProjectData(account_id, project_id)
        repos = project_repositories(account_id, project_id, task, data)
        repository = str(repos[0].get("full_name")) if repos else None
    out: dict[str, Any] = {"title": title, "body": body, "labels": labels, "repository": repository}
    if repository and c.REPO_FULL_NAME_RE.match(repository):
        query = {"title": title, "body": body[:MAX_URL_BODY]}
        if labels:
            query["labels"] = ",".join(labels)
        base = get_settings().github_web_url.rstrip("/")
        out["new_issue_url"] = f"{base}/{repository}/issues/new?" + urlencode(query, quote_via=quote)
    else:
        out["new_issue_url"] = None
    return out


# ---------------------------------------------------------------- routes


def github_route(ctx):
    return ok(task_github(ctx.account_id, ctx.path("projectId"), ctx.path("taskId")))


def issue_draft_route(ctx):
    return ok(issue_draft(ctx.account_id, ctx.path("projectId"), ctx.path("taskId")))


ROUTES = {
    "GET /v1/projects/{projectId}/tasks/{taskId}/github": github_route,
    "GET /v1/projects/{projectId}/tasks/{taskId}/github-issue-draft": issue_draft_route,
}

__all__ = ["ROUTES", "issue_draft", "key_pattern", "task_github"]
