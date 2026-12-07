"""Task ↔ Git branch associations (v0.5.1) and the branch warnings shown in the Task, GitHub, Project and
Orchestrator views.

Stored on the task (additive; tasks without it read as ``[]``)::

    branches: [{repository, base_branch, branch, worktree_id?, job_ids?: [], source: "user"|"job"|"github",
                added_at}]          # at most MAX_BRANCHES, unique by (repository, branch), case-insensitive

Sources:

* ``user``: a user edit (``PATCH`` task ``branches``, or the add/remove routes);
* ``job``: an execution job was created for the task with a target branch, or completed on a branch
  (``execution.bridge.record_task_branch``: adds the job id and the reported worktree id);
* ``github``: a user imported branches that the GitHub link detection (``task_github``) found for the task key.

Commits, pull requests and execution jobs are *linked* through ``job_ids`` (each job's reported commits and
pull requests are shown under its branch) and through the task's own ``commits``/``pull_requests`` lists.

Warnings are computed on read, never stored (codes in ``WARNING_CODES``). They need the project's tasks and the
account's jobs (bounded reads) and are advisory: nothing is blocked by them.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from shared.errors import ApiError, not_found, validation_error
from shared.logs import get_logger, log
from shared.responses import ok
from shared.timeutil import now_iso
from shared.validation import BRANCH_RE

from . import common as c

logger = get_logger("work.branches")

MAX_BRANCHES = 20
MAX_JOB_IDS = 20
SOURCES = ("user", "job", "github")
ENTRY_FIELDS = {"repository", "base_branch", "branch", "worktree_id", "job_ids", "source", "added_at"}
WORKTREE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
JOB_ID_RE = re.compile(r"^job_[0-9a-z]{26}$")
ACTIVE_JOB_STATUSES = frozenset({"queued", "scheduled", "claimed", "starting", "running", "cancelling"})
INACTIVE_FOR_CONFIG = frozenset({"cancelled", "expired", "failed", "timed_out", "rejected"})
WARNING_CODES = (
    "branch_multiple_agents",
    "worktree_multiple_active_jobs",
    "development_task_without_branch",
    "job_uncommitted_changes",
    "branch_conflicts_with_execution",
)


def identity(entry: dict[str, Any]) -> tuple[str, str]:
    return (str(entry.get("repository") or "").lower(), str(entry.get("branch") or ""))


# ---------------------------------------------------------------- validation


def normalize(
    raw: Any,
    current: list[dict[str, Any]],
    issues: c.Issues,
    *,
    trusted: bool,
    job_exists=None,
) -> list[dict[str, Any]] | None:
    """Validate a full ``branches`` list.

    For user input (``trusted=False``) the stored ``source``/``added_at`` of an existing entry are kept and a
    new entry is ``source: "user"``; client-supplied ``source``/``added_at`` are ignored. New job ids must
    name a job of the caller's account and project (``job_exists``). Internal writers pass ``trusted=True``.
    """
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_BRANCHES:
        issues.add("branches", f"must be a list of at most {MAX_BRANCHES} branches")
        return None
    stored = {identity(e): e for e in current or [] if isinstance(e, dict)}
    at = now_iso()
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for idx, entry in enumerate(raw):
        field = f"branches[{idx}]"
        if not isinstance(entry, dict) or set(entry) - ENTRY_FIELDS:
            issues.add(field, "must be {repository, branch, base_branch?, worktree_id?, job_ids?}")
            continue
        local = c.Issues()
        repo = entry.get("repository")
        if not isinstance(repo, str) or not c.REPO_FULL_NAME_RE.match(repo.strip()):
            local.add("repository", "must be a repository full name (owner/name)")
        branch = c.branch(entry, "branch", local)
        if branch is None and "branch" not in [i["field"] for i in local]:
            local.add("branch", "required")
        base = c.branch(entry, "base_branch", local)
        worktree = entry.get("worktree_id")
        if worktree not in (None, "") and (not isinstance(worktree, str) or not WORKTREE_ID_RE.match(worktree)):
            local.add("worktree_id", "must be 1-128 of A-Z a-z 0-9 . _ -")
        job_ids = entry.get("job_ids") or []
        if not isinstance(job_ids, list) or len(job_ids) > MAX_JOB_IDS:
            local.add("job_ids", f"must be a list of at most {MAX_JOB_IDS} job ids")
            job_ids = []
        elif not all(isinstance(j, str) and JOB_ID_RE.match(j) for j in job_ids):
            local.add("job_ids", "must contain job ids")
            job_ids = []
        source = entry.get("source")
        if trusted and source is not None and source not in SOURCES:
            local.add("source", "must be one of: " + ", ".join(SOURCES))
        for e in local:
            issues.add(f"{field}.{e['field']}", e["issue"])
        if local:
            continue
        key = (repo.strip().lower(), str(branch))
        previous = stored.get(key) or {}
        known = set(previous.get("job_ids") or [])
        if not trusted and job_exists is not None:
            unknown = [j for j in job_ids if j not in known and not job_exists(j)]
            if unknown:
                issues.add(f"{field}.job_ids", "job not found in this project")
                continue
        if trusted:
            meta_source = source or previous.get("source") or "user"
            meta_at = entry.get("added_at") or previous.get("added_at") or at
        else:
            meta_source = previous.get("source") or "user"
            meta_at = previous.get("added_at") or at
        item: dict[str, Any] = {
            "repository": repo.strip(),
            "branch": branch,
            "base_branch": base,
            "worktree_id": worktree or None,
            "job_ids": list(dict.fromkeys(job_ids)),
            "source": meta_source,
            "added_at": str(meta_at)[:40],
        }
        if key in out:  # duplicate in the same request: merge
            merged = out[key]
            merged["job_ids"] = list(dict.fromkeys([*merged["job_ids"], *item["job_ids"]]))[:MAX_JOB_IDS]
            merged["base_branch"] = merged["base_branch"] or item["base_branch"]
            merged["worktree_id"] = merged["worktree_id"] or item["worktree_id"]
            continue
        out[key] = item
    return [{k: v for k, v in e.items() if v is not None} for e in out.values()]


def public(entries: Any) -> list[dict[str, Any]]:
    from .settings import plain

    out = []
    for entry in plain(list(entries or [])):
        if not isinstance(entry, dict):
            continue
        out.append(
            {
                "repository": entry.get("repository"),
                "base_branch": entry.get("base_branch"),
                "branch": entry.get("branch"),
                "worktree_id": entry.get("worktree_id"),
                "job_ids": list(entry.get("job_ids") or []),
                "source": entry.get("source") or "user",
                "added_at": entry.get("added_at"),
            }
        )
    return out


# ---------------------------------------------------------------- writes


def _job_exists_fn(account_id: str, project_id: str):
    def exists(job_id: str) -> bool:
        from execution import jobstore

        job = jobstore.find_job(account_id, job_id)
        return bool(job) and job.get("project_id") == project_id

    return exists


def _write(
    account_id: str,
    project_id: str,
    task_id: str,
    entries: list[dict[str, Any]],
    actor: str,
    *,
    actor_type: str,
    expected_version: int | None,
    trusted: bool,
):
    from . import tasks

    payload: dict[str, Any] = {"branches": entries}
    if expected_version is not None:
        payload["expected_version"] = expected_version
    return tasks.update_task(
        account_id, project_id, task_id, payload, actor, actor_type=actor_type, trusted_branches=trusted
    )


def merge_entries(
    current: list[dict[str, Any]], incoming: list[dict[str, Any]], *, keep_existing_meta: bool = True
) -> list[dict[str, Any]]:
    """Add/merge ``incoming`` entries into ``current`` (by repository + branch); never removes."""
    out = [dict(e) for e in public(current)]
    index = {identity(e): i for i, e in enumerate(out)}
    for entry in incoming:
        key = identity(entry)
        if key in index:
            existing = out[index[key]]
            existing["job_ids"] = list(dict.fromkeys([*existing["job_ids"], *(entry.get("job_ids") or [])]))[
                -MAX_JOB_IDS:
            ]
            for name in ("base_branch", "worktree_id"):
                if entry.get(name) and not existing.get(name):
                    existing[name] = entry[name]
            if not keep_existing_meta:
                existing["source"] = entry.get("source", existing["source"])
            continue
        index[key] = len(out)
        out.append({**entry, "job_ids": list(entry.get("job_ids") or [])})
    return out


def add_branch(account_id: str, project_id: str, task_id: str, payload: Any, actor: str) -> dict[str, Any]:
    from . import tasks

    payload = c.body_object(payload)
    issues = c.Issues()
    for key in payload:
        if key not in {"repository", "branch", "base_branch", "worktree_id", "job_ids", "expected_version"}:
            issues.add(str(key)[:64], "unknown field")
    expected = c.expected_version(payload, issues)
    issues.raise_if_any()
    task = tasks.get_task(account_id, project_id, task_id, consistent=True)
    entry = {k: payload[k] for k in ("repository", "branch", "base_branch", "worktree_id", "job_ids") if k in payload}
    current = public(task.get("branches"))
    merged = merge_entries(current, [entry])
    if len(merged) > MAX_BRANCHES:
        raise validation_error([{"field": "branches", "issue": f"a task can have at most {MAX_BRANCHES} branches"}])
    item = _write(
        account_id,
        project_id,
        task_id,
        merged,
        actor,
        actor_type="user",
        expected_version=expected if expected is not None else int(task.get("version", 1)),
        trusted=False,
    )
    return task_branches(account_id, project_id, item)


def remove_branch(account_id: str, project_id: str, task_id: str, payload: Any, actor: str) -> dict[str, Any]:
    from . import tasks

    payload = c.body_object(payload)
    issues = c.Issues()
    for key in payload:
        if key not in {"repository", "branch", "expected_version"}:
            issues.add(str(key)[:64], "unknown field")
    repo = c.text(payload, "repository", 201, issues, required=True)
    branch = c.branch(payload, "branch", issues)
    if branch is None:
        issues.add("branch", "required")
    expected = c.expected_version(payload, issues)
    issues.raise_if_any()
    task = tasks.get_task(account_id, project_id, task_id, consistent=True)
    current = public(task.get("branches"))
    key = (str(repo).lower(), str(branch))
    remaining = [e for e in current if identity(e) != key]
    if len(remaining) == len(current):
        raise not_found("Branch association not found.")
    item = _write(
        account_id,
        project_id,
        task_id,
        remaining,
        actor,
        actor_type="user",
        expected_version=expected if expected is not None else int(task.get("version", 1)),
        trusted=True,
    )
    return task_branches(account_id, project_id, item)


def sync_github(account_id: str, project_id: str, task_id: str, actor: str) -> dict[str, Any]:
    """Add the branches the GitHub link detection found for the task key (``source: "github"``)."""
    from . import tasks
    from .task_github import task_github

    activity = task_github(account_id, project_id, task_id)
    found: list[dict[str, Any]] = []
    for entry in activity["detected"].get("branches") or []:
        if entry.get("repository") and entry.get("name"):
            found.append({"repository": entry["repository"], "branch": entry["name"], "source": "github"})
    for pr in activity["detected"].get("pull_requests") or []:
        if pr.get("repository") and pr.get("branch"):
            found.append({"repository": pr["repository"], "branch": pr["branch"], "source": "github"})
    issues = c.Issues()
    valid = normalize(found, [], issues, trusted=True) or []
    added = 0
    for _attempt in range(3):
        task = tasks.get_task(account_id, project_id, task_id, consistent=True)
        current = public(task.get("branches"))
        known = {identity(e) for e in current}
        new = [e for e in valid if identity(e) not in known]
        room = MAX_BRANCHES - len(current)
        new = new[: max(0, room)]
        if not new:
            break
        try:
            task = _write(
                account_id,
                project_id,
                task_id,
                merge_entries(current, new),
                actor,
                actor_type="user",
                expected_version=int(task.get("version", 1)),
                trusted=True,
            )
            added = len(new)
            break
        except ApiError as exc:
            if exc.code != "version_conflict":
                raise
    task = tasks.get_task(account_id, project_id, task_id, consistent=True)
    out = task_branches(account_id, project_id, task)
    out["added"] = added
    out["detected"] = len(valid)
    return out


def record_job_branch(
    account_id: str,
    project_id: str,
    task_id: str,
    actor: str,
    *,
    repository: str | None,
    branch: str | None,
    job_id: str,
    base_branch: str | None = None,
    worktree_id: str | None = None,
) -> bool:
    """Execution hook: associate a job's branch (and worktree) with its task. Returns True when written.

    Adds or merges ``{repository, branch, base_branch, worktree_id, job_ids: [job_id], source: "job"}``.
    Never removes entries; skips silently when the entry is invalid or the task already has the maximum.
    """
    from . import tasks

    if not isinstance(worktree_id, str) or not WORKTREE_ID_RE.match(worktree_id):
        worktree_id = None
    if not isinstance(base_branch, str) or not BRANCH_RE.match(base_branch):
        base_branch = None
    entry = {
        "repository": repository,
        "branch": branch,
        "base_branch": base_branch,
        "worktree_id": worktree_id,
        "job_ids": [job_id],
        "source": "job",
    }
    issues = c.Issues()
    valid = normalize([{k: v for k, v in entry.items() if v is not None}], [], issues, trusted=True)
    if not valid:
        return False
    for _attempt in range(3):
        task = tasks.get_task(account_id, project_id, task_id, consistent=True)
        current = public(task.get("branches"))
        merged = merge_entries(current, valid)
        if len(merged) > MAX_BRANCHES:
            log(logger, logging.INFO, "task branch limit reached", task_id=task_id, job_id=job_id)
            return False
        if merged == current:
            return False
        try:
            _write(
                account_id,
                project_id,
                task_id,
                merged,
                actor,
                actor_type="agent" if actor.startswith("agent:") else "system",
                expected_version=int(task.get("version", 1)),
                trusted=True,
            )
            return True
        except ApiError as exc:
            if exc.code != "version_conflict":
                raise
    return False


# ---------------------------------------------------------------- warnings


def _jobs_of_project(account_id: str, project_id: str) -> list[dict[str, Any]]:
    try:
        from execution import jobs as exec_jobs

        return [j for j in exec_jobs.load_jobs(account_id) if j.get("project_id") == project_id]
    except Exception as exc:  # pragma: no cover - warnings degrade, the view still renders
        log(logger, logging.WARNING, "jobs not loaded for branch warnings", error=type(exc).__name__)
        return []


def _agent_identity(account_id: str, profile_id: str | None, cache: dict[str, str]) -> str | None:
    """A v0.5 profile reporting as a v0.4 agent is the same agent for warning purposes."""
    if not profile_id:
        return None
    if profile_id not in cache:
        reporting = None
        try:
            from execution import profiles

            profile = profiles.find_agent_profile(account_id, profile_id)
            reporting = (profile or {}).get("reporting_agent_id")
        except Exception:  # pragma: no cover
            reporting = None
        cache[profile_id] = f"agent:{reporting}" if reporting else f"profile:{profile_id}"
    return cache[profile_id]


def _job_active(job: dict[str, Any]) -> bool:
    status = job.get("status")
    if status in ("queued", "scheduled"):
        return bool(job.get("host_id"))
    return status in ACTIVE_JOB_STATUSES


def _job_dirty(job: dict[str, Any]) -> int | None:
    """Uncommitted file count reported at completion (None when clean or not reported)."""
    from .settings import plain

    tree = plain(job.get("worktree") or {})
    if not isinstance(tree, dict):
        return None
    count = tree.get("uncommitted_files")
    if isinstance(count, int) and count > 0:
        return count
    if tree.get("dirty") is True:
        return int(count) if isinstance(count, int) and count > 0 else 1
    return None


def _job_worktree(job: dict[str, Any], branch_worktrees: dict[str, str]) -> str | None:
    from .settings import plain

    tree = plain(job.get("worktree") or {})
    if isinstance(tree, dict) and tree.get("worktree_id"):
        return str(tree["worktree_id"])
    if job["job_id"] in branch_worktrees:
        return branch_worktrees[job["job_id"]]
    if job.get("repository") and job.get("target_branch"):
        return f"{job['repository']}@{job['target_branch']}"
    return None


def compute_warnings(account_id: str, tasks: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every branch warning of a project (each with ``task_ids`` and/or ``job_ids`` it concerns)."""
    from .wip import WIP_STATUSES

    out: list[dict[str, Any]] = []
    profile_cache: dict[str, str] = {}
    by_task = {t["task_id"]: t for t in tasks}

    # 1. several agents on the same development branch
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    branch_worktrees: dict[str, str] = {}
    for task in tasks:
        if task.get("status") in c.CLOSED_STATUSES:
            continue
        for entry in public(task.get("branches")):
            key = identity(entry)
            group = groups.setdefault(key, {"entry": entry, "task_ids": set(), "agents": set(), "job_ids": set()})
            group["task_ids"].add(task["task_id"])
            if task.get("assigned_agent_id"):
                group["agents"].add(f"agent:{task['assigned_agent_id']}")
            for job_id in entry["job_ids"]:
                if entry.get("worktree_id"):
                    branch_worktrees[job_id] = entry["worktree_id"]
    active = [j for j in jobs if _job_active(j)]
    for job in active:
        if not job.get("repository") or not job.get("target_branch"):
            continue
        key = (str(job["repository"]).lower(), str(job["target_branch"]))
        group = groups.setdefault(
            key,
            {
                "entry": {"repository": job["repository"], "branch": job["target_branch"]},
                "task_ids": set(),
                "agents": set(),
                "job_ids": set(),
            },
        )
        group["job_ids"].add(job["job_id"])
        if job.get("task_id") in by_task:
            group["task_ids"].add(job["task_id"])
        agent = _agent_identity(account_id, job.get("agent_profile_id"), profile_cache)
        if agent:
            group["agents"].add(agent)
    for group in groups.values():
        if len(group["agents"]) > 1:
            entry = group["entry"]
            out.append(
                {
                    "code": "branch_multiple_agents",
                    "severity": "warning",
                    "message": (
                        f"{len(group['agents'])} agents are assigned to the development branch "
                        f"{entry['branch']} in {entry['repository']}."
                    ),
                    "repository": entry["repository"],
                    "branch": entry["branch"],
                    "task_ids": sorted(group["task_ids"]),
                    "job_ids": sorted(group["job_ids"]),
                }
            )

    # 2. several active jobs on the same worktree
    worktrees: dict[str, list[dict[str, Any]]] = {}
    for job in active:
        tree = _job_worktree(job, branch_worktrees)
        if tree:
            worktrees.setdefault(tree, []).append(job)
    for tree, members in worktrees.items():
        if len(members) > 1:
            out.append(
                {
                    "code": "worktree_multiple_active_jobs",
                    "severity": "warning",
                    "message": f"{len(members)} active jobs target the same worktree ({tree}).",
                    "worktree": tree,
                    "task_ids": sorted({str(j.get("task_id")) for j in members if j.get("task_id") in by_task}),
                    "job_ids": sorted(j["job_id"] for j in members),
                }
            )

    # 3. development task without a branch
    for task in tasks:
        if task.get("status") in WIP_STATUSES and not public(task.get("branches")):
            out.append(
                {
                    "code": "development_task_without_branch",
                    "severity": "info",
                    "message": f"{task.get('key')} is in development but has no associated branch.",
                    "task_ids": [task["task_id"]],
                    "job_ids": [],
                }
            )

    # 4. completed job left uncommitted changes
    for job in jobs:
        if job.get("status") != "completed":
            continue
        count = _job_dirty(job)
        if count:
            out.append(
                {
                    "code": "job_uncommitted_changes",
                    "severity": "warning",
                    "message": (
                        f"Job {job['job_id']} completed with {count} uncommitted file(s) in its worktree; "
                        "the changes were not discarded."
                    ),
                    "branch": job.get("target_branch"),
                    "repository": job.get("repository"),
                    "task_ids": [job["task_id"]] if job.get("task_id") in by_task else [],
                    "job_ids": [job["job_id"]],
                }
            )

    # 5. task branch conflicts with an approved execution configuration
    for job in jobs:
        task = by_task.get(str(job.get("task_id")))
        if not task or not job.get("approved_prompt_hash") or job.get("status") in INACTIVE_FOR_CONFIG:
            continue
        entries = public(task.get("branches"))
        problems = []
        if task.get("repository") and job.get("repository") and task["repository"] != job["repository"]:
            problems.append(f"the job targets {job['repository']} but the task's repository is {task['repository']}")
        if entries and job.get("target_branch"):
            keys = {identity(e) for e in entries}
            if (str(job.get("repository") or "").lower(), str(job["target_branch"])) not in keys:
                problems.append(f"the job's target branch {job['target_branch']} is not one of the task's branches")
        if problems:
            out.append(
                {
                    "code": "branch_conflicts_with_execution",
                    "severity": "warning",
                    "message": f"Approved job {job['job_id']} conflicts with {task.get('key')}: "
                    + "; ".join(problems)
                    + ".",
                    "repository": job.get("repository"),
                    "branch": job.get("target_branch"),
                    "task_ids": [task["task_id"]],
                    "job_ids": [job["job_id"]],
                }
            )
    return out


# ---------------------------------------------------------------- views


def _job_summary(job: dict[str, Any]) -> dict[str, Any]:
    from .settings import plain

    result = plain(job.get("result") or {})
    return {
        "job_id": job["job_id"],
        "status": job.get("status"),
        "agent_profile_id": job.get("agent_profile_id"),
        "host_id": job.get("host_id"),
        "repository": job.get("repository"),
        "base_branch": job.get("base_branch"),
        "target_branch": job.get("target_branch"),
        "active": _job_active(job),
        "approved": bool(job.get("approved_prompt_hash")),
        "uncommitted_files": _job_dirty(job),
        "commits": [
            {"repository": cm.get("repository"), "sha": cm.get("sha")}
            for cm in (result.get("commits") or [])[:50]
            if isinstance(cm, dict)
        ],
        "pull_requests": [
            {"repository": pr.get("repository"), "number": pr.get("number")}
            for pr in (result.get("pull_requests") or [])[:20]
            if isinstance(pr, dict)
        ],
    }


def task_branches(account_id: str, project_id: str, task: dict[str, Any]) -> dict[str, Any]:
    from . import tasks as task_mod

    all_tasks = task_mod.load_tasks(account_id, project_id)
    jobs = _jobs_of_project(account_id, project_id)
    task_jobs = [j for j in jobs if j.get("task_id") == task["task_id"]]
    by_id = {j["job_id"]: j for j in jobs}
    entries = []
    for entry in public(task.get("branches")):
        related = [by_id[j] for j in entry["job_ids"] if j in by_id]
        for job in task_jobs:
            same = (str(job.get("repository") or "").lower(), str(job.get("target_branch") or "")) == identity(entry)
            if same and job not in related:
                related.append(job)
        summaries = [_job_summary(j) for j in related]
        entries.append(
            {
                **entry,
                "jobs": summaries,
                "commits": [cm for s in summaries for cm in s["commits"]][:100],
                "pull_requests": [pr for s in summaries for pr in s["pull_requests"]][:50],
                "task_commits": [
                    cm
                    for cm in (task.get("commits") or [])
                    if isinstance(cm, dict) and str(cm.get("repository") or "").lower() == identity(entry)[0]
                ][:100],
            }
        )
    warnings = [w for w in compute_warnings(account_id, all_tasks, jobs) if task["task_id"] in w.get("task_ids", [])]
    from .settings import plain

    return plain(
        {
            "task_id": task["task_id"],
            "key": task.get("key"),
            "repository": task.get("repository"),
            "target_branch": task.get("target_branch"),
            "version": int(task.get("version", 1)),
            "items": entries,
            "jobs": [_job_summary(j) for j in task_jobs][:50],
            "warnings": warnings,
        }
    )


def project_branches(account_id: str, project_id: str) -> dict[str, Any]:
    """Branch → tasks/jobs for the project's GitHub and overview pages, with every warning."""
    from . import tasks as task_mod
    from .settings import plain

    all_tasks = task_mod.load_tasks(account_id, project_id)
    jobs = _jobs_of_project(account_id, project_id)
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for task in all_tasks:
        if task.get("status") == "archived":
            continue
        for entry in public(task.get("branches")):
            row = rows.setdefault(
                identity(entry),
                {
                    "repository": entry["repository"],
                    "branch": entry["branch"],
                    "base_branches": [],
                    "worktree_ids": [],
                    "tasks": [],
                    "jobs": [],
                },
            )
            if entry.get("base_branch") and entry["base_branch"] not in row["base_branches"]:
                row["base_branches"].append(entry["base_branch"])
            if entry.get("worktree_id") and entry["worktree_id"] not in row["worktree_ids"]:
                row["worktree_ids"].append(entry["worktree_id"])
            row["tasks"].append(
                {
                    "task_id": task["task_id"],
                    "key": task.get("key"),
                    "title": task.get("title"),
                    "status": task.get("status"),
                    "assigned_agent_id": task.get("assigned_agent_id"),
                    "source": entry["source"],
                }
            )
    for job in jobs:
        if not job.get("repository") or not job.get("target_branch"):
            continue
        row = rows.get((str(job["repository"]).lower(), str(job["target_branch"])))
        if row is not None:
            row["jobs"].append({k: v for k, v in _job_summary(job).items() if k not in ("commits", "pull_requests")})
    warnings = compute_warnings(account_id, all_tasks, jobs)
    for row in rows.values():
        key = identity(row)
        row["warnings"] = [
            w for w in warnings if (str(w.get("repository") or "").lower(), str(w.get("branch") or "")) == key
        ]
    items = sorted(rows.values(), key=lambda r: (r["repository"].lower(), r["branch"]))
    counts: dict[str, int] = {}
    for w in warnings:
        counts[w["code"]] = counts.get(w["code"], 0) + 1
    return plain(
        {
            "project_id": project_id,
            "items": items,
            "warnings": warnings,
            "warning_counts": counts,
            "tasks_with_branches": sum(1 for t in all_tasks if public(t.get("branches"))),
        }
    )


# ---------------------------------------------------------------- routes


def task_branches_route(ctx):
    from . import tasks

    item = tasks.get_task(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"))
    return ok(task_branches(ctx.account_id, ctx.path("projectId"), item))


def add_branch_route(ctx):
    ctx.require_active()
    return ok(add_branch(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.json_body(), ctx.actor))


def remove_branch_route(ctx):
    ctx.require_active()
    return ok(remove_branch(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.json_body(), ctx.actor))


def sync_github_route(ctx):
    ctx.require_active()
    return ok(sync_github(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.actor))


def project_branches_route(ctx):
    c.require_project(ctx.account_id, ctx.path("projectId"))
    return ok(project_branches(ctx.account_id, ctx.path("projectId")))


ROUTES: dict = {
    "GET /v1/projects/{projectId}/tasks/{taskId}/branches": task_branches_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/branches": add_branch_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/branches/remove": remove_branch_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/branches/sync-github": sync_github_route,
    "GET /v1/projects/{projectId}/branches": project_branches_route,
}

__all__ = ["ROUTES", "compute_warnings", "normalize", "project_branches", "record_job_branch", "task_branches"]
