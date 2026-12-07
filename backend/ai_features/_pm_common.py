"""Shared helpers of the AI Project Manager features (PML02, v0.6). Not a feature module (leading underscore: the
engine's auto-discovery skips it).

* Schema fragments in the engine's strict output subset (every object closed, every property required).
* Deterministic, tenant-scoped *measured facts* (task counts, milestone dates, dependency graph facts) delivered to
  the model as context items, so percentages and critical paths come from defined denominators, not from the model.
* ``propose``: the only write path of these features — it creates **pending** recommendations through the
  Recommendation store (``ai_features.recommendations.create``, owned by PML03). Nothing is applied, executed,
  approved or changed here.

Every function takes the *authenticated* account id (``ContextRequest.account_id`` / ``RunOutcome.account_id``),
never an id from run input or model output.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from ai_engine.features import ContextItem, ContextRequest, RunOutcome
from shared.logs import get_logger, log

logger = get_logger("ai_features.pm")

SUBSYSTEM = "pm"
METRICS_SOURCE = "ai_features.pm.metrics"
TASK_ID_RE = re.compile(r"^tsk_[0-9a-z]{26}$")
REQUIREMENT_ID_RE = re.compile(r"^req_[0-9a-z]{26}$")
MAX_RECOMMENDATIONS_PER_RUN = 30
SIMULATED_NOTE = "Simulated output for development and tests; not produced by a real model."

TASK_PRIORITIES = ("critical", "high", "medium", "low", "backlog")
SEVERITIES = ("info", "low", "medium", "high", "critical")

# ---------------------------------------------------------------- schema fragments


def text(max_length: int) -> dict[str, Any]:
    return {"type": "string", "maxLength": max_length}


def nullable_text(max_length: int) -> dict[str, Any]:
    return {"type": ["string", "null"], "maxLength": max_length}


def enum(*values: str) -> dict[str, Any]:
    return {"type": "string", "enum": list(values)}


def array(items: dict[str, Any], max_items: int) -> dict[str, Any]:
    return {"type": "array", "items": items, "maxItems": max_items}


def obj(properties: dict[str, Any]) -> dict[str, Any]:
    """Closed object with every property required (the engine's strict subset)."""
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


EVIDENCE = array(text(200), 10)
STRINGS = array(text(400), 10)
FINDING = obj(
    {
        "title": text(200),
        "detail": text(1000),
        "severity": enum(*SEVERITIES),
        "evidence_refs": EVIDENCE,
    }
)


def findings(max_items: int = 10) -> dict[str, Any]:
    return array(FINDING, max_items)


def input_schema(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(required), "properties": properties}


# ---------------------------------------------------------------- prompt text shared by every PM feature

SYSTEM_BASE = (
    "You are the AI Project Manager of PJS Midnight Labs, assisting the owner of a software project. You analyse "
    "and recommend; you never act. Distinguish measured facts (from the data blocks, cited with evidence_refs) from "
    "your interpretation and recommendations. Use the measured facts in 'metric:' items for any count or "
    "percentage; never invent percentages, probabilities, precise risk scores or completion estimates without a "
    "defined denominator. Never claim a project is production-ready: completed tasks or passing automated tests are "
    "not sufficient evidence. When information is missing, say so in missing_information."
)


def simulated_label() -> str:
    return SIMULATED_NOTE


# ---------------------------------------------------------------- refs


def refs_of(refs: tuple[str, ...] | list[str], prefix: str) -> list[str]:
    return [r for r in refs if r.startswith(prefix)]


def ref_id(ref: str, prefix: str) -> str | None:
    return ref[len(prefix) :] if ref.startswith(prefix) else None


# ---------------------------------------------------------------- measured facts (tenant-scoped, deterministic)


def _today() -> date:
    from shared.timeutil import now

    return now().date()


def task_metrics_item(account_id: str, project_id: str) -> ContextItem:
    """Counts of the project's tasks by status with explicit denominators (no estimates)."""
    from qa.common import MAX_ITEMS_LOADED
    from work import common as wc
    from work.tasks import load_tasks

    tasks = load_tasks(account_id, project_id)
    by_status: dict[str, int] = {}
    for t in tasks:
        status = str(t.get("status") or "backlog")
        by_status[status] = by_status.get(status, 0) + 1
    counted = [t for t in tasks if t.get("status") not in ("cancelled", "archived")]
    done = [t for t in counted if t.get("status") in wc.DONE_STATUSES]
    data = {
        "definition": "Task counts by status. completion = tasks verified or completed / tasks not cancelled or "
        "archived. Counts only; they say nothing about quality or release readiness.",
        "total_tasks": len(tasks),
        "by_status": dict(sorted(by_status.items())),
        "open": sum(1 for t in tasks if t.get("status") in wc.OPEN_STATUSES),
        "blocked": by_status.get("blocked", 0),
        "in_active_development": sum(1 for t in tasks if t.get("status") in wc.WORK_STATUSES),
        "completion": {"numerator": len(done), "denominator": len(counted)},
        "loaded_limit_reached": len(tasks) >= MAX_ITEMS_LOADED,
    }
    return ContextItem("metric:task_status", "metrics", METRICS_SOURCE, data, project_id)


def milestone_metrics_item(account_id: str, project_id: str) -> ContextItem:
    from work import common as wc
    from work.keys import MS, work_partition

    loaded = [
        m
        for m in wc.load_all(work_partition(account_id, project_id), MS)
        if m.get("account_id", account_id) == account_id
    ]
    today = _today().isoformat()
    overdue = [
        m.get("milestone_id")
        for m in loaded
        if m.get("status") not in ("completed", "cancelled") and m.get("target_date") and m["target_date"] < today
    ]
    upcoming = sorted(
        (m for m in loaded if m.get("status") not in ("completed", "cancelled") and m.get("target_date")),
        key=lambda m: str(m.get("target_date")),
    )
    data = {
        "definition": "Milestones whose target date is before today and that are not completed or cancelled.",
        "today": today,
        "total": len(loaded),
        "overdue_count": len(overdue),
        "overdue_milestone_ids": overdue[:20],
        "next_target_dates": [
            {"milestone_id": m.get("milestone_id"), "target_date": m.get("target_date")} for m in upcoming[:5]
        ],
    }
    return ContextItem("metric:milestones", "metrics", METRICS_SOURCE, data, project_id)


def dependency_facts_item(account_id: str, project_id: str) -> ContextItem:
    """Graph facts over gating dependency edges between open tasks: cycles and the longest open chain."""
    from work import common as wc
    from work.keys import DEP, work_partition
    from work.tasks import load_tasks

    tasks = {t.get("task_id"): t for t in load_tasks(account_id, project_id)}
    open_ids = {tid for tid, t in tasks.items() if t.get("status") not in wc.CLOSED_STATUSES | wc.DONE_STATUSES}
    edges = [
        e
        for e in wc.load_all(work_partition(account_id, project_id), DEP, maximum=600)
        if e.get("account_id", account_id) == account_id and e.get("type") in wc.GATING_DEPENDENCY_TYPES
    ]
    graph: dict[str, list[str]] = {}
    for e in edges:
        a, b = e.get("task_id"), e.get("prerequisite_task_id")
        if a in open_ids and b in open_ids and a != b:
            graph.setdefault(a, []).append(b)
    cycles = _cycles(graph)
    chain = _longest_chain(graph) if not cycles else []
    data = {
        "definition": "Computed from gating dependency edges (prerequisite/blocks) between open tasks of this project. "
        "longest_open_chain lists task ids from the dependent task to its deepest open prerequisite.",
        "gating_edges_between_open_tasks": sum(len(v) for v in graph.values()),
        "cycles": cycles[:5],
        "longest_open_chain": chain[:25],
        "longest_open_chain_length": len(chain),
    }
    return ContextItem("metric:dependencies", "metrics", METRICS_SOURCE, data, project_id)


def _cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    found: list[list[str]] = []
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str, depth: int) -> None:
        if len(found) >= 5 or depth > 500:
            return
        state[node] = 1
        stack.append(node)
        for nxt in graph.get(node, []):
            if state.get(nxt) == 1:
                found.append(stack[stack.index(nxt) :][:25])
            elif state.get(nxt) is None:
                visit(nxt, depth + 1)
        stack.pop()
        state[node] = 2

    for start in sorted(graph):
        if state.get(start) is None:
            visit(start, 0)
    return found


def _longest_chain(graph: dict[str, list[str]]) -> list[str]:
    memo: dict[str, list[str]] = {}

    def longest(node: str, depth: int) -> list[str]:
        if node in memo:
            return memo[node]
        best: list[str] = []
        if depth < 500:
            for nxt in graph.get(node, []):
                candidate = longest(nxt, depth + 1)
                if len(candidate) > len(best):
                    best = candidate
        memo[node] = [node, *best]
        return memo[node]

    result: list[str] = []
    for node in sorted(graph):
        chain = longest(node, 0)
        if len(chain) > len(result):
            result = chain
    return result


def project_facts(req: ContextRequest, *, dependencies: bool = False) -> list[ContextItem]:
    """Measured facts for one project of the authenticated account (the engine already checked the project)."""
    if not req.project_id:
        return []
    items = [task_metrics_item(req.account_id, req.project_id), milestone_metrics_item(req.account_id, req.project_id)]
    if dependencies:
        items.append(dependency_facts_item(req.account_id, req.project_id))
    return items


# ---------------------------------------------------------------- recommendations (pending only)


def _store():
    from ai_features import recommendations  # PML03's Recommendation store

    return recommendations


def _drop_none(value: Any) -> Any:
    """Recursively drop None values. The store persists items without None (DynamoDB), and its approval hash is
    recomputed from the stored item, so a None in ``action``/``targets`` would make the recommendation unapprovable."""
    if isinstance(value, dict):
        return {k: _drop_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_drop_none(v) for v in value]
    return value


def propose(
    outcome: RunOutcome,
    *,
    kind: str,
    title: str,
    summary: str,
    action: dict[str, Any],
    targets: list[dict[str, Any]],
    evidence: list[str],
    risks: list[str] | None = None,
    expected_outcome: str = "",
    impact: str = "low",
    project_id: str | None = None,
) -> str | None:
    """Create one **pending** recommendation for the run's own account. Returns its id (None when the store refused
    it). The status is always ``proposed``: approval and application happen only in the Recommendation Center with
    the user's own permissions and the existing Orchestrator controls."""
    allowed_evidence = set(outcome.refs)
    rec = _store().create(
        outcome.account_id,
        kind=kind,
        title=title[:200],
        summary=summary[:2000],
        action=_drop_none(action),
        targets=_drop_none(targets),
        evidence=[{"ref": r} for r in evidence if r in allowed_evidence][:10],
        risks=[str(r)[:400] for r in (risks or [])][:10],
        costs=None,
        expected_outcome=expected_outcome[:1000],
        impact=impact,
        project_id=project_id if project_id is not None else outcome.project_id,
        source_run_id=outcome.run_id,
        feature=outcome.feature,
        status="proposed",
        # The run record is finalised after on_result, so the store cannot derive this from source_run_id yet.
        simulated=bool(outcome.simulated),
    )
    if isinstance(rec, dict):
        return rec.get("recommendation_id") or rec.get("rec_id") or rec.get("id")
    return None


def propose_all(outcome: RunOutcome, proposals: list[dict[str, Any]]) -> dict[str, Any]:
    """Create at most ``MAX_RECOMMENDATIONS_PER_RUN`` pending recommendations; one failing proposal does not stop
    the others (failures are counted by error type, never with content)."""
    ids: list[str] = []
    failed: dict[str, int] = {}
    for proposal in proposals[:MAX_RECOMMENDATIONS_PER_RUN]:
        try:
            rec_id = propose(outcome, **proposal)
        except Exception as exc:  # the store validates per kind; a refusal must not fail the run
            name = type(exc).__name__
            failed[name] = failed.get(name, 0) + 1
            log(logger, logging.WARNING, "pm recommendation refused", run_id=outcome.run_id, error=name)
            continue
        if rec_id:
            ids.append(str(rec_id))
    out: dict[str, Any] = {"recommendation_ids": ids}
    if failed:
        out["recommendations_refused"] = failed
    if len(proposals) > MAX_RECOMMENDATIONS_PER_RUN:
        out["recommendations_truncated"] = len(proposals) - MAX_RECOMMENDATIONS_PER_RUN
    return out


def current_task(account_id: str, project_id: str, task_id: str) -> dict[str, Any] | None:
    """The stored task of the authenticated account (None when unknown, malformed or foreign)."""
    if not TASK_ID_RE.match(task_id or ""):
        return None
    from shared.errors import ApiError
    from work.tasks import get_task

    try:
        return get_task(account_id, project_id, task_id, consistent=True)
    except ApiError:
        return None
