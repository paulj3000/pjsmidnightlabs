"""QA Manager: account-wide overview, project summary and agent summary (read-only, bounded).

Definitions used by ``GET /v1/qa/overview``:

* Scope: the account's projects (``projects.service.load_projects``), the 50
  most recently updated ones (``partial = true`` when there are more), or the
  single ``project_id`` given. Per project at most: every case/plan/defect
  (bounded by ``common.MAX_ITEMS_LOADED``), the 50 newest runs, 50 newest
  automated reports, 10 newest regression recommendations, 10 newest release
  candidates. ``partial`` is also set when one of these caps was reached.
* Window: ``from``/``to`` (ISO dates or timestamps, default the last 30 days)
  applies to runs, executions and automated reports.
* Filters: ``repository`` (runs/reports/defects/plans by repository, cases by
  ``repositories``), ``subsystem`` (plans by subsystem; their runs, executions
  and member cases), ``environment`` (runs, reports, defects, release
  candidates, latest case results by ``latest_environment``), ``release`` (plan
  ``target_release`` / release candidate name), ``test_type`` (cases and
  executions by the executed case snapshot), ``severity`` (defects).
* ``latest_results``: one entry per active case: its ``latest_result`` (the
  most recent finalized execution, maintained by the runs module), or
  ``not_run``. ``historical_results``: every finalized execution of the runs in
  the window. Percentages are ``null`` when nothing was executed.
* ``awaiting_execution``: active cases that belong to at least one plan that
  is not archived or completed and whose latest result is missing or ``not_run``.
* Defects: ``open`` uses ``DEFECT_OPEN_STATUSES``; ``awaiting_retest`` counts
  ``ready_for_retest`` and ``retesting``; ``by_severity`` counts open defects.
* Trends: per UTC day for the 14 days ending at ``to``: manual trend from
  finalized executions (by ``finalized_at``), automated trend from reports
  (by ``received_at``).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from boto3.dynamodb.conditions import Key

from projects.service import load_projects
from shared import db
from shared.errors import bad_request, not_found
from shared.ids import AGENT_ID_RE
from shared.responses import ok
from shared.timeutil import iso, now, parse_iso

from . import common as c
from .defects import SEVERITY_RANK, plain, public_defect
from .keys import AREPORT, CASE, DEFECT, EXEC, PLAN, PLANCASE, RC, RREC, RUN, qa_agent_gsi, qa_partition

MAX_PROJECTS = 50
RUNS_PER_PROJECT = 50
REPORTS_PER_PROJECT = 50
RECS_PER_PROJECT = 10
RCS_PER_PROJECT = 10
TREND_DAYS = 14
DEFAULT_WINDOW_DAYS = 30
AGENT_ITEMS = 200


def _counts(results: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {"total": len(results), **{r: 0 for r in c.RESULTS}}
    for result in results:
        out[result if result in c.RESULTS else "not_run"] += 1
    out["pass_rate"] = c.percentage(out["passed"], out["total"] - out["not_run"] - out["not_applicable"])
    return out


def _public_plan(item: dict[str, Any]) -> dict[str, Any]:
    try:
        from .plans import public_plan

        return public_plan(item)
    except ImportError:  # pragma: no cover - plans module always present in production
        return plain(c.clean(item))


def _public_report(item: dict[str, Any]) -> dict[str, Any]:
    try:
        from .automated import public_report

        return public_report(item)
    except ImportError:  # pragma: no cover
        return plain(c.clean(item))


def _public_run(item: dict[str, Any]) -> dict[str, Any]:
    try:
        from . import runs

        fn = getattr(runs, "public_run", None)
        if fn:
            return fn(item)
    except ImportError:  # pragma: no cover
        pass
    out = plain(c.clean(item))
    for key in ("case_results",):
        out.pop(key, None)
    counts = dict(out.get("counts") or {})
    if counts:
        base = {k: int(counts.get(k, 0)) for k in ("total", *c.RESULTS)}
        base["pass_rate"] = c.percentage(base["passed"], base["total"] - base["not_run"] - base["not_applicable"])
        out["counts"] = base
    return out


def _public_rec(item: dict[str, Any]) -> dict[str, Any]:
    out = plain(c.clean(item))
    out.setdefault("changed_files", [])
    out.setdefault("cases", [])
    return out


def _time(value: Any) -> datetime | None:
    try:
        return parse_iso(value) if value else None
    except ValueError:
        return None


def _window(params: dict[str, str]) -> tuple[datetime, datetime]:
    def parse(name: str) -> datetime | None:
        raw = params.get(name)
        if not raw:
            return None
        try:
            return parse_iso(raw if "T" in raw else raw + "T00:00:00Z")
        except ValueError as exc:
            raise bad_request(f"{name} must be an ISO-8601 date or timestamp.", "invalid_date") from exc

    end = parse("to") or now()
    if params.get("to") and "T" not in params["to"]:
        end = end + timedelta(days=1) - timedelta(milliseconds=1)
    start = parse("from") or end - timedelta(days=DEFAULT_WINDOW_DAYS)
    if start > end:
        raise bad_request("from must be before to.", "invalid_date")
    if end - start > timedelta(days=366):
        raise bad_request("The date window is limited to 366 days.", "invalid_date")
    return start, end


def _eq(a: Any, b: str) -> bool:
    return isinstance(a, str) and a.lower() == b.lower()


def _validate_filters(params: dict[str, str]) -> dict[str, str]:
    out = {
        k: params[k].strip()[:200]
        for k in ("project_id", "repository", "subsystem", "environment", "release", "test_type", "severity")
        if params.get(k)
    }
    if "environment" in out and out["environment"] not in c.ENVIRONMENTS:
        raise bad_request("Unknown environment filter.", "invalid_filter")
    if "test_type" in out and out["test_type"] not in c.TEST_TYPES:
        raise bad_request("Unknown test_type filter.", "invalid_filter")
    if "severity" in out and out["severity"] not in c.DEFECT_SEVERITIES:
        raise bad_request("Unknown severity filter.", "invalid_filter")
    return out


class ProjectData:
    """Bounded loads of one project's QA data, with the overview filters applied."""

    def __init__(self, account_id: str, project_id: str, f: dict[str, str], start: datetime, end: datetime) -> None:
        pk = qa_partition(account_id, project_id)
        self.partial = False
        self.project_id = project_id

        def load(prefix: str, maximum: int, forward: bool = True) -> list[dict[str, Any]]:
            items = [
                i for i in c.load_all(pk, prefix, maximum=maximum, forward=forward) if i.get("account_id") == account_id
            ]
            if len(items) >= maximum:
                self.partial = True
            return items

        plans = load(PLAN, c.MAX_ITEMS_LOADED)
        if f.get("repository"):
            plans = [p for p in plans if _eq(p.get("repository"), f["repository"])]
        if f.get("subsystem"):
            plans = [p for p in plans if _eq(p.get("subsystem"), f["subsystem"])]
        if f.get("release"):
            plans = [p for p in plans if _eq(p.get("target_release"), f["release"])]
        plan_filter = any(f.get(k) for k in ("subsystem", "release"))
        self.plans = plans
        plan_ids = {p["plan_id"] for p in plans}
        members = [m for m in load(PLANCASE, c.MAX_ITEMS_LOADED) if m.get("plan_id") in plan_ids]
        live_plans = {p["plan_id"] for p in plans if p.get("status") not in ("archived", "completed")}
        self.planned_cases = {m.get("case_id") for m in members if m.get("plan_id") in live_plans}
        member_cases = {m.get("case_id") for m in members}

        cases = [x for x in load(CASE, c.MAX_ITEMS_LOADED) if x.get("status", "active") == "active"]
        if f.get("test_type"):
            cases = [x for x in cases if x.get("test_type") == f["test_type"]]
        if f.get("repository"):
            cases = [x for x in cases if any(_eq(r, f["repository"]) for r in x.get("repositories") or [])]
        if plan_filter:
            cases = [x for x in cases if x.get("case_id") in member_cases]
        self.cases = cases

        runs = load(RUN, RUNS_PER_PROJECT, forward=False)
        if f.get("repository"):
            runs = [r for r in runs if _eq(r.get("repository"), f["repository"])]
        if f.get("environment"):
            runs = [r for r in runs if r.get("environment") == f["environment"]]
        if plan_filter:
            runs = [r for r in runs if r.get("plan_id") in plan_ids]
        self.all_runs = runs

        def in_window(run: dict[str, Any]) -> bool:
            at = _time(run.get("completed_at")) or _time(run.get("started_at"))
            return at is not None and start <= at <= end

        self.window_runs = [r for r in runs if in_window(r) or r.get("status") == "in_progress"]
        executions: list[dict[str, Any]] = []
        for run in self.window_runs:
            for ex in c.load_all(pk, f"{EXEC}{run['run_id']}#", maximum=1000):
                if not ex.get("finalized"):
                    continue
                if f.get("test_type") and (ex.get("case_snapshot") or {}).get("test_type") != f["test_type"]:
                    continue
                at = _time(ex.get("finalized_at")) or _time(ex.get("updated_at"))
                if at is None or not start <= at <= end:
                    continue
                executions.append({**ex, "_at": at})
        self.executions = executions

        defects = load(DEFECT, c.MAX_ITEMS_LOADED)
        for key in ("repository",):
            if f.get(key):
                defects = [d for d in defects if _eq(d.get(key), f[key])]
        if f.get("environment"):
            defects = [d for d in defects if d.get("environment") == f["environment"]]
        if f.get("severity"):
            defects = [d for d in defects if d.get("severity") == f["severity"]]
        self.defects = defects

        reports = load(AREPORT, REPORTS_PER_PROJECT, forward=False)
        if f.get("repository"):
            reports = [r for r in reports if _eq(r.get("repository"), f["repository"])]
        if f.get("environment"):
            reports = [r for r in reports if r.get("environment") == f["environment"]]
        self.reports = [r for r in reports if (at := _time(r.get("received_at"))) and start <= at <= end]

        recs = load(RREC, RECS_PER_PROJECT, forward=False)
        if f.get("repository"):
            recs = [r for r in recs if _eq(r.get("repository"), f["repository"])]
        self.recs = recs

        rcs = load(RC, RCS_PER_PROJECT, forward=False)
        if f.get("environment"):
            rcs = [r for r in rcs if r.get("environment") == f["environment"]]
        if f.get("release"):
            rcs = [r for r in rcs if _eq(r.get("name"), f["release"]) or _eq(r.get("version_label"), f["release"])]
        self.rcs = rcs


def overview(account_id: str, params: dict[str, str]) -> dict[str, Any]:
    f = _validate_filters(params)
    start, end = _window(params)
    partial = False
    if f.get("project_id"):
        c.require_project(account_id, f["project_id"])
        project_ids = [f["project_id"]]
    else:
        projects = sorted(load_projects(account_id), key=lambda p: p.get("updated_at") or "", reverse=True)
        partial = len(projects) > MAX_PROJECTS
        project_ids = [p["project_id"] for p in projects[:MAX_PROJECTS]]
    data = [ProjectData(account_id, pid, f, start, end) for pid in project_ids]
    partial = partial or any(d.partial for d in data)

    plans = [p for d in data for p in d.plans]
    by_status: dict[str, int] = {}
    for plan in plans:
        by_status[plan.get("status", "draft")] = by_status.get(plan.get("status", "draft"), 0) + 1
    cases = [x for d in data for x in d.cases]
    by_type: dict[str, int] = {}
    for case in cases:
        by_type[case.get("test_type", "manual")] = by_type.get(case.get("test_type", "manual"), 0) + 1

    def latest(case: dict[str, Any]) -> str:
        if f.get("environment") and case.get("latest_environment") != f["environment"]:
            return "not_run"
        return case.get("latest_result") or "not_run"

    awaiting = sum(1 for d in data for x in d.cases if x.get("case_id") in d.planned_cases and latest(x) == "not_run")
    executions = [e for d in data for e in d.executions]

    defects = [x for d in data for x in d.defects]
    open_defects = [x for x in defects if x.get("status") in c.DEFECT_OPEN_STATUSES]
    by_severity: dict[str, int] = {}
    for defect in open_defects:
        by_severity[defect.get("severity", "medium")] = by_severity.get(defect.get("severity", "medium"), 0) + 1

    days = [(end - timedelta(days=i)).date().isoformat() for i in range(TREND_DAYS - 1, -1, -1)]
    manual = {day: {"date": day, "passed": 0, "failed": 0, "blocked": 0, "executions": 0} for day in days}
    for ex in executions:
        bucket = manual.get(ex["_at"].date().isoformat())
        if bucket:
            bucket["executions"] += 1
            if ex.get("result") in ("passed", "failed", "blocked"):
                bucket[ex["result"]] += 1
    reports = [(d.project_id, r) for d in data for r in d.reports]
    auto = {day: {"date": day, "passed": 0, "failed": 0, "reports": 0} for day in days}
    latest_reports: dict[tuple, tuple[str, dict]] = {}
    for pid, report in reports:
        at = _time(report.get("received_at"))
        bucket = auto.get(at.date().isoformat()) if at else None
        if bucket:
            bucket["reports"] += 1
            if report.get("outcome") in ("passed", "failed"):
                bucket[report["outcome"]] += 1
        key = (pid, report.get("suite"), report.get("branch"))
        if key not in latest_reports or (report.get("received_at") or "") > (
            latest_reports[key][1].get("received_at") or ""
        ):
            latest_reports[key] = (pid, report)
    latest_outcomes = []
    for pid, report in sorted(latest_reports.values(), key=lambda pr: pr[1].get("received_at") or "", reverse=True)[
        :50
    ]:
        entry = {
            "project_id": pid,
            "suite": report.get("suite"),
            "branch": report.get("branch"),
            "outcome": report.get("outcome"),
            "pass_rate": plain(report.get("pass_rate")),
            "received_at": report.get("received_at"),
            "report_id": report.get("report_id"),
        }
        latest_outcomes.append({k: v for k, v in entry.items() if v is not None or k == "pass_rate"})
    recs = sorted((r for d in data for r in d.recs), key=lambda r: r.get("created_at") or "", reverse=True)
    rcs = sorted((r for d in data for r in d.rcs), key=lambda r: r.get("updated_at") or "", reverse=True)
    return {
        "project_id": f.get("project_id"),
        "generated_at": iso(now()),
        "plans": {"total": len(plans), "by_status": by_status},
        "cases": {"total": len(cases), "by_type": by_type},
        "runs": {
            "active": sum(1 for d in data for r in d.all_runs if r.get("status") == "in_progress"),
            "completed_recent": sum(1 for d in data for r in d.window_runs if r.get("status") == "completed"),
        },
        "latest_results": _counts([latest(x) for x in cases]),
        "historical_results": _counts([e.get("result") or "not_run" for e in executions]),
        "awaiting_execution": awaiting,
        "defects": {
            "open": len(open_defects),
            "critical_open": by_severity.get("critical", 0),
            "high_open": by_severity.get("high", 0),
            "awaiting_retest": sum(1 for x in defects if x.get("status") in ("ready_for_retest", "retesting")),
            "by_severity": by_severity,
        },
        "automated": {
            "reports_recent": len(reports),
            "latest_outcomes": latest_outcomes,
            "trend": [auto[d] for d in days],
        },
        "manual_trend": [manual[d] for d in days],
        "regression": {
            "proposed": sum(1 for r in recs if r.get("status") == "proposed"),
            "recent": [_public_rec(r) for r in recs[:5]],
        },
        "readiness": [
            {
                "project_id": r.get("project_id"),
                "rc_id": r.get("rc_id"),
                "name": r.get("name"),
                "status": r.get("status", "not_assessed"),
                "updated_at": r.get("updated_at"),
            }
            for r in rcs[:20]
        ],
        "projects_included": len(data),
        "partial": partial,
    }


# ---------------------------------------------------------------- project summary


def project_summary(account_id: str, project_id: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)

    def load(prefix: str, maximum: int = c.MAX_ITEMS_LOADED, forward: bool = True) -> list[dict[str, Any]]:
        return [
            i for i in c.load_all(pk, prefix, maximum=maximum, forward=forward) if i.get("account_id") == account_id
        ]

    plans = sorted(load(PLAN), key=lambda p: p.get("updated_at") or "", reverse=True)
    live_plans = {p["plan_id"] for p in plans if p.get("status") != "archived"}
    in_plans = {m.get("case_id") for m in load(PLANCASE) if m.get("plan_id") in live_plans}
    cases = [x for x in load(CASE) if x.get("status", "active") == "active"]
    by_type: dict[str, int] = {}
    for case in cases:
        by_type[case.get("test_type", "manual")] = by_type.get(case.get("test_type", "manual"), 0) + 1
    open_defects = [d for d in load(DEFECT) if d.get("status") in c.DEFECT_OPEN_STATUSES]
    open_defects.sort(key=lambda d: d.get("updated_at") or "", reverse=True)
    open_defects.sort(key=lambda d: SEVERITY_RANK.get(d.get("severity"), 9))
    plan_out = []
    try:
        from .plans import compute_progress, load_runs_by_plan, plan_case_items

        runs_by_plan = load_runs_by_plan(account_id, pk)
        for plan in plans[:10]:
            case_ids = [m["case_id"] for m in plan_case_items(account_id, pk, plan["plan_id"])]
            progress, _ = compute_progress(runs_by_plan.get(plan["plan_id"], []), case_ids)
            from .plans import public_plan

            plan_out.append(public_plan(plan, progress))
    except ImportError:  # pragma: no cover
        plan_out = [_public_plan(p) for p in plans[:10]]
    return {
        "project_id": project_id,
        "plans": plan_out,
        "coverage": {
            "cases": len(cases),
            "cases_in_plans": sum(1 for x in cases if x.get("case_id") in in_plans),
            "automated_linked": sum(1 for x in cases if x.get("automated_test_id")),
            "by_type": by_type,
        },
        "recent_runs": [_public_run(r) for r in load(RUN, 10, forward=False)],
        "open_defects": [public_defect(d) for d in open_defects[:20]],
        "latest_automated": [_public_report(r) for r in load(AREPORT, 10, forward=False)],
        "readiness": [plain(c.clean(r)) for r in load(RC, 5, forward=False)],
    }


# ---------------------------------------------------------------- agent summary


def agent_summary(account_id: str, agent_id: str) -> dict[str, Any]:
    if not isinstance(agent_id, str) or not AGENT_ID_RE.match(agent_id):
        raise not_found("Agent not found.")
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "IndexName": "gsi1",
        "KeyConditionExpression": Key("gsi1pk").eq(qa_agent_gsi(account_id, agent_id)),
    }
    items: list[dict[str, Any]] = []
    while len(items) < AGENT_ITEMS:
        resp = table.query(**kwargs)
        items.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    items = items[:AGENT_ITEMS]
    defects = [public_defect(i) for i in items if str(i.get("gsi1sk", "")).startswith(DEFECT)]
    plans = [_public_plan(i) for i in items if str(i.get("gsi1sk", "")).startswith(PLAN)]
    return {"agent_id": agent_id, "defects": defects, "plans": plans}


# ---------------------------------------------------------------- routes


def overview_route(ctx):
    return ok(overview(ctx.account_id, ctx.params))


def project_summary_route(ctx):
    return ok(project_summary(ctx.account_id, ctx.path("projectId")))


def agent_route(ctx):
    return ok(agent_summary(ctx.account_id, ctx.path("agentId")))


ROUTES = {
    "GET /v1/qa/overview": overview_route,
    "GET /v1/qa/projects/{projectId}/summary": project_summary_route,
    "GET /v1/qa/agents/{agentId}": agent_route,
}
