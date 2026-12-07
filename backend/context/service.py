"""Read-only, tenant-scoped project context snapshots (v0.6 preparation; no AI here).

Every public function takes ``(account_id, project_id, …)`` and returns a **snapshot**::

    {
      "kind": "tasks",
      "project_id": "prj_…",
      "items": [...],              # or "data": {...} for single-object snapshots
      "count": 12, "total": 40, "limit": 25, "truncated": true,
      "provenance": {"sources": ["work.tasks"], "generated_at": "…", "data_as_of": "…"},
      "redactions": ["…"],
      "explanation": "Open tasks first, then most recently updated."
    }

Guarantees (tested in ``backend/tests/test_context_service.py``):

* **Tenant scoping**: the project must belong to ``account_id`` (otherwise ``404 not_found``, the same answer as for
  an unknown project, so ids cannot be probed). Every loaded item is re-checked against ``account_id``.
* **Bounds**: every list is capped (``limit`` is clamped to ``1..MAX_LIMIT[kind]``), text is clipped, and the result
  says whether it was truncated.
* **Redaction**: only whitelisted fields leave this module; free text passes through the platform's secret masking
  and is clipped; prompts, logs, credentials, hostnames, e-mail addresses of actors and raw provider output are never
  included.
* **Read-only**: nothing here writes, dispatches, approves or applies anything. See
  ``docs/architecture/ai-context-interfaces.md`` for how a future AI subsystem must use these functions.
"""

from __future__ import annotations

import importlib
import re
from typing import Any

from shared.errors import ApiError, not_found
from shared.timeutil import now_iso

TEXT_LIMIT = 500
TITLE_LIMIT = 200
MAX_LIMIT: dict[str, int] = {
    "requirements": 100,
    "tasks": 200,
    "dependencies": 300,
    "milestones": 50,
    "agents": 50,
    "hosts": 50,
    "executions": 100,
    "github_activity": 100,
    "defects": 100,
    "recommendations": 50,
}
DEFAULT_LIMIT = 25
ACCOUNT_ID_RE = re.compile(r"^acct_[0-9a-f]{32}$")
PROJECT_ID_RE = re.compile(r"^prj_[0-9a-z]{26}$")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BASE_REDACTIONS = ("secrets masked in free text", f"free text clipped to {TEXT_LIMIT} characters")


# ---------------------------------------------------------------- helpers


def _require(account_id: str, project_id: str) -> dict[str, Any]:
    """Tenant gate shared by every snapshot. Unknown and foreign projects are indistinguishable (404)."""
    if not isinstance(account_id, str) or not ACCOUNT_ID_RE.match(account_id):
        raise not_found("Project not found.")
    if not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id):
        raise not_found("Project not found.")
    from projects.service import get_project

    project = get_project(account_id, project_id)  # raises not_found for other accounts' projects
    if project.get("project_id") != project_id:
        raise not_found("Project not found.")
    return project


def _limit(kind: str, limit: int | None) -> int:
    try:
        value = int(limit) if limit is not None else DEFAULT_LIMIT
    except (TypeError, ValueError):
        value = DEFAULT_LIMIT
    return max(1, min(value, MAX_LIMIT[kind]))


def _text(value: Any, limit: int = TEXT_LIMIT) -> str | None:
    if value is None:
        return None
    from execution.redaction import redact_text

    text = EMAIL_RE.sub("[email]", redact_text(str(value)))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _mine(items: list[dict[str, Any]], account_id: str) -> list[dict[str, Any]]:
    return [i for i in items if i.get("account_id", account_id) == account_id]


def _as_of(items: list[dict[str, Any]], *fields: str) -> str | None:
    stamps = [str(i.get(f)) for i in items for f in (fields or ("updated_at",)) if i.get(f)]
    return max(stamps) if stamps else None


def _snapshot(
    kind: str,
    project_id: str,
    sources: list[str],
    *,
    items: list[dict[str, Any]] | None = None,
    data: dict[str, Any] | None = None,
    total: int | None = None,
    limit: int | None = None,
    data_as_of: str | None = None,
    explanation: str = "",
    redactions: tuple[str, ...] = BASE_REDACTIONS,
    available: bool = True,
) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": kind, "project_id": project_id, "available": available}
    if items is not None:
        out["items"] = items
        out["count"] = len(items)
        out["total"] = total if total is not None else len(items)
        out["limit"] = limit
        out["truncated"] = out["total"] > len(items)
    if data is not None:
        out["data"] = data
    out["provenance"] = {"sources": sources, "generated_at": now_iso(), "data_as_of": data_as_of}
    out["redactions"] = list(redactions)
    out["explanation"] = explanation
    return out


def _optional(module: str) -> Any:
    try:
        return importlib.import_module(module)
    except ImportError:
        return None


# ---------------------------------------------------------------- snapshots


def project_info(account_id: str, project_id: str) -> dict[str, Any]:
    project = _require(account_id, project_id)
    data = {
        "project_id": project_id,
        "name": _text(project.get("name"), TITLE_LIMIT),
        "description": _text(project.get("description")),
        "status": project.get("status"),
        "default_branch": project.get("default_branch"),
        "repository_count": len(project.get("repository_ids") or []),
        "agent_count": len(project.get("agent_ids") or []),
        "created_at": project.get("created_at"),
        "updated_at": project.get("updated_at"),
    }
    return _snapshot(
        "project",
        project_id,
        ["projects.service"],
        data=data,
        data_as_of=project.get("updated_at"),
        explanation="Project name, status and how many repositories and agents are linked (no owner contact data).",
    )


def requirements(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from work.requirements import load_requirements

    cap = _limit("requirements", limit)
    loaded = _mine(load_requirements(account_id, project_id), account_id)
    loaded.sort(key=lambda r: (r.get("status") in ("verified", "rejected", "obsolete"), -(_int(r.get("number")) or 0)))
    items = [
        {
            "requirement_id": r.get("requirement_id"),
            "key": r.get("key"),
            "title": _text(r.get("title"), TITLE_LIMIT),
            "description": _text(r.get("description")),
            "type": r.get("type"),
            "priority": r.get("priority"),
            "status": r.get("status", "draft"),
            "acceptance_criteria_count": len(r.get("acceptance_criteria") or []),
            "test_case_count": len(r.get("test_case_ids") or []),
            "updated_at": r.get("updated_at"),
        }
        for r in loaded[:cap]
    ]
    return _snapshot(
        "requirements",
        project_id,
        ["work.requirements"],
        items=items,
        total=len(loaded),
        limit=cap,
        data_as_of=_as_of(loaded),
        explanation="Open requirements first, newest number first.",
    )


def tasks(account_id: str, project_id: str, *, limit: int | None = None, status: str | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from work import common as wc
    from work.tasks import load_tasks, summary

    cap = _limit("tasks", limit)
    loaded = _mine(load_tasks(account_id, project_id), account_id)
    if status:
        loaded = [t for t in loaded if t.get("status") == status]
    loaded.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
    open_first = sorted(loaded, key=lambda t: t.get("status") in wc.CLOSED_STATUSES)  # stable: newest first within
    items = []
    for task in open_first[:cap]:
        row = summary(task)
        row["title"] = _text(row.get("title"), TITLE_LIMIT)
        row.pop("assigned_developer", None)  # a person's identity is not needed for planning context
        row["acceptance_criteria_count"] = len(task.get("acceptance_criteria") or [])
        items.append(row)
    return _snapshot(
        "tasks",
        project_id,
        ["work.tasks"],
        items=items,
        total=len(loaded),
        limit=cap,
        data_as_of=_as_of(loaded),
        explanation="Open tasks before closed ones" + (f"; filtered to status '{status}'" if status else "") + ".",
        redactions=(*BASE_REDACTIONS, "assigned developer omitted"),
    )


def dependencies(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from work import common as wc
    from work.keys import DEP, work_partition

    cap = _limit("dependencies", limit)
    edges = _mine(
        wc.load_all(work_partition(account_id, project_id), DEP, maximum=MAX_LIMIT["dependencies"] * 2), account_id
    )
    items = [
        {
            "task_id": e.get("task_id"),
            "prerequisite_task_id": e.get("prerequisite_task_id"),
            "prerequisite_project_id": e.get("prerequisite_project_id") or project_id,
            "type": e.get("type"),
            "gating": e.get("type") in wc.GATING_DEPENDENCY_TYPES,
        }
        for e in edges[:cap]
    ]
    return _snapshot(
        "dependencies",
        project_id,
        ["work.dependencies"],
        items=items,
        total=len(edges),
        limit=cap,
        data_as_of=_as_of(edges, "created_at"),
        explanation="Task dependency edges stored in this project; gating edges block the dependent task.",
    )


def milestones(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from work import common as wc
    from work.keys import MS, work_partition

    cap = _limit("milestones", limit)
    loaded = _mine(wc.load_all(work_partition(account_id, project_id), MS), account_id)
    loaded.sort(key=lambda m: (m.get("status") in ("completed", "cancelled"), str(m.get("target_date") or "9999")))
    items = [
        {
            "milestone_id": m.get("milestone_id"),
            "key": m.get("key"),
            "name": _text(m.get("name"), TITLE_LIMIT),
            "status": m.get("status", "planned"),
            "target_date": m.get("target_date"),
            "requirement_count": len(m.get("requirement_ids") or []),
            "release_candidate_id": m.get("release_candidate_id"),
        }
        for m in loaded[:cap]
    ]
    return _snapshot(
        "milestones",
        project_id,
        ["work.milestones"],
        items=items,
        total=len(loaded),
        limit=cap,
        data_as_of=_as_of(loaded),
        explanation="Active milestones first, nearest target date first.",
    )


def agents(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    project = _require(account_id, project_id)
    from dashboard import queries

    cap = _limit("agents", limit)
    ids = sorted(project.get("agent_ids") or [])
    items = []
    for agent_id in ids[:cap]:
        try:
            agent = queries.get_agent(account_id, agent_id)  # keyed by account_id: never another tenant's agent
        except ApiError:
            continue  # linked agent no longer exists
        items.append(
            {
                "agent_id": agent.get("agent_id"),
                "agent_name": _text(agent.get("agent_name"), TITLE_LIMIT),
                "effective_status": agent.get("effective_status"),
                "connectivity": agent.get("connectivity"),
                "last_seen_at": agent.get("last_seen_at"),
                "assignment": _text(agent.get("assignment"), TITLE_LIMIT),
                "provider": (agent.get("ai") or {}).get("provider"),
            }
        )
    return _snapshot(
        "agents",
        project_id,
        ["projects.service", "dashboard.queries"],
        items=items,
        total=len(ids),
        limit=cap,
        data_as_of=_as_of(items, "last_seen_at"),
        explanation="Reporting agents linked to the project and their observed connectivity.",
        redactions=(*BASE_REDACTIONS, "latest message text, data and host names omitted"),
    )


def host_availability(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from execution import settings as exec_settings
    from hosts import hosts as host_store

    cap = _limit("hosts", limit)
    settings = exec_settings.get_settings(account_id)
    loaded = [
        h
        for h in host_store.load_hosts(account_id)
        if not h.get("deregistered_at")
        and (not h.get("supported_project_ids") or project_id in (h.get("supported_project_ids") or []))
    ]
    items = []
    for host in loaded[:cap]:
        status = host_store.host_status(host, settings)
        slots = host_store.effective_max_concurrent(host)
        items.append(
            {
                "host_id": host.get("host_id"),
                "display_name": _text(host.get("display_name") or "host", TITLE_LIMIT),
                "status": status,
                "execution_enabled": bool(host.get("execution_enabled", False)),
                "available_slots": max(0, slots - host_store.running_count(host))
                if status in ("online", "busy")
                else 0,
                "providers": sorted(
                    str(p.get("provider"))
                    for p in host.get("providers") or []
                    if isinstance(p, dict) and p.get("available")
                ),
                "last_heartbeat_at": host.get("last_heartbeat_at"),
            }
        )
    return _snapshot(
        "host_availability",
        project_id,
        ["hosts.hosts", "execution.settings"],
        data={
            "remote_execution_enabled": bool(settings.get("remote_execution_enabled")),
            "emergency_stop": bool(settings.get("emergency_stop")),
        },
        items=items,
        total=len(loaded),
        limit=cap,
        data_as_of=_as_of(loaded, "last_heartbeat_at"),
        explanation="Hosts that may serve this project, with their observed status and free slots.",
        redactions=(*BASE_REDACTIONS, "hostnames, OS details, errors and conflicts omitted"),
    )


def execution_history(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from execution.jobs import load_jobs

    cap = _limit("executions", limit)
    loaded = [j for j in _mine(load_jobs(account_id), account_id) if j.get("project_id") == project_id]
    loaded.sort(key=lambda j: str(j.get("created_at") or ""), reverse=True)
    items = [
        {
            "job_id": j.get("job_id"),
            "task_id": j.get("task_id"),
            "task_key": j.get("task_key"),
            "status": j.get("status"),
            "attempt": _int(j.get("attempt")) or 0,
            "provider": j.get("provider"),
            "simulated": j.get("provider") == "simulated",
            "host_id": j.get("host_id"),
            "created_at": j.get("created_at"),
            "started_at": j.get("started_at"),
            "finished_at": j.get("finished_at"),
            "error_code": (j.get("error") or {}).get("code") if isinstance(j.get("error"), dict) else None,
        }
        for j in loaded[:cap]
    ]
    return _snapshot(
        "execution_history",
        project_id,
        ["execution.jobs"],
        items=items,
        total=len(loaded),
        limit=cap,
        data_as_of=_as_of(loaded),
        explanation="Most recent remote jobs of this project (status and timing only).",
        redactions=(*BASE_REDACTIONS, "prompts, parameters, logs, results and approver identities omitted"),
    )


def github_activity(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from activity.service import query_activity

    cap = _limit("github_activity", limit)
    events, _page = query_activity(account_id, {"category": "github"}, cap, project_id=project_id)
    events = [e for e in events if project_id in (e.get("project_ids") or [])]
    items = [
        {
            "event_id": e.get("event_id"),
            "occurred_at": e.get("occurred_at"),
            "type": e.get("type"),
            "title": _text(e.get("title"), TITLE_LIMIT),
            "repo_name": e.get("repo_name"),
            "severity": e.get("severity"),
        }
        for e in events[:cap]
    ]
    return _snapshot(
        "github_activity",
        project_id,
        ["activity.service"],
        items=items,
        total=len(items),
        limit=cap,
        data_as_of=_as_of(items, "occurred_at"),
        explanation="Newest GitHub events (pushes, pull requests, checks) recorded for this project.",
        redactions=(*BASE_REDACTIONS, "event details, actors and URLs omitted"),
    )


def qa_results(account_id: str, project_id: str) -> dict[str, Any]:
    _require(account_id, project_id)
    from qa.overview import project_summary

    summary = project_summary(account_id, project_id)
    runs = summary.get("recent_runs") or []
    automated = summary.get("latest_automated") or []
    data = {
        "coverage": summary.get("coverage") or {},
        "open_defect_count": len(summary.get("open_defects") or []),
        "recent_runs": [
            {k: r.get(k) for k in ("run_id", "status", "environment", "created_at", "progress") if k in r}
            for r in runs[:10]
        ],
        "latest_automated": [
            {k: r.get(k) for k in ("report_id", "suite", "status", "received_at", "totals") if k in r}
            for r in automated[:10]
        ],
    }
    return _snapshot(
        "qa_results",
        project_id,
        ["qa.overview"],
        data=data,
        data_as_of=_as_of([*runs, *automated], "created_at", "received_at"),
        explanation="QA coverage, the latest manual runs and automated reports.",
        redactions=(*BASE_REDACTIONS, "test output, evidence and tester identities omitted"),
    )


def defects(account_id: str, project_id: str, *, limit: int | None = None, open_only: bool = True) -> dict[str, Any]:
    _require(account_id, project_id)
    from qa import common as qc
    from qa.keys import DEFECT, qa_partition

    cap = _limit("defects", limit)
    loaded = _mine(qc.load_all(qa_partition(account_id, project_id), DEFECT), account_id)
    loaded = [d for d in loaded if str(d.get("sk", "")).startswith(DEFECT) and d.get("defect_id")]
    if open_only:
        loaded = [d for d in loaded if d.get("status") in qc.DEFECT_OPEN_STATUSES]
    rank = {s: i for i, s in enumerate(qc.DEFECT_SEVERITIES)}
    loaded.sort(key=lambda d: (rank.get(d.get("severity"), 9), str(d.get("updated_at") or "")))
    items = [
        {
            "defect_id": d.get("defect_id"),
            "key": d.get("key"),
            "title": _text(d.get("title"), TITLE_LIMIT),
            "severity": d.get("severity"),
            "priority": d.get("priority"),
            "status": d.get("status"),
            "updated_at": d.get("updated_at"),
        }
        for d in loaded[:cap]
    ]
    return _snapshot(
        "defects",
        project_id,
        ["qa.defects"],
        items=items,
        total=len(loaded),
        limit=cap,
        data_as_of=_as_of(loaded),
        explanation=("Open defects" if open_only else "Defects") + ", most severe first.",
        redactions=(*BASE_REDACTIONS, "reproduction steps, evidence and reporter identities omitted"),
    )


def release_readiness(account_id: str, project_id: str) -> dict[str, Any]:
    """A simple, explainable verdict derived from existing data (not the QA Manager's formal assessment)."""
    _require(account_id, project_id)
    from work import common as wc

    reqs = requirements(account_id, project_id, limit=MAX_LIMIT["requirements"])
    task_snap = tasks(account_id, project_id, limit=MAX_LIMIT["tasks"])
    defect_snap = defects(account_id, project_id, limit=MAX_LIMIT["defects"])
    reasons: list[str] = []
    blocking_defects = [d for d in defect_snap["items"] if d.get("severity") in ("critical", "high")]
    if blocking_defects:
        reasons.append(f"{len(blocking_defects)} open critical/high defect(s)")
    unverified = [r for r in reqs["items"] if r.get("status") not in ("verified", "rejected", "obsolete")]
    if unverified:
        reasons.append(f"{len(unverified)} requirement(s) not verified")
    open_tasks = [t for t in task_snap["items"] if t.get("status") not in wc.CLOSED_STATUSES | wc.DONE_STATUSES]
    if open_tasks:
        reasons.append(f"{len(open_tasks)} task(s) not done")
    truncated = any(s["truncated"] for s in (reqs, task_snap, defect_snap))
    nothing = not (reqs["total"] or task_snap["total"])
    verdict = "unknown" if nothing else ("not_ready" if reasons else "ready")
    if truncated and verdict == "ready":
        verdict = "unknown"
        reasons.append("data was truncated; not every item was checked")
    return _snapshot(
        "release_readiness",
        project_id,
        ["work.requirements", "work.tasks", "qa.defects"],
        data={"verdict": verdict, "reasons": reasons, "truncated": truncated},
        data_as_of=max(
            [s["provenance"]["data_as_of"] for s in (reqs, task_snap, defect_snap) if s["provenance"]["data_as_of"]],
            default=None,
        ),
        explanation="ready only when no critical/high defect is open, every requirement is verified (or closed) and "
        "every task is done; 'unknown' when there is nothing to judge or data was truncated.",
    )


def budget_info(account_id: str, project_id: str) -> dict[str, Any]:
    _require(account_id, project_id)
    module = _optional("execution.budgets")
    getter = getattr(module, "get_project_policy", None) if module else None
    if not callable(getter):
        return _snapshot(
            "budget",
            project_id,
            [],
            data={},
            available=False,
            explanation="Budget information is not available in this deployment.",
        )
    policy = getter(account_id, project_id) or {}
    data = {
        k: (str(policy[k]) if policy.get(k) is not None else None)
        for k in ("daily_limit_usd", "monthly_limit_usd", "max_job_duration_seconds")
        if k in policy
    }
    data["require_hard_cost_limit"] = bool(policy.get("require_hard_cost_limit"))
    data["cost_kind_note"] = "only provider-reported costs are enforced as hard limits; other amounts are estimates"
    return _snapshot(
        "budget",
        project_id,
        ["execution.budgets"],
        data=data,
        data_as_of=policy.get("updated_at"),
        explanation="Project spending limits. Amounts are limits, not spend; estimated costs are never exact.",
    )


def workflow_recommendations(account_id: str, project_id: str, *, limit: int | None = None) -> dict[str, Any]:
    _require(account_id, project_id)
    from rules.store import list_recommendations

    cap = _limit("recommendations", limit)
    page, _cursor = list_recommendations(account_id, {"status": "pending", "project_id": project_id}, cap)
    items = [
        {
            "recommendation_id": r.get("recommendation_id"),
            "rule_id": r.get("rule_id"),
            "kind": r.get("kind"),
            "title": _text(r.get("title"), TITLE_LIMIT),
            "description": _text(r.get("description")),
            "status": r.get("status"),
            "created_at": r.get("created_at"),
        }
        for r in page
        if r.get("project_id") == project_id
    ]
    return _snapshot(
        "workflow_recommendations",
        project_id,
        ["rules.store"],
        items=items,
        total=len(items),
        limit=cap,
        data_as_of=_as_of(items, "created_at"),
        explanation="Pending rule recommendations. Applying one always requires a signed-in user (existing "
        "recommendation → user-apply path); this snapshot cannot apply anything.",
        redactions=(*BASE_REDACTIONS, "action parameters omitted"),
    )


SNAPSHOTS = {
    "project": project_info,
    "requirements": requirements,
    "tasks": tasks,
    "dependencies": dependencies,
    "milestones": milestones,
    "agents": agents,
    "host_availability": host_availability,
    "execution_history": execution_history,
    "github_activity": github_activity,
    "qa_results": qa_results,
    "defects": defects,
    "release_readiness": release_readiness,
    "budget": budget_info,
    "workflow_recommendations": workflow_recommendations,
}

__all__ = ["MAX_LIMIT", "SNAPSHOTS", *(f.__name__ for f in SNAPSHOTS.values())]
