"""QA Manager: test plans and their ordered case membership.

Storage: ``PLAN#<plan_id>`` (versioned) and ``PLANCASE#<plan_id>#<case_id>``
(``position``, optional ``pinned_version``). A plan whose testers include an
agent id (``agt_…``) carries ``gsi1pk = ACCT#<a>#QAAGENT#<agent>`` /
``gsi1sk = PLAN#<plan_id>`` for the first such agent.

Progress (``PlanProgress``) is the latest *finalized* result of each case that
is currently in the plan, taken from the plan's runs. Runs keep a compact
``case_results`` map (maintained by the runs module) so progress needs no
per-execution reads. Bound: at most ``PROGRESS_RUNS`` most recent non-aborted
runs of a plan are considered, out of at most ``MAX_ITEMS_LOADED`` runs per
project. Cases without a finalized result count as ``not_run``.
"""

from __future__ import annotations

from typing import Any

from activity.service import record_activity, record_audit
from shared import db
from shared.errors import conflict, not_found
from shared.ids import AGENT_ID_RE
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso

from . import cases as case_mod
from . import common
from .common import Issues
from .keys import PLAN, PLANCASE, RUN, qa_agent_gsi
from .settings import plain

MAX_PLAN_CASES = 500
MAX_TESTERS = 50
PROGRESS_RUNS = 50
LIST_BODY_BYTES = 65536  # room for 500 case ids
INPUT_FIELDS = {
    "name",
    "description",
    "subsystem",
    "feature",
    "priority",
    "owner",
    "assigned_testers",
    "target_release",
    "repository",
    "target_branch",
    "environment",
    "prerequisites",
    "acceptance_criteria",
    "status",
    "metadata",
    "case_ids",
    "expected_version",
}
COPIED_FIELDS = (
    "description",
    "subsystem",
    "feature",
    "priority",
    "owner",
    "assigned_testers",
    "target_release",
    "repository",
    "target_branch",
    "environment",
    "prerequisites",
    "acceptance_criteria",
    "metadata",
)
PRIORITY_RANK = {p: i for i, p in enumerate(common.PRIORITIES)}


# ---------------------------------------------------------------- counts / progress


def result_counts(results: list[str]) -> dict[str, Any]:
    """ResultCounts for a list of results. Only ``passed`` ever counts as passing."""
    counts = {"total": len(results)}
    for name in common.RESULTS:
        counts[name] = 0
    for result in results:
        counts[result if result in common.RESULTS else "not_run"] += 1
    return with_pass_rate(counts)


def with_pass_rate(counts: dict[str, Any]) -> dict[str, Any]:
    out = {k: int(plain(counts.get(k, 0))) for k in ("total", *common.RESULTS)}
    out["pass_rate"] = common.percentage(out["passed"], out["total"] - out["not_run"] - out["not_applicable"])
    return out


def load_runs_by_plan(account_id: str, pk: str) -> dict[str, list[dict[str, Any]]]:
    """All runs of a project (bounded), grouped by plan, newest first."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for run in common.load_all(pk, RUN, forward=False):
        if run.get("account_id") != account_id:
            continue
        grouped.setdefault(run.get("plan_id", ""), []).append(run)
    return grouped


def latest_results(runs: list[dict[str, Any]], case_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Latest finalized result per case (by finalization time) over the plan's recent runs."""
    wanted = set(case_ids)
    latest: dict[str, dict[str, Any]] = {}
    considered = [r for r in runs if r.get("status") != "aborted"][:PROGRESS_RUNS]
    for run in considered:
        for case_id, entry in (run.get("case_results") or {}).items():
            if case_id not in wanted or not isinstance(entry, dict):
                continue
            at = entry.get("at") or ""
            if case_id not in latest or at > latest[case_id]["at"]:
                latest[case_id] = {"result": entry.get("result", "not_run"), "at": at, "run_id": run["run_id"]}
    return latest


def compute_progress(runs: list[dict[str, Any]], case_ids: list[str]) -> tuple[dict[str, Any], dict]:
    latest = latest_results(runs, case_ids)
    progress = result_counts([latest.get(c, {}).get("result", "not_run") for c in case_ids])
    progress["run_count"] = len(runs)
    if runs:
        progress["last_run_id"] = runs[0]["run_id"]
        progress["last_run_at"] = runs[0].get("started_at")
    return progress, latest


# ---------------------------------------------------------------- items


def plan_case_items(account_id: str, pk: str, plan_id: str) -> list[dict[str, Any]]:
    items = [i for i in common.load_all(pk, f"{PLANCASE}{plan_id}#") if i.get("account_id") == account_id]
    items.sort(key=lambda i: (int(i.get("position", 0)), i["case_id"]))
    return items


def get_plan_item(account_id: str, pk: str, plan_id: str, *, consistent: bool = False) -> dict[str, Any]:
    common.check_id("plan", plan_id, "Test plan")
    item = common.get_item(pk, f"{PLAN}{plan_id}", consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Test plan not found.")
    return item


def public_plan(item: dict[str, Any], progress: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {
        "plan_id": item["plan_id"],
        "project_id": item.get("project_id"),
        "name": item.get("name"),
        "description": item.get("description"),
        "subsystem": item.get("subsystem"),
        "feature": item.get("feature"),
        "priority": item.get("priority", "medium"),
        "owner": item.get("owner"),
        "assigned_testers": list(item.get("assigned_testers") or []),
        "target_release": item.get("target_release"),
        "repository": item.get("repository"),
        "target_branch": item.get("target_branch"),
        "environment": item.get("environment"),
        "prerequisites": item.get("prerequisites"),
        "acceptance_criteria": item.get("acceptance_criteria"),
        "status": item.get("status", "draft"),
        "case_count": int(item.get("case_count", 0)),
        "source_plan_id": item.get("source_plan_id"),
        "recommendation_id": item.get("recommendation_id"),
        "metadata": dict(item.get("metadata") or {}),
        "version": int(item.get("version", 1)),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
        "created_by": item.get("created_by"),
        "archived_at": item.get("archived_at"),
        "progress": progress
        if progress is not None
        else {**result_counts(["not_run"] * int(item.get("case_count", 0))), "run_count": 0},
    }
    return {k: v for k, v in out.items() if v is not None}


def _agent_gsi(account_id: str, plan_id: str, testers: list[str]) -> dict[str, str] | None:
    for tester in testers:
        if AGENT_ID_RE.match(tester):
            return {"gsi1pk": qa_agent_gsi(account_id, tester), "gsi1sk": f"{PLAN}{plan_id}"}
    return None


# ---------------------------------------------------------------- validation


def validate_plan(payload: Any, *, creating: bool) -> dict[str, Any]:
    payload = common.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in INPUT_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    out: dict[str, Any] = {}
    if creating or "name" in payload:
        out["name"] = common.text(payload, "name", 200, issues, required=True)
    for name, limit, multiline in (
        ("description", 5000, True),
        ("subsystem", 200, False),
        ("feature", 200, False),
        ("owner", 200, False),
        ("target_release", 100, False),
        ("prerequisites", 5000, True),
        ("acceptance_criteria", 5000, True),
    ):
        if name in payload:
            out[name] = common.text(payload, name, limit, issues, multiline=multiline)
    if creating or "priority" in payload:
        out["priority"] = common.choice(payload, "priority", common.PRIORITIES, issues, default="medium")
    if "repository" in payload:
        value = payload.get("repository")
        if value in (None, ""):
            out["repository"] = None
        elif not isinstance(value, str) or not common.REPO_FULL_NAME_RE.match(value.strip()):
            issues.add("repository", "must be a repository full name (owner/name)")
        else:
            out["repository"] = value.strip()
    if "target_branch" in payload:
        out["target_branch"] = common.branch(payload, "target_branch", issues)
    if "environment" in payload:
        out["environment"] = common.choice(payload, "environment", common.ENVIRONMENTS, issues)
    if creating or "assigned_testers" in payload:
        if payload.get("assigned_testers") is None:
            out["assigned_testers"] = []
        else:
            out["assigned_testers"] = (
                common.string_list(payload, "assigned_testers", issues, max_items=MAX_TESTERS, max_length=200) or []
            )
    if creating or "status" in payload:
        status = common.choice(payload, "status", common.PLAN_STATUSES, issues, default="draft")
        if creating and status == "archived":
            issues.add("status", "a new plan cannot be archived")
        out["status"] = status
    if "metadata" in payload:
        out["metadata"] = common.metadata(payload.get("metadata"), issues) or {}
    if "case_ids" in payload:
        if not creating:
            issues.add("case_ids", "use PUT /plans/{planId}/cases to change the plan's cases")
        else:
            out["case_ids"] = _case_ids(payload.get("case_ids"), issues)
    if "expected_version" in payload:
        out["expected_version"] = common.expected_version(payload, issues)
    issues.raise_if_any()
    return out


def _case_ids(value: Any, issues: Issues) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_PLAN_CASES:
        issues.add("case_ids", f"must be a list of at most {MAX_PLAN_CASES} case ids")
        return []
    out: list[str] = []
    for idx, case_id in enumerate(value):
        if not common.is_id("case", case_id):
            issues.add(f"case_ids[{idx}]", "must be a test case id")
            return []
        if case_id in out:
            issues.add(f"case_ids[{idx}]", "is duplicated")
            return []
        out.append(case_id)
    return out


def _resolve_cases(
    account_id: str, pk: str, case_ids: list[str], pinned: dict[str, int] | None = None
) -> list[dict[str, Any]]:
    """Check that every case exists in the project and is active; returns membership rows."""
    issues = Issues()
    heads: dict[str, dict[str, Any]] = {}
    if case_ids:
        heads = {c["case_id"]: c for c in case_mod.load_cases(account_id, pk)}
    rows: list[dict[str, Any]] = []
    for idx, case_id in enumerate(case_ids):
        head = heads.get(case_id)
        if head is None:
            issues.add(f"case_ids[{idx}]", "test case not found")
            continue
        if head.get("status") == "archived":
            issues.add(f"case_ids[{idx}]", "test case is archived")
            continue
        row: dict[str, Any] = {"case_id": case_id, "position": idx + 1}
        if pinned and case_id in pinned:
            if pinned[case_id] > int(head.get("current_version", 1)):
                issues.add(f"pinned_versions.{case_id}", "version does not exist")
                continue
            row["pinned_version"] = pinned[case_id]
        rows.append(row)
    issues.raise_if_any()
    return rows


def _write_membership(
    account_id: str, project_id: str, pk: str, plan_id: str, rows: list[dict], old: list[dict] | None = None
) -> None:
    keep = {r["case_id"] for r in rows}
    with db.platform_table().batch_writer(overwrite_by_pkeys=["pk", "sk"]) as batch:
        for item in old or []:
            if item["case_id"] not in keep:
                batch.delete_item(Key={"pk": pk, "sk": item["sk"]})
        for row in rows:
            batch.put_item(
                Item={
                    "pk": pk,
                    "sk": f"{PLANCASE}{plan_id}#{row['case_id']}",
                    "account_id": account_id,
                    "project_id": project_id,
                    "plan_id": plan_id,
                    **row,
                }
            )


# ---------------------------------------------------------------- operations


def plan_detail(account_id: str, pk: str, item: dict[str, Any]) -> dict[str, Any]:
    plan_id = item["plan_id"]
    members = plan_case_items(account_id, pk, plan_id)
    case_ids = [m["case_id"] for m in members]
    runs = load_runs_by_plan(account_id, pk).get(plan_id, [])
    progress, latest = compute_progress(runs, case_ids)
    heads = {c["case_id"]: c for c in case_mod.load_cases(account_id, pk)} if members else {}
    cases = []
    for member in members:
        head = heads.get(member["case_id"])
        if head is None:
            continue
        entry: dict[str, Any] = {
            "case_id": member["case_id"],
            "position": int(member.get("position", 0)),
            "case": case_mod.case_summary(head),
        }
        if member.get("pinned_version") is not None:
            entry["pinned_version"] = int(member["pinned_version"])
        if member["case_id"] in latest:
            entry["latest_result"] = latest[member["case_id"]]["result"]
            entry["latest_run_id"] = latest[member["case_id"]]["run_id"]
        cases.append(entry)
    return {**public_plan(item, progress), "cases": cases}


def create_plan(
    account_id: str,
    project_id: str,
    payload: Any,
    actor: str,
    *,
    recommendation_id: str | None = None,
    source_plan_id: str | None = None,
) -> dict[str, Any]:
    """Create a plan (also used by the regression module for approved recommendations)."""
    pk = common.project_pk(account_id, project_id)
    fields = validate_plan(payload, creating=True)
    fields.pop("expected_version", None)
    case_ids = fields.pop("case_ids", [])
    rows = _resolve_cases(account_id, pk, case_ids)
    plan_id = common.new_id("plan")
    at = now_iso()
    item: dict[str, Any] = {
        "pk": pk,
        "sk": f"{PLAN}{plan_id}",
        "account_id": account_id,
        "project_id": project_id,
        "plan_id": plan_id,
        "case_count": len(rows),
        "version": 1,
        "created_at": at,
        "updated_at": at,
        "created_by": actor[:200],
        "name_lc": fields["name"].lower(),
    }
    item.update({k: v for k, v in fields.items() if v is not None and v != ""})
    if recommendation_id:
        item["recommendation_id"] = recommendation_id
    if source_plan_id:
        item["source_plan_id"] = source_plan_id
    item.update(_agent_gsi(account_id, plan_id, fields.get("assigned_testers") or []) or {})
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    _write_membership(account_id, project_id, pk, plan_id, rows)
    record_audit(
        account_id,
        actor,
        "qa.plan_duplicated" if source_plan_id else "qa.plan_created",
        "qa_plan",
        plan_id,
        {"project_id": project_id, "source_plan_id": source_plan_id, "recommendation_id": recommendation_id},
    )
    record_activity(
        account_id,
        type="qa.plan_created",
        title=f"Test plan {item['name']} created",
        project_ids=[project_id],
        actor=actor,
        details={"plan_id": plan_id, "case_count": len(rows), "source_plan_id": source_plan_id},
    )
    return public_plan(item)


def create_plan_from_recommendation(
    account_id: str,
    project_id: str,
    *,
    name: str,
    case_ids: list[str],
    recommendation: dict[str, Any],
    actor: str,
) -> dict[str, Any]:
    """Plan for an approved regression recommendation (called by the regression module)."""
    payload: dict[str, Any] = {"name": name[:200], "case_ids": case_ids, "status": "ready"}
    for key in ("repository", "environment"):
        value = recommendation.get(key)
        if isinstance(value, str) and value:
            payload[key] = value
    try:
        validate_plan(dict(payload), creating=True)
    except Exception:
        payload = {"name": name[:200], "case_ids": case_ids, "status": "ready"}
    return create_plan(
        account_id, project_id, payload, actor, recommendation_id=recommendation.get("recommendation_id")
    )


def update_plan(account_id: str, project_id: str, plan_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    current = get_plan_item(account_id, pk, plan_id, consistent=True)
    fields = validate_plan(payload, creating=False)
    version = common.check_expected(current, fields.pop("expected_version", None), "test plan")
    changed = {k: v for k, v in fields.items() if case_mod._normalized(v) != case_mod._normalized(current.get(k))}
    if not changed:
        return public_plan(current)
    at = now_iso()
    sets: dict[str, Any] = {"updated_at": at, "updated_by": actor[:200]}
    removes: list[str] = []
    for key, value in changed.items():
        if value is None or value == "":
            removes.append(key)
        else:
            sets[key] = value
    if "name" in changed:
        sets["name_lc"] = changed["name"].lower()
    status = changed.get("status")
    if status == "archived":
        sets["archived_at"] = at
    elif status and current.get("archived_at"):
        removes.append("archived_at")
    if "assigned_testers" in changed:
        gsi = _agent_gsi(account_id, plan_id, changed["assigned_testers"] or [])
        if gsi:
            sets.update(gsi)
        elif current.get("gsi1pk"):
            removes.extend(["gsi1pk", "gsi1sk"])
    common.versioned_update(
        pk, f"{PLAN}{plan_id}", current_version=version, sets=sets, removes=removes, label="test plan"
    )
    record_audit(
        account_id,
        actor,
        "qa.plan_archived" if status == "archived" else "qa.plan_updated",
        "qa_plan",
        plan_id,
        {"project_id": project_id, "fields": sorted(changed)},
    )
    return public_plan(get_plan_item(account_id, pk, plan_id, consistent=True))


def archive_plan(account_id: str, project_id: str, plan_id: str, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    current = get_plan_item(account_id, pk, plan_id, consistent=True)
    if current.get("status") == "archived":
        return public_plan(current)
    return update_plan(account_id, project_id, plan_id, {"status": "archived"}, actor)


def duplicate_plan(account_id: str, project_id: str, plan_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    source = get_plan_item(account_id, pk, plan_id, consistent=True)
    payload = common.body_object(payload)
    issues = Issues()
    for key in payload:
        if key != "name":
            issues.add(str(key)[:64], "unknown field")
    name = common.text(payload, "name", 200, issues)
    issues.raise_if_any()
    name = name or f"Copy of {source.get('name', '')}"[:200]
    members = plan_case_items(account_id, pk, plan_id)
    heads = {c["case_id"]: c for c in case_mod.load_cases(account_id, pk)} if members else {}
    new_payload: dict[str, Any] = {"name": name, "status": "draft"}
    for key in COPIED_FIELDS:
        value = plain(source.get(key))
        if value not in (None, ""):
            new_payload[key] = value
    # Archived cases cannot join a plan; they are left out of the copy.
    active = [m for m in members if heads.get(m["case_id"], {}).get("status", "archived") != "archived"]
    new_payload["case_ids"] = [m["case_id"] for m in active]
    created = create_plan(account_id, project_id, new_payload, actor, source_plan_id=plan_id)
    pinned = {m["case_id"]: int(m["pinned_version"]) for m in active if m.get("pinned_version") is not None}
    if pinned:
        rows = _resolve_cases(account_id, pk, new_payload["case_ids"], pinned)
        _write_membership(account_id, project_id, pk, created["plan_id"], rows)
    return created


def set_plan_cases(account_id: str, project_id: str, plan_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    current = get_plan_item(account_id, pk, plan_id, consistent=True)
    payload = common.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("case_ids", "pinned_versions", "expected_version"):
            issues.add(str(key)[:64], "unknown field")
    if "case_ids" not in payload:
        issues.add("case_ids", "required")
    case_ids = _case_ids(payload.get("case_ids"), issues)
    expected = common.expected_version(payload, issues)
    pinned_raw = payload.get("pinned_versions")
    pinned: dict[str, int] = {}
    if pinned_raw is not None:
        if not isinstance(pinned_raw, dict) or len(pinned_raw) > MAX_PLAN_CASES:
            issues.add("pinned_versions", "must be an object of case id to version")
        else:
            for case_id, version in pinned_raw.items():
                if case_id not in case_ids:
                    issues.add(f"pinned_versions.{str(case_id)[:40]}", "case is not in case_ids")
                elif version is None:
                    continue
                elif isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 999999:
                    issues.add(f"pinned_versions.{case_id}", "must be a positive integer")
                else:
                    pinned[case_id] = version
    issues.raise_if_any()
    if current.get("status") == "archived":
        raise conflict("Archived plans cannot be changed.", "plan_archived")
    version = common.check_expected(current, expected, "test plan")
    rows = _resolve_cases(account_id, pk, case_ids, pinned)
    old = plan_case_items(account_id, pk, plan_id)
    common.versioned_update(
        pk,
        f"{PLAN}{plan_id}",
        current_version=version,
        sets={"case_count": len(rows), "updated_at": now_iso(), "updated_by": actor[:200]},
        label="test plan",
    )
    _write_membership(account_id, project_id, pk, plan_id, rows, old)
    record_audit(
        account_id,
        actor,
        "qa.plan_cases_updated",
        "qa_plan",
        plan_id,
        {"project_id": project_id, "case_count": len(rows), "pinned": len(pinned)},
    )
    return plan_detail(account_id, pk, get_plan_item(account_id, pk, plan_id, consistent=True))


SORTS = {
    "updated": (lambda p: (p.get("updated_at") or "", p["plan_id"]), True),
    "created": (lambda p: (p.get("created_at") or "", p["plan_id"]), True),
    "name": (lambda p: ((p.get("name") or "").lower(), p["plan_id"]), False),
    "priority": (lambda p: (PRIORITY_RANK.get(p.get("priority", "medium"), 9), (p.get("name") or "").lower()), False),
}


def list_plans(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    pk = common.project_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=50, maximum=100)
    issues = Issues()
    raw_status = params.get("status") or ""
    statuses = [s for s in raw_status.split(",") if s]
    for s in statuses:
        if s not in common.PLAN_STATUSES and s != "all":
            issues.add("status", "must be one of: " + ", ".join((*common.PLAN_STATUSES, "all")))
            break
    sort = params.get("sort") or "updated"
    if sort not in SORTS:
        issues.add("sort", "must be one of: " + ", ".join(SORTS))
    issues.raise_if_any()
    q = (params.get("q") or "").strip().lower()[:200]
    plans = [p for p in common.load_all(pk, PLAN) if p.get("account_id") == account_id]

    def match(p: dict[str, Any]) -> bool:
        status = p.get("status", "draft")
        if statuses and "all" not in statuses:
            if status not in statuses:
                return False
        elif not statuses and status == "archived":
            return False  # archived plans are hidden unless asked for
        if q:
            hay = " ".join(str(p.get(f) or "") for f in ("name", "description", "feature", "subsystem")).lower()
            if q not in hay:
                return False
        return True

    filtered = [p for p in plans if match(p)]
    key, reverse = SORTS[sort]
    filtered.sort(key=key, reverse=reverse)
    offset = decode_offset_cursor(params.get("cursor"), len(filtered))
    page = filtered[offset : offset + limit]
    next_cursor = encode_cursor("off", offset + limit) if offset + limit < len(filtered) else None
    runs_by_plan = load_runs_by_plan(account_id, pk) if page else {}
    out = []
    for plan in page:
        members = plan_case_items(account_id, pk, plan["plan_id"])
        progress, _ = compute_progress(runs_by_plan.get(plan["plan_id"], []), [m["case_id"] for m in members])
        out.append(public_plan(plan, progress))
    return out, {"limit": limit, "next_cursor": next_cursor}


# ---------------------------------------------------------------- routes


def list_plans_route(ctx):
    items, pagination = list_plans(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_plan_route(ctx):
    ctx.require_active()
    return ok(
        create_plan(ctx.account_id, ctx.path("projectId"), ctx.json_body(max_bytes=LIST_BODY_BYTES), ctx.actor),
        status=201,
    )


def get_plan_route(ctx):
    pk = common.project_pk(ctx.account_id, ctx.path("projectId"))
    return ok(plan_detail(ctx.account_id, pk, get_plan_item(ctx.account_id, pk, ctx.path("planId"))))


def update_plan_route(ctx):
    ctx.require_active()
    return ok(update_plan(ctx.account_id, ctx.path("projectId"), ctx.path("planId"), ctx.json_body(), ctx.actor))


def archive_plan_route(ctx):
    ctx.require_active()
    return ok(archive_plan(ctx.account_id, ctx.path("projectId"), ctx.path("planId"), ctx.actor))


def duplicate_plan_route(ctx):
    ctx.require_active()
    return ok(
        duplicate_plan(ctx.account_id, ctx.path("projectId"), ctx.path("planId"), ctx.json_body(), ctx.actor),
        status=201,
    )


def set_plan_cases_route(ctx):
    ctx.require_active()
    return ok(
        set_plan_cases(
            ctx.account_id,
            ctx.path("projectId"),
            ctx.path("planId"),
            ctx.json_body(max_bytes=LIST_BODY_BYTES),
            ctx.actor,
        )
    )


ROUTES: dict = {
    "GET /v1/qa/projects/{projectId}/plans": list_plans_route,
    "POST /v1/qa/projects/{projectId}/plans": create_plan_route,
    "GET /v1/qa/projects/{projectId}/plans/{planId}": get_plan_route,
    "PATCH /v1/qa/projects/{projectId}/plans/{planId}": update_plan_route,
    "POST /v1/qa/projects/{projectId}/plans/{planId}/archive": archive_plan_route,
    "POST /v1/qa/projects/{projectId}/plans/{planId}/duplicate": duplicate_plan_route,
    "PUT /v1/qa/projects/{projectId}/plans/{planId}/cases": set_plan_cases_route,
}
