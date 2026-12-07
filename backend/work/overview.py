"""Task dashboard (v0.4): per-project and account-wide work overview.

Counts come from a bounded read of each project's tasks (archived tasks excluded):

* ``open`` — tasks in ``OPEN_STATUSES`` (anything not completed, cancelled or archived);
* ``ready_for_development`` … ``verified`` — tasks currently in exactly that status
  (``ready_for_qa`` also counts ``qa_in_progress``: both are awaiting QA);
* ``sync_failures`` — integration connections in ``error``/``revoked`` (for a project: only
  connections bound to it) plus task external references whose ``sync_status`` is ``error``.
  Integration data is read-only here; when none exists the count is 0;
* ``requirements`` — totals of non-archived requirements, ``with_tasks`` = requirements linked
  from at least one task, ``coverage_percent`` = with_tasks / total (``null`` without requirements);
* ``milestones`` — planned/active milestones with their ``MilestoneProgress``.

The account-wide overview covers at most ``MAX_PROJECTS`` non-archived projects (most recently
updated first) and reports ``projects_included``/``truncated``.
"""

from __future__ import annotations

from typing import Any

from integrations.keys import BIND, CONN, integ_partition
from projects.service import load_projects
from shared.responses import ok

from . import common as c
from .milestones import MilestoneData, milestone_progress, milestone_summary

MAX_PROJECTS = 50
MAX_MILESTONES = 20
FAILED_CONNECTION_STATUSES = frozenset({"error", "revoked"})
COUNTED = (
    "ready_for_development",
    "assigned",
    "in_development",
    "blocked",
    "code_review",
    "ready_for_qa",
    "qa_failed",
    "verified",
)
LINKS = {
    "open": "status=" + ",".join(s for s in c.TASK_STATUSES if s in c.OPEN_STATUSES),
    "ready_for_development": "status=ready_for_development",
    "assigned": "status=assigned",
    "in_development": "status=in_development",
    "blocked": "blocked=true",
    "code_review": "status=code_review",
    "ready_for_qa": "status=ready_for_qa,qa_in_progress",
    "qa_failed": "status=qa_failed",
    "verified": "status=verified",
}


def _integration(account_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Connections and bindings of the account (read-only; empty when the engine has no data)."""
    pk = integ_partition(account_id)
    try:
        conns = [i for i in c.load_all(pk, CONN, maximum=200) if i.get("account_id", account_id) == account_id]
        binds = [i for i in c.load_all(pk, BIND, maximum=1000) if i.get("account_id", account_id) == account_id]
    except Exception:  # integration data is optional for the dashboard
        return [], []
    return conns, binds


def _sync_failures(tasks: list[dict[str, Any]], conns: list[dict], binds: list[dict], project_id: str | None) -> int:
    failed = {cn.get("connection_id") for cn in conns if cn.get("status") in FAILED_CONNECTION_STATUSES}
    if project_id is not None:
        bound = {b.get("connection_id") for b in binds if b.get("project_id") == project_id}
        failed &= bound
    refs = sum(
        1
        for t in tasks
        for ref in t.get("external_refs") or []
        if isinstance(ref, dict) and ref.get("sync_status") == "error"
    )
    return len(failed) + refs


def _project_parts(account_id: str, project_id: str) -> dict[str, Any]:
    data = MilestoneData(account_id, project_id)
    tasks = [t for t in data.tasks if t.get("status") != "archived"]
    counts: dict[str, int] = {"open": sum(1 for t in tasks if t.get("status") in c.OPEN_STATUSES)}
    for status in COUNTED:
        counts[status] = sum(1 for t in tasks if t.get("status") == status)
    counts["ready_for_qa"] += sum(1 for t in tasks if t.get("status") == "qa_in_progress")
    requirements = [r for r in data.requirements if r.get("status") != "archived"]
    linked = {rid for t in tasks for rid in t.get("requirement_ids") or []}
    milestones = [m for m in data.milestones if m.get("status") in ("planned", "active")]
    milestones.sort(key=lambda m: (m.get("target_date") is None, m.get("target_date") or "", int(m.get("number", 0))))
    return {
        "tasks": tasks,
        "counts": counts,
        "requirements": {
            "total": len(requirements),
            "verified": sum(1 for r in requirements if r.get("status") == "verified"),
            "with_tasks": sum(1 for r in requirements if r["requirement_id"] in linked),
        },
        "milestones": [
            {**milestone_summary(m), "project_id": project_id, "progress": milestone_progress(m, data)}
            for m in milestones[:MAX_MILESTONES]
        ],
    }


def _finish(counts: dict[str, int], requirements: dict[str, int], milestones: list, sync: int) -> dict[str, Any]:
    return {
        **counts,
        "sync_failures": sync,
        "requirements": {
            **requirements,
            "coverage_percent": c.percentage(requirements["with_tasks"], requirements["total"]),
        },
        "milestones": milestones,
        "links": dict(LINKS),
    }


def project_overview(account_id: str, project_id: str) -> dict[str, Any]:
    c.work_pk(account_id, project_id)
    parts = _project_parts(account_id, project_id)
    conns, binds = _integration(account_id)
    out = _finish(
        parts["counts"],
        parts["requirements"],
        parts["milestones"],
        _sync_failures(parts["tasks"], conns, binds, project_id),
    )
    out["project_id"] = project_id
    return out


def account_overview(account_id: str) -> dict[str, Any]:
    projects = [p for p in load_projects(account_id) if p.get("status") != "archived"]
    projects.sort(key=lambda p: p.get("updated_at") or "", reverse=True)
    included = projects[:MAX_PROJECTS]
    counts = {name: 0 for name in ("open", *COUNTED)}
    requirements = {"total": 0, "verified": 0, "with_tasks": 0}
    milestones: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    for project in included:
        parts = _project_parts(account_id, project["project_id"])
        for name in counts:
            counts[name] += parts["counts"][name]
        for name in requirements:
            requirements[name] += parts["requirements"][name]
        for ms in parts["milestones"]:
            milestones.append({**ms, "project_name": project.get("name")})
        tasks.extend(parts["tasks"])
    milestones.sort(key=lambda m: (m.get("target_date") is None, m.get("target_date") or ""))
    conns, binds = _integration(account_id)
    out = _finish(counts, requirements, milestones[:MAX_MILESTONES], _sync_failures(tasks, conns, binds, None))
    out["projects_included"] = len(included)
    out["truncated"] = len(projects) > MAX_PROJECTS
    return out


def project_route(ctx):
    return ok(project_overview(ctx.account_id, ctx.path("projectId")))


def account_route(ctx):
    return ok(account_overview(ctx.account_id))


ROUTES = {
    "GET /v1/projects/{projectId}/work/overview": project_route,
    "GET /v1/work/overview": account_route,
}

__all__ = ["ROUTES", "account_overview", "project_overview"]
