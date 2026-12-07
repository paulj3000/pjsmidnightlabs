"""Project command center: one bounded, read-only view of a project's operational state.

Composed from existing services (tasks, requirements, milestones, QA summary, regression recommendations,
agent profiles, hosts, jobs, activity). Each section is computed independently and fails soft: a section that
cannot be loaded is reported in ``unavailable`` instead of failing the whole page.
"""

from __future__ import annotations

import logging
from typing import Any

from activity.service import query_activity
from qa.common import load_all, require_project
from qa.settings import plain
from shared.logs import get_logger, log
from shared.responses import ok

from . import bridge, jobs, profiles
from .common import PRIORITY_RANK, TERMINAL_STATUSES

logger = get_logger("execution.command_center")
BACKLOG = frozenset({"backlog", "planning"})
ACTIVE = frozenset(
    {"ready_for_development", "assigned", "in_development", "code_review", "integration", "qa_in_progress"}
)
DONE = frozenset({"verified", "completed", "cancelled", "archived"})
MAX_ITEMS = 20


def _task_summary(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": task.get("task_id"),
        "key": task.get("key"),
        "title": task.get("title"),
        "status": task.get("status"),
        "priority": task.get("priority"),
        "assigned_agent_id": task.get("assigned_agent_id"),
        "repository": task.get("repository"),
        "blocked_reason": task.get("blocked_reason"),
    }


def _tasks(account_id: str, project_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    tasks = [
        t
        for t in bridge.load_tasks(account_id, project_id)
        if t.get("status") != "archived" and not t.get("archived_at")
    ]
    active = [t for t in tasks if t.get("status") in ACTIVE]
    active.sort(key=lambda t: (PRIORITY_RANK.get(t.get("priority") or "medium", 9), t.get("updated_at") or ""))
    section = {
        "total": len(tasks),
        "backlog": sum(1 for t in tasks if t.get("status") in BACKLOG),
        "active": len(active),
        "blocked": sum(1 for t in tasks if t.get("status") == "blocked"),
        "ready_for_qa": sum(1 for t in tasks if t.get("status") == "ready_for_qa"),
        "qa_failed": sum(1 for t in tasks if t.get("status") == "qa_failed"),
        "done": sum(1 for t in tasks if t.get("status") in DONE),
        "items": [_task_summary(t) for t in active[:MAX_ITEMS]],
        "blocked_items": [_task_summary(t) for t in tasks if t.get("status") == "blocked"][:MAX_ITEMS],
    }
    return section, tasks


def _requirements(account_id: str, project_id: str) -> dict[str, Any]:
    from work.keys import REQ, work_partition

    items = [i for i in load_all(work_partition(account_id, project_id), REQ) if i.get("account_id") == account_id]
    items = [i for i in items if i.get("status") != "archived"]
    return {
        "total": len(items),
        "verified": sum(1 for i in items if i.get("status") == "verified"),
        "in_progress": sum(1 for i in items if i.get("status") in ("approved", "in_progress", "implemented")),
    }


def _milestones(account_id: str, project_id: str) -> list[dict[str, Any]]:
    from work.keys import MS, work_partition

    items = [i for i in load_all(work_partition(account_id, project_id), MS) if i.get("account_id") == account_id]
    items.sort(key=lambda m: (m.get("target_date") or "9999", m.get("key") or ""))
    return [
        {
            "milestone_id": m.get("milestone_id"),
            "key": m.get("key"),
            "name": m.get("name"),
            "status": m.get("status"),
            "target_date": m.get("target_date"),
        }
        for m in items[:MAX_ITEMS]
    ]


def _qa(account_id: str, project_id: str) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, Any]]]:
    from qa import overview as qa_overview
    from qa.keys import RREC, qa_partition

    summary = qa_overview.project_summary(account_id, project_id)
    passed = total = 0
    for plan in summary.get("plans") or []:
        progress = plan.get("progress") or {}
        passed += int(progress.get("passed", 0))
        total += (
            int(progress.get("total", 0)) - int(progress.get("not_run", 0)) - int(progress.get("not_applicable", 0))
        )
    recs = [
        r
        for r in load_all(qa_partition(account_id, project_id), RREC, maximum=200)
        if r.get("account_id") == account_id and r.get("status", "pending") == "pending"
    ]
    defects = summary.get("open_defects") or []
    readiness = None
    if summary.get("readiness"):
        latest = summary["readiness"][0]
        readiness = {
            "status": latest.get("status") or latest.get("readiness_status") or "not_assessed",
            "release_candidate_id": latest.get("rc_id") or latest.get("release_candidate_id"),
        }
    section = {
        "pass_rate": round(100.0 * passed / total, 1) if total > 0 else None,
        "open_defects": len(defects),
        "critical_defects": sum(1 for d in defects if d.get("severity") == "critical"),
        "regression_recommendations": len(recs),
        "recent_runs": summary.get("recent_runs", [])[:5],
        "latest_automated": summary.get("latest_automated", [])[:5],
    }
    return section, readiness, defects


def command_center(account_id: str, project_id: str) -> dict[str, Any]:
    project = require_project(account_id, project_id)
    out: dict[str, Any] = {"project_id": project_id, "project": {"name": project.get("name")}, "unavailable": []}
    attention: list[dict[str, Any]] = []

    def section(name: str, fn, default):
        try:
            return fn()
        except Exception as exc:  # fail soft per section
            log(logger, logging.WARNING, "command center section failed", section=name, error=type(exc).__name__)
            out["unavailable"].append(name)
            return default

    tasks_section, tasks = section("tasks", lambda: _tasks(account_id, project_id), ({}, []))
    out["tasks"] = tasks_section or {"backlog": 0, "active": 0, "blocked": 0, "ready_for_qa": 0, "items": []}
    out["requirements"] = section(
        "requirements", lambda: _requirements(account_id, project_id), {"total": 0, "verified": 0, "in_progress": 0}
    )
    out["milestones"] = section("milestones", lambda: _milestones(account_id, project_id), [])

    settings = bridge.get_settings(account_id)
    policy = bridge.get_project_policy(account_id, project_id)
    out["execution"] = {
        "remote_execution_enabled": bool(settings.get("remote_execution_enabled")),
        "emergency_stop": bool(settings.get("emergency_stop")),
        "project_execution_enabled": bool(policy.get("execution_enabled")),
        "kill_switch": bool(policy.get("kill_switch")),
        "automatic_dispatch_enabled": bool(settings.get("automatic_dispatch_enabled"))
        and bool(policy.get("automatic_dispatch_enabled")),
        "allowed_repositories": list(policy.get("allowed_repositories") or []),
        "allowed_providers": list(policy.get("allowed_providers") or []),
    }

    agents = section(
        "agents",
        lambda: [
            profiles.public_agent_profile(a)
            for a in profiles.list_agent_profiles(account_id)
            if project_id in (a.get("project_ids") or [])
        ],
        [],
    )
    out["agents"] = agents

    def hosts_section() -> list[dict[str, Any]]:
        bound = {a.get("host_id") for a in agents if a.get("host_id")}
        result = []
        for host in bridge.list_hosts(account_id):
            if host.get("status") == "deregistered" or host.get("deregistered_at"):
                continue
            supported = host.get("supported_project_ids") or []
            # An empty list means "every project" (the same rule dispatch eligibility uses).
            if host["host_id"] in bound or not supported or project_id in supported:
                result.append(
                    {
                        "host_id": host["host_id"],
                        "display_name": host.get("display_name") or host.get("hostname") or host["host_id"],
                        "status": bridge.host_status(host, settings),
                    }
                )
        return result[:MAX_ITEMS]

    out["hosts"] = section("hosts", hosts_section, [])

    project_jobs = section(
        "jobs", lambda: [j for j in jobs.load_jobs(account_id) if j.get("project_id") == project_id], []
    )
    active_jobs = [j for j in project_jobs if j.get("status") not in TERMINAL_STATUSES]
    out["jobs"] = [jobs.public_job(j) for j in active_jobs[:50]]
    out["recent_jobs"] = [jobs.public_job(j) for j in project_jobs if j.get("status") in TERMINAL_STATUSES][:10]

    def repositories_section() -> list[dict[str, Any]]:
        repos: dict[str, dict[str, Any]] = {}

        def entry(name: str) -> dict[str, Any]:
            return repos.setdefault(name, {"repository": name, "branches": set(), "pull_requests": set()})

        for repo in policy.get("allowed_repositories") or []:
            entry(repo)
        for task in tasks:
            if task.get("repository"):
                item = entry(task["repository"])
                if task.get("target_branch"):
                    item["branches"].add(task["target_branch"])
            for pr in task.get("pull_requests") or []:
                if isinstance(pr, dict) and pr.get("repository"):
                    entry(pr["repository"])["pull_requests"].add(int(plain(pr.get("number") or 0)))
        for job in project_jobs:
            if job.get("repository"):
                item = entry(job["repository"])
                if job.get("target_branch"):
                    item["branches"].add(job["target_branch"])
                for pr in (job.get("result") or {}).get("pull_requests") or []:
                    if isinstance(pr, dict) and pr.get("repository"):
                        entry(pr["repository"])["pull_requests"].add(int(plain(pr.get("number") or 0)))
        return [
            {
                "repository": r["repository"],
                "branches": len(r["branches"]),
                "branch_names": sorted(r["branches"])[:MAX_ITEMS],
                "open_pull_requests": len(r["pull_requests"]),
                "pull_request_numbers": sorted(r["pull_requests"])[:MAX_ITEMS],
                "latest_build": None,
            }
            for r in sorted(repos.values(), key=lambda r: r["repository"])
        ][:MAX_ITEMS]

    out["repositories"] = section("repositories", repositories_section, [])

    qa_section, readiness, defects = section(
        "qa",
        lambda: _qa(account_id, project_id),
        ({"pass_rate": None, "open_defects": 0, "regression_recommendations": 0}, None, []),
    )
    out["qa"] = qa_section
    out["readiness"] = readiness
    out["activity"] = section("activity", lambda: query_activity(account_id, {}, 20, project_id=project_id)[0], [])

    for job in active_jobs:
        status = job.get("status")
        label = job.get("task_key") or job.get("task_id")
        if status == "awaiting_approval":
            attention.append(
                {
                    "severity": "warning",
                    "message": f"Job for {label} awaits approval.",
                    "link": f"/orchestrator/jobs/{job['job_id']}",
                }
            )
        elif status in ("recovery_required", "interrupted"):
            attention.append(
                {
                    "severity": "critical" if status == "recovery_required" else "warning",
                    "message": f"Job for {label} is {status.replace('_', ' ')}.",
                    "link": f"/orchestrator/jobs/{job['job_id']}",
                }
            )
    for job in out["recent_jobs"]:
        if job.get("status") in ("failed", "timed_out"):
            label = job.get("task_key") or job.get("task_id")
            attention.append(
                {
                    "severity": "error",
                    "message": f"Job for {label} {job['status'].replace('_', ' ')}.",
                    "link": f"/orchestrator/jobs/{job['job_id']}",
                }
            )
    for task in (out["tasks"] or {}).get("blocked_items", [])[:10]:
        attention.append(
            {
                "severity": "warning",
                "message": f"{task.get('key') or task.get('task_id')} is blocked.",
                "link": f"/tasks/{task.get('task_id')}?project={project_id}",
            }
        )
    for host in out["hosts"]:
        if host["status"] in ("offline", "delayed"):
            attention.append({"severity": "warning", "message": f"Host {host['display_name']} is {host['status']}."})
    for defect in defects:
        if defect.get("severity") == "critical":
            attention.append(
                {"severity": "critical", "message": f"Critical defect {defect.get('key')}: {defect.get('title')}"}
            )
    if settings.get("emergency_stop"):
        attention.insert(0, {"severity": "critical", "message": "The account emergency stop is active."})
    out["attention"] = attention[:50]
    return out


def command_center_route(ctx):
    return ok(command_center(ctx.account_id, ctx.path("projectId")))


ROUTES: dict = {"GET /v1/projects/{projectId}/command-center": command_center_route}
