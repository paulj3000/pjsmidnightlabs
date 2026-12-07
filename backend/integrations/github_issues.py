"""GitHub issues of a project's repositories, and importing them as tasks (contract §10).

Read-only, from the *already synchronized* GitHub store (``ISSUE#`` items kept by the
GitHub Manager): no GitHub API call and no new GitHub App permission. Importing is
deduplicated per project with a conditional ``XRES`` claim
(``XRES#github_issues#issue#<project_id>:<repo_id>:<number>``) and by the task's
``issues`` links, so retries and concurrent requests never create duplicate tasks.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity
from github import store as gh_store
from qa.common import Issues, body_object, require_project
from shared.errors import ApiError, not_found
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.platform_keys import num
from shared.responses import ok
from shared.timeutil import now_iso
from work import tasks as work_tasks
from work.common import TASK_TYPES

from . import store, taskbridge
from .keys import integ_partition, xres_sk
from .providers.github_issues import MAX_ISSUES_PER_REPO

PSEUDO_CONNECTION = "github_issues"
MAX_IMPORT = 50
MAX_ROWS = 5000
LABEL_TYPES = {"bug": "bug", "documentation": "documentation", "docs": "documentation", "enhancement": "enhancement"}


def _external_id(project_id: str, repo_id: int, number: int) -> str:
    return f"{project_id}:{int(repo_id)}:{int(number)}"


def _repos(account_id: str, project: dict[str, Any]) -> dict[int, dict[str, Any]]:
    from github.service import get_repository_item

    out: dict[int, dict[str, Any]] = {}
    for repo_id in project.get("repository_ids") or []:
        try:
            item = get_repository_item(account_id, repo_id)
        except ApiError:  # an unlinked/removed repository simply has no issues
            continue
        out[int(item["repo_id"])] = item
    return out


def _task_index(account_id: str, project_id: str) -> tuple[dict[str, dict], dict[tuple[str, int], str]]:
    tasks = work_tasks.load_tasks(account_id, project_id)
    by_id = {t["task_id"]: t for t in tasks}
    by_issue: dict[tuple[str, int], str] = {}
    for task in tasks:
        for issue in task.get("issues") or []:
            try:
                by_issue.setdefault((str(issue["repository"]).lower(), int(issue["number"])), task["task_id"])
            except (KeyError, TypeError, ValueError):
                continue
    return by_id, by_issue


def _imports(account_id: str, project_id: str) -> dict[tuple[int, int], dict[str, Any]]:
    prefix = f"XRES#{PSEUDO_CONNECTION}#issue#{project_id}:"
    out: dict[tuple[int, int], dict[str, Any]] = {}
    for item in store.load_prefix(account_id, prefix):
        try:
            _, repo_id, number = str(item["external_id"]).split(":")
            out[(int(repo_id), int(number))] = item
        except (KeyError, ValueError):
            continue
    return out


def _linked(task: dict[str, Any] | None) -> dict[str, Any] | None:
    if not task:
        return None
    return {"task_id": task["task_id"], "key": task.get("key"), "status": task.get("status")}


def list_issues(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    project = require_project(account_id, project_id)
    repos = _repos(account_id, project)
    repo_filter = params.get("repo_id")
    if repo_filter:
        if not repo_filter.isdigit() or int(repo_filter) not in repos:
            raise not_found("Repository not found.")
        repos = {int(repo_filter): repos[int(repo_filter)]}
    state = params.get("state") or "open"
    q = (params.get("q") or "").strip().lower()[:200]
    linked_filter = params.get("linked")
    limit = parse_limit(params.get("limit"))
    offset = decode_offset_cursor(params.get("cursor"), MAX_ROWS)
    by_id, by_issue = _task_index(account_id, project_id)
    imports = _imports(account_id, project_id)
    rows: list[dict[str, Any]] = []
    for repo_id, repo in repos.items():
        for issue in gh_store.query_prefix(account_id, repo_id, "ISSUE#", cap=MAX_ISSUES_PER_REPO):
            if state != "all" and issue.get("state") != state:
                continue
            if q and q not in str(issue.get("title") or "").lower() and q != str(issue.get("number")):
                continue
            number = int(issue["number"])
            task_id = (imports.get((repo_id, number)) or {}).get("task_id") or by_issue.get(
                (str(repo.get("full_name") or "").lower(), number)
            )
            linked = _linked(by_id.get(task_id) if task_id else None)
            if (linked_filter == "true" and not linked) or (linked_filter == "false" and linked):
                continue
            rows.append(
                {
                    "repo_id": repo_id,
                    "repository": repo.get("full_name"),
                    "number": number,
                    "title": issue.get("title") or "",
                    "state": issue.get("state"),
                    "labels": list(issue.get("labels") or []),
                    "assignees": list(issue.get("assignees") or []),
                    "url": issue.get("html_url"),
                    "updated_at": issue.get("updated_at"),
                    "closed_at": issue.get("closed_at"),
                    "linked_task": linked,
                }
            )
            if len(rows) >= MAX_ROWS:
                break
    rows.sort(key=lambda r: (r.get("updated_at") or "", r["number"]), reverse=True)
    page = rows[offset : offset + limit]
    cursor = encode_cursor("off", offset + limit) if offset + limit < len(rows) else None
    return store.plain(page), {"limit": limit, "next_cursor": cursor}


def _claim(account_id: str, project_id: str, repo_id: int, number: int) -> bool:
    try:
        store.table().put_item(
            Item={
                "pk": integ_partition(account_id),
                "sk": xres_sk(PSEUDO_CONNECTION, "issue", _external_id(project_id, repo_id, number)),
                "account_id": account_id,
                "connection_id": PSEUDO_CONNECTION,
                "provider": "github_issues",
                "project_id": project_id,
                "kind": "issue",
                "external_id": _external_id(project_id, repo_id, number),
                "state": "importing",
                "created_at": now_iso(),
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
        return True
    except ClientError as exc:
        if store.is_conditional_failure(exc):
            return False
        raise


def import_issues(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    project = require_project(account_id, project_id)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("repo_id", "numbers"):
            issues.add(str(key)[:64], "unknown field")
    repo_id = payload.get("repo_id")
    if isinstance(repo_id, str) and repo_id.isdigit():
        repo_id = int(repo_id)
    if isinstance(repo_id, bool) or not isinstance(repo_id, int) or repo_id <= 0:
        issues.add("repo_id", "required")
    numbers = payload.get("numbers")
    if (
        not isinstance(numbers, list)
        or not numbers
        or len(numbers) > MAX_IMPORT
        or any(isinstance(n, bool) or not isinstance(n, int) or n <= 0 for n in numbers)
    ):
        issues.add("numbers", f"must be a list of 1-{MAX_IMPORT} issue numbers")
    issues.raise_if_any()
    repos = _repos(account_id, project)
    if repo_id not in repos:
        raise not_found("Repository not found.")
    repo = repos[repo_id]
    full_name = str(repo.get("full_name") or "")
    by_id, by_issue = _task_index(account_id, project_id)
    result: dict[str, list] = {"created": [], "existing": [], "skipped": []}
    for number in dict.fromkeys(numbers):
        issue = gh_store.get_entity(account_id, repo_id, f"ISSUE#{num(number)}")
        if not issue:
            result["skipped"].append({"number": number, "reason": "not_found"})
            continue
        linked_id = by_issue.get((full_name.lower(), number))
        if linked_id and linked_id in by_id:
            result["existing"].append({"number": number, "task_id": linked_id, "key": by_id[linked_id].get("key")})
            continue
        if not _claim(account_id, project_id, repo_id, number):
            claim = store.get_xres(
                account_id, PSEUDO_CONNECTION, "issue", _external_id(project_id, repo_id, number), consistent=True
            )
            task_id = (claim or {}).get("task_id")
            if task_id:
                result["existing"].append({"number": number, "task_id": task_id, "key": (claim or {}).get("task_key")})
            else:
                result["skipped"].append({"number": number, "reason": "import_in_progress"})
            continue
        task = _create(account_id, project_id, repo, issue, actor)
        result["created"].append({"number": number, "task_id": task["task_id"], "key": task.get("key")})
    if result["created"]:
        record_activity(
            account_id,
            type="github.issues.imported",
            title=f"Imported {len(result['created'])} GitHub issue(s) from {full_name} as tasks",
            actor=actor,
            project_ids=[project_id],
            repo_id=repo_id,
            repo_name=full_name,
            details={"numbers": [r["number"] for r in result["created"]]},
        )
    return result


def _create(account_id: str, project_id: str, repo: dict, issue: dict, actor: str) -> dict[str, Any]:
    repo_id, number = int(repo["repo_id"]), int(issue["number"])
    full_name = str(repo.get("full_name") or "")
    url = issue.get("html_url") if str(issue.get("html_url") or "").startswith("https://") else None
    labels = [str(lbl) for lbl in issue.get("labels") or []]
    task_type = next((LABEL_TYPES[lbl.lower()] for lbl in labels if lbl.lower() in LABEL_TYPES), None)
    fields = {
        "title": str(issue.get("title") or f"Issue #{number}"),
        "description": f"Imported from GitHub issue {full_name}#{number}." + (f"\n{url}" if url else ""),
        "type": task_type if task_type in TASK_TYPES else None,
        "labels": labels,
        "issues": [{"repository": full_name, "number": number}],
        "repository": full_name,
    }
    sk = xres_sk(PSEUDO_CONNECTION, "issue", _external_id(project_id, repo_id, number))
    try:
        task = taskbridge.create_task(account_id, project_id, fields, actor, source="github")
    except Exception:
        store.table().delete_item(Key={"pk": integ_partition(account_id), "sk": sk})
        raise
    store.table().update_item(
        Key={"pk": integ_partition(account_id), "sk": sk},
        UpdateExpression="SET task_id = :t, task_key = :k, #st = :s, #u = :u, base_marker = :m, linked_at = :n",
        ExpressionAttributeNames={"#st": "state", "#u": "url"},
        ExpressionAttributeValues={
            ":t": task["task_id"],
            ":k": task.get("key"),
            ":s": "linked",
            ":u": url,
            ":m": issue.get("updated_at"),
            ":n": now_iso(),
        },
    )
    taskbridge.add_external_ref(
        account_id,
        project_id,
        task["task_id"],
        {
            "provider": "github_issues",
            "connection_id": PSEUDO_CONNECTION,
            "external_id": f"{repo_id}:{number}",
            "url": url,
            "sync_status": "linked",
            "last_synced_at": now_iso(),
        },
        actor,
    )
    return task


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_issues(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def import_route(ctx):
    ctx.require_active()
    return ok(import_issues(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "GET /v1/projects/{projectId}/github-issues": list_route,
    "POST /v1/projects/{projectId}/tasks/import/github-issues": import_route,
}
