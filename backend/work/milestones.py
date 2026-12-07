"""Milestones (v0.4): lightweight release planning with explainable progress.

Storage: ``MS#<milestone_id>`` in the project's work partition (optimistic concurrency on
``version``), key ``MS-<n>`` from ``SEQ#ms``. Tasks join a milestone through
``task.milestone_id``; defects through the linked tasks' ``defect_ids``; QA progress through
``test_plan_ids`` (QA ``PlanProgress``); release readiness through ``release_candidate_id``
(the QA release candidate's latest assessment status).

Progress never invents numbers: a percentage is ``null`` when there is nothing to divide by,
and ``explanation`` states how every number was computed and what is unknown (unsynchronized
pull requests, missing plans or release candidates, defects that no longer exist).

Milestone dependencies (``depends_on``) are milestones of the same project; a change that
would close a cycle is rejected with ``409 dependency_cycle``.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from activity.service import record_activity
from qa import common as qa_common
from qa.keys import ASSESS, PLAN, RC
from shared import db
from shared.errors import bad_request, conflict
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .keys import MS, MS_SEQ_SK, REQ
from .requirements import (
    ProjectData,
    batch_get,
    check_qa_links,
    next_number,
    plain,
    requirement_summary,
    task_summary,
)

MAX_MILESTONES = 500
MAX_LINKS = 100
MAX_DEPENDS = 20
MAX_CRITERIA = 50
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CRITERION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
INPUT_FIELDS = {
    "name",
    "description",
    "target_date",
    "status",
    "requirement_ids",
    "test_plan_ids",
    "depends_on",
    "completion_criteria",
    "release_candidate_id",
    "expected_version",
}
# Status groups used by MilestoneProgress.counts. ``qa_failed`` is rework: it counts as development.
STATUS_GROUPS: dict[str, frozenset[str]] = {
    "open": frozenset({"backlog", "planning", "ready_for_development", "assigned"}),
    "in_development": frozenset({"in_development", "code_review", "integration", "qa_failed"}),
    "blocked": frozenset({"blocked"}),
    "ready_for_qa": frozenset({"ready_for_qa", "qa_in_progress"}),
    "verified": frozenset({"verified"}),
    "completed": frozenset({"completed"}),
    "cancelled": frozenset({"cancelled"}),
}


# ---------------------------------------------------------------- data


class MilestoneData(ProjectData):
    """``ProjectData`` plus QA plans/runs and milestones (each loaded once, bounded)."""

    def __init__(self, account_id: str, project_id: str) -> None:
        super().__init__(account_id, project_id)
        self._runs: dict[str, list[dict[str, Any]]] | None = None
        self._milestones: list[dict[str, Any]] | None = None

    @property
    def runs_by_plan(self) -> dict[str, list[dict[str, Any]]]:
        if self._runs is None:
            from qa.plans import load_runs_by_plan

            self._runs = load_runs_by_plan(self.account_id, self.qa_pk)
        return self._runs

    @property
    def milestones(self) -> list[dict[str, Any]]:
        if self._milestones is None:
            self._milestones = self._own(c.load_all(self.work_pk, MS, maximum=MAX_MILESTONES))
        return self._milestones

    def plan_progress(self, plan_id: str) -> dict[str, Any] | None:
        from qa.plans import compute_progress, plan_case_items

        plan = c.get_item(self.qa_pk, f"{PLAN}{plan_id}")
        if not plan or plan.get("account_id", self.account_id) != self.account_id:
            return None
        case_ids = [m["case_id"] for m in plan_case_items(self.account_id, self.qa_pk, plan_id)]
        progress, _ = compute_progress(self.runs_by_plan.get(plan_id, []), case_ids)
        return {
            "plan_id": plan_id,
            "name": plan.get("name"),
            "status": plan.get("status", "draft"),
            "pass_rate": progress.get("pass_rate"),
            "total": int(progress.get("total", 0)),
            "passed": int(progress.get("passed", 0)),
            "failed": int(progress.get("failed", 0)),
            "not_run": int(progress.get("not_run", 0)),
        }

    def readiness(self, rc_id: str) -> dict[str, Any] | None:
        rc = c.get_item(self.qa_pk, f"{RC}{rc_id}")
        if not rc or rc.get("account_id", self.account_id) != self.account_id:
            return None
        assessed_at = None
        if rc.get("latest_assessment_id"):
            assessment = c.get_item(self.qa_pk, f"{ASSESS}{rc_id}#{rc['latest_assessment_id']}")
            assessed_at = (assessment or {}).get("assessed_at")
        return {
            "release_candidate_id": rc_id,
            "name": rc.get("name"),
            "status": rc.get("status", "not_assessed"),
            "assessed_at": assessed_at,
        }


# ---------------------------------------------------------------- progress


def _pct_text(value: float | None) -> str:
    return "unknown" if value is None else f"{value}%"


def milestone_progress(ms: dict[str, Any], data: MilestoneData) -> dict[str, Any]:
    """MilestoneProgress with an explanation of how every number was computed."""
    explanation: list[str] = []
    milestone_id = ms["milestone_id"]
    tasks = [t for t in data.tasks if t.get("milestone_id") == milestone_id and t.get("status") != "archived"]
    counts = {name: 0 for name in ("total", *STATUS_GROUPS)}
    counts["total"] = len(tasks)
    for task in tasks:
        for name, statuses in STATUS_GROUPS.items():
            if task.get("status") in statuses:
                counts[name] += 1
                break
    considered = counts["total"] - counts["cancelled"]
    developed = counts["ready_for_qa"] + counts["verified"] + counts["completed"]
    verified = counts["verified"] + counts["completed"]
    development = c.percentage(developed, considered)
    verification = c.percentage(verified, considered)
    if not tasks:
        explanation.append(
            "No tasks are assigned to this milestone, so development and verification progress are unknown."
        )
    else:
        explanation.append(
            f"{counts['total']} task(s) are assigned (archived tasks excluded); "
            f"{counts['cancelled']} cancelled task(s) are excluded from percentages, leaving {considered}."
        )
        if considered:
            explanation.append(
                f"Development progress {_pct_text(development)} = {developed} of {considered} task(s) that reached "
                "ready for QA, QA in progress, verified or completed."
            )
            explanation.append(
                f"Verification progress {_pct_text(verification)} = {verified} of {considered} task(s) verified or "
                "completed by a user. Agent reports, merged pull requests and synchronization never count as "
                "verification."
            )
        else:
            explanation.append("Every assigned task is cancelled, so percentages are unknown.")
    if counts["blocked"]:
        explanation.append(f"{counts['blocked']} task(s) are blocked.")

    # Defects via linked tasks' defect_ids.
    defect_ids = list(dict.fromkeys(d for t in tasks for d in t.get("defect_ids") or []))
    outstanding = missing = 0
    for did in defect_ids:
        defect = data.defects.get(did)
        if defect is None:
            missing += 1
        elif defect.get("status") in qa_common.DEFECT_OPEN_STATUSES:
            outstanding += 1
    if defect_ids:
        explanation.append(
            f"{outstanding} of {len(defect_ids)} defect(s) linked to the milestone's tasks are still open"
            + (f"; {missing} linked defect(s) no longer exist" if missing else "")
            + "."
        )
    else:
        explanation.append("No defects are linked to the milestone's tasks.")

    # QA progress of linked test plans.
    qa_progress = []
    for plan_id in ms.get("test_plan_ids") or []:
        progress = data.plan_progress(plan_id)
        if progress is None:
            explanation.append(f"Test plan {plan_id} no longer exists; its QA progress is unknown.")
            continue
        qa_progress.append(progress)
        explanation.append(
            f"Test plan '{progress['name']}': {progress['passed']} passed, {progress['failed']} failed, "
            f"{progress['not_run']} not run of {progress['total']} case(s) (latest finalized results); "
            f"pass rate {_pct_text(progress['pass_rate'])}."
        )
    if not ms.get("test_plan_ids"):
        explanation.append("No test plans are linked, so QA progress is not tracked for this milestone.")

    # Pull requests of the milestone's tasks (synchronized GitHub data only).
    prs: dict[tuple[str, int], dict[str, Any]] = {}
    for task in tasks:
        for pr in data.task_pull_requests(task):
            prs[(str(pr["repository"]).lower(), int(pr["number"]))] = pr
    pr_counts = {"open": 0, "merged": 0, "closed": 0, "unknown": 0}
    for pr in prs.values():
        if not pr.get("synced"):
            pr_counts["unknown"] += 1
        elif pr.get("merged"):
            pr_counts["merged"] += 1
        elif pr.get("state") == "open":
            pr_counts["open"] += 1
        else:
            pr_counts["closed"] += 1
    if prs:
        explanation.append(
            f"{len(prs)} pull request(s) are linked to the tasks: {pr_counts['merged']} merged, "
            f"{pr_counts['open']} open, {pr_counts['closed']} closed without merge, "
            f"{pr_counts['unknown']} not synchronized (state unknown)."
        )

    readiness = None
    rc_id = ms.get("release_candidate_id")
    if rc_id:
        readiness = data.readiness(rc_id)
        if readiness is None:
            explanation.append(f"Release candidate {rc_id} no longer exists; release readiness is unknown.")
        else:
            explanation.append(
                f"Release readiness is the QA release candidate's latest status: {readiness['status']}"
                + ("" if readiness.get("assessed_at") else " (never assessed)")
                + "."
            )
    else:
        explanation.append("No QA release candidate is linked, so release readiness is not available.")

    criteria = plain(ms.get("completion_criteria") or [])
    if criteria:
        met = sum(1 for cr in criteria if cr.get("met"))
        explanation.append(f"{met} of {len(criteria)} completion criteria are marked met by a user.")
    return {
        "counts": counts,
        "development_percent": development,
        "verification_percent": verification,
        "outstanding_defects": outstanding,
        "qa_progress": qa_progress,
        "pull_requests": pr_counts,
        "readiness": readiness,
        "explanation": explanation,
    }


# ---------------------------------------------------------------- shapes


def public_milestone(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "milestone_id": item["milestone_id"],
        "project_id": item.get("project_id"),
        "number": int(item.get("number", 0)),
        "key": item.get("key"),
        "name": item.get("name"),
        "description": item.get("description"),
        "target_date": item.get("target_date"),
        "status": item.get("status", "planned"),
        "requirement_ids": list(item.get("requirement_ids") or []),
        "test_plan_ids": list(item.get("test_plan_ids") or []),
        "depends_on": list(item.get("depends_on") or []),
        "completion_criteria": plain(item.get("completion_criteria") or []),
        "release_candidate_id": item.get("release_candidate_id"),
        "version": int(item.get("version", 1)),
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
        "updated_at": item.get("updated_at"),
        "updated_by": item.get("updated_by"),
    }


def milestone_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "milestone_id": item["milestone_id"],
        "key": item.get("key"),
        "name": item.get("name"),
        "status": item.get("status", "planned"),
        "target_date": item.get("target_date"),
    }


def _detail(account_id: str, project_id: str, item: dict[str, Any], data: MilestoneData | None = None) -> dict:
    data = data or MilestoneData(account_id, project_id)
    out = public_milestone(item)
    out["progress"] = milestone_progress(item, data)
    out["tasks"] = [
        task_summary(t)
        for t in data.tasks
        if t.get("milestone_id") == item["milestone_id"] and t.get("status") != "archived"
    ]
    reqs = {r["requirement_id"]: r for r in data.requirements}
    out["requirements"] = [requirement_summary(reqs[r]) for r in out["requirement_ids"] if r in reqs]
    by_id = {m["milestone_id"]: m for m in data.milestones}
    out["dependencies"] = [milestone_summary(by_id[m]) for m in out["depends_on"] if m in by_id]
    return out


# ---------------------------------------------------------------- validation


def _criteria(value: Any, issues: c.Issues) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or len(value) > MAX_CRITERIA:
        issues.add("completion_criteria", f"must be a list of at most {MAX_CRITERIA} criteria")
        return None
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, entry in enumerate(value):
        if isinstance(entry, str):
            entry = {"text": entry}
        if not isinstance(entry, dict) or set(entry) - {"id", "text", "met"}:
            issues.add(f"completion_criteria[{idx}]", "must be an object with text, optional id and met")
            return None
        text = c.text(entry, "text", 1000, issues, required=True, multiline=True)
        if text is None:
            return None
        met = entry.get("met", False)
        if not isinstance(met, bool):
            issues.add(f"completion_criteria[{idx}].met", "must be a boolean")
            return None
        cid = entry.get("id")
        if cid is not None and (not isinstance(cid, str) or not CRITERION_ID_RE.match(cid) or cid in seen):
            issues.add(f"completion_criteria[{idx}].id", "must be a unique id of 1-32 letters, digits, _ or -")
            return None
        if cid:
            seen.add(cid)
        out.append({"id": cid or "", "text": text, "met": met})
    counter = 1
    for entry in out:
        if not entry["id"]:
            while f"cc{counter}" in seen:
                counter += 1
            entry["id"] = f"cc{counter}"
            seen.add(entry["id"])
    return out


def _ids(payload: dict, name: str, kind: str, issues: c.Issues, *, qa: bool, maximum: int = MAX_LINKS) -> list[str]:
    value = c.string_list(payload, name, issues, max_items=maximum, max_length=40) or []
    checker = qa_common.is_id if qa else c.is_id
    for idx, entry in enumerate(value):
        if not checker(kind, entry):
            issues.add(f"{name}[{idx}]", f"must be a {kind} id")
            return []
    return value


def _validate(payload: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    issues = c.Issues()
    for key in payload:
        if key not in INPUT_FIELDS:
            issues.add(key, "unknown field")
    out: dict[str, Any] = {}
    if creating or "name" in payload:
        out["name"] = c.text(payload, "name", 200, issues, required=True)
    if "description" in payload:
        out["description"] = c.text(payload, "description", 5000, issues, multiline=True)
    if "target_date" in payload:
        raw = payload.get("target_date")
        if raw in (None, ""):
            out["target_date"] = None
        elif not isinstance(raw, str) or not DATE_RE.match(raw):
            issues.add("target_date", "must be a date (YYYY-MM-DD)")
        else:
            try:
                date.fromisoformat(raw)
                out["target_date"] = raw
            except ValueError:
                issues.add("target_date", "must be a valid calendar date")
    if creating or "status" in payload:
        if not creating and payload.get("status") in (None, ""):
            issues.add("status", "cannot be cleared")
        else:
            out["status"] = c.choice(payload, "status", c.MILESTONE_STATUSES, issues, default="planned")
    if "requirement_ids" in payload:
        out["requirement_ids"] = _ids(payload, "requirement_ids", "requirement", issues, qa=False)
    if "test_plan_ids" in payload:
        out["test_plan_ids"] = _ids(payload, "test_plan_ids", "plan", issues, qa=True)
    if "depends_on" in payload:
        out["depends_on"] = _ids(payload, "depends_on", "milestone", issues, qa=False, maximum=MAX_DEPENDS)
    if "completion_criteria" in payload:
        out["completion_criteria"] = _criteria(payload["completion_criteria"] or [], issues) or []
    if "release_candidate_id" in payload:
        rc = payload.get("release_candidate_id")
        if rc in (None, ""):
            out["release_candidate_id"] = None
        elif not qa_common.is_id("release", rc):
            issues.add("release_candidate_id", "must be a release candidate id")
        else:
            out["release_candidate_id"] = rc
    c.expected_version(payload, issues)
    issues.raise_if_any()
    return out


def _check_links(account_id: str, project_id: str, pk: str, fields: dict[str, Any]) -> None:
    check_qa_links(account_id, project_id, {"test_plan_ids": fields.get("test_plan_ids") or []})
    issues = c.Issues()
    ids = fields.get("requirement_ids") or []
    if ids:
        found = batch_get(pk, [f"{REQ}{r}" for r in ids])
        for idx, rid in enumerate(ids):
            if f"{REQ}{rid}" not in found:
                issues.add(f"requirement_ids[{idx}]", "requirement not found in this project")
                break
    rc = fields.get("release_candidate_id")
    if rc:
        from qa.keys import qa_partition

        item = c.get_item(qa_partition(account_id, project_id), f"{RC}{rc}")
        if not item or item.get("account_id", account_id) != account_id:
            issues.add("release_candidate_id", "release candidate not found in this project")
    issues.raise_if_any()


def _check_dependencies(data: MilestoneData, milestone_id: str, depends_on: list[str]) -> None:
    """Every dependency must be another milestone of the project; reject cycles (bounded DFS)."""
    by_id = {m["milestone_id"]: m for m in data.milestones}
    issues = c.Issues()
    for idx, dep in enumerate(depends_on):
        if dep == milestone_id:
            issues.add(f"depends_on[{idx}]", "a milestone cannot depend on itself")
        elif dep not in by_id:
            issues.add(f"depends_on[{idx}]", "milestone not found in this project")
    issues.raise_if_any()
    graph = {mid: list(m.get("depends_on") or []) for mid, m in by_id.items()}
    graph[milestone_id] = list(depends_on)
    # A cycle through the changed milestone exists iff it is reachable from one of its new dependencies.
    stack: list[tuple[str, list[str]]] = [(dep, [milestone_id, dep]) for dep in depends_on]
    seen: set[str] = set()
    steps = 0
    while stack:
        node, path = stack.pop()
        steps += 1
        if steps > 10 * MAX_MILESTONES:
            break
        if node == milestone_id:
            keys = {mid: (by_id.get(mid) or {}).get("key", mid) for mid in path}
            raise conflict(
                "Milestone dependencies would form a cycle: " + " -> ".join(keys[p] for p in path) + ".",
                "dependency_cycle",
            )
        if node in seen:
            continue
        seen.add(node)
        for nxt in graph.get(node, []):
            stack.append((nxt, [*path, nxt]))


# ---------------------------------------------------------------- writes


def _get(pk: str, milestone_id: str, *, consistent: bool = False) -> dict[str, Any]:
    c.check_id("milestone", milestone_id, "Milestone")
    return c.must_get(pk, f"{MS}{milestone_id}", "Milestone", consistent=consistent)


def create_milestone(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    fields = _validate(payload, creating=True)
    _check_links(account_id, project_id, pk, fields)
    milestone_id = c.new_id("milestone")
    data = MilestoneData(account_id, project_id)
    if len(data.milestones) >= MAX_MILESTONES:
        raise conflict(f"A project can have at most {MAX_MILESTONES} milestones.", "limit_reached")
    if fields.get("depends_on"):
        _check_dependencies(data, milestone_id, fields["depends_on"])
    number = next_number(pk, MS_SEQ_SK)
    ts = now_iso()
    item: dict[str, Any] = {
        **{k: v for k, v in fields.items() if v is not None},
        "pk": pk,
        "sk": f"{MS}{milestone_id}",
        "account_id": account_id,
        "project_id": project_id,
        "milestone_id": milestone_id,
        "number": number,
        "key": f"MS-{number}",
        "version": 1,
        "created_at": ts,
        "created_by": actor[:200],
        "updated_at": ts,
        "updated_by": actor[:200],
    }
    for name in ("requirement_ids", "test_plan_ids", "depends_on", "completion_criteria"):
        item.setdefault(name, [])
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    record_activity(
        account_id,
        type="work.milestone_created",
        title=f"Milestone {item['key']} created: {item['name']}",
        project_ids=[project_id],
        actor=actor,
        details={"milestone_id": milestone_id, "key": item["key"]},
    )
    return public_milestone(item)


def update_milestone(account_id: str, project_id: str, milestone_id: str, payload: Any, actor: str) -> dict:
    pk = c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    item = _get(pk, milestone_id, consistent=True)
    fields = _validate(payload, creating=False)
    version = c.check_expected(item, payload.get("expected_version"), "milestone")
    _check_links(account_id, project_id, pk, fields)
    data = MilestoneData(account_id, project_id)
    if "depends_on" in fields:
        _check_dependencies(data, milestone_id, fields["depends_on"])
    sets: dict[str, Any] = {}
    removes: list[str] = []
    for key, value in fields.items():
        before = plain(item.get(key))
        if value is None:
            if before is not None:
                removes.append(key)
        elif value != before:
            sets[key] = value
    if not sets and not removes:
        return _detail(account_id, project_id, item, data)
    changed = sorted([*sets, *removes])
    sets.update({"updated_at": now_iso(), "updated_by": actor[:200]})
    c.versioned_update(pk, item["sk"], current_version=version, sets=sets, removes=removes or None, label="milestone")
    record_activity(
        account_id,
        type="work.milestone_updated",
        title=f"Milestone {item.get('key')} updated"
        + (f": {item.get('status')} -> {sets['status']}" if "status" in sets else ""),
        project_ids=[project_id],
        actor=actor,
        details={"milestone_id": milestone_id, "fields": changed},
    )
    data._milestones = None
    return _detail(account_id, project_id, _get(pk, milestone_id, consistent=True), data)


def list_milestones(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    c.work_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=25, maximum=100)
    data = MilestoneData(account_id, project_id)
    items = list(data.milestones)
    statuses = [s for s in (params.get("status") or "").split(",") if s]
    if any(s not in c.MILESTONE_STATUSES for s in statuses):
        raise bad_request("Unknown status filter.", "invalid_filter")
    if statuses:
        items = [m for m in items if m.get("status") in statuses]
    if params.get("q"):
        q = params["q"].strip().lower()[:200]
        items = [m for m in items if q in str(m.get("name") or "").lower() or q == str(m.get("key") or "").lower()]
    # Target date first (undated last), then number.
    items.sort(key=lambda m: (m.get("target_date") is None, m.get("target_date") or "", int(m.get("number", 0))))
    offset = decode_offset_cursor(params.get("cursor"), c.MAX_ITEMS_LOADED)
    page = items[offset : offset + limit]
    nxt = offset + limit
    return [{**public_milestone(m), "progress": milestone_progress(m, data)} for m in page], {
        "limit": limit,
        "next_cursor": encode_cursor("off", nxt) if nxt < len(items) else None,
    }


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_milestones(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_route(ctx):
    ctx.require_active()
    return ok(create_milestone(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor), status=201)


def get_route(ctx):
    pk = c.work_pk(ctx.account_id, ctx.path("projectId"))
    return ok(_detail(ctx.account_id, ctx.path("projectId"), _get(pk, ctx.path("milestoneId"))))


def patch_route(ctx):
    ctx.require_active()
    return ok(
        update_milestone(ctx.account_id, ctx.path("projectId"), ctx.path("milestoneId"), ctx.json_body(), ctx.actor)
    )


_P = "/v1/projects/{projectId}"
ROUTES = {
    f"GET {_P}/milestones": list_route,
    f"POST {_P}/milestones": create_route,
    f"GET {_P}/milestones/{{milestoneId}}": get_route,
    f"PATCH {_P}/milestones/{{milestoneId}}": patch_route,
}

__all__ = ["ROUTES", "MilestoneData", "milestone_progress", "milestone_summary", "public_milestone"]
