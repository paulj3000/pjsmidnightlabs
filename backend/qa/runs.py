"""QA Manager: manual test runs and executions.

A run is created from a plan and snapshots, for every case, the exact case
version executed (the plan's pinned version or the case's current version) into
``EXEC#<run_id>#<case_id>`` (``case_snapshot``). Editing a case later never
changes what an existing run executes.

Executions are saved while the run is ``in_progress`` and not yet finalized
(optimistic concurrency via ``expected_version``). Finalizing fixes the overall
result. When no explicit result is given it is derived from the step results:

* any step ``failed`` → ``failed``; else any ``blocked`` → ``blocked``;
* otherwise every step must have a result (no ``not_run``), then:
  all ``passed`` → ``passed``; all ``not_applicable`` → ``not_applicable``;
  any ``skipped`` → ``skipped``; a mix of ``passed`` and ``not_applicable`` → ``passed``.

An execution cannot be finalized as ``not_run``, and an explicit ``passed``
is refused while a step is ``failed`` or ``blocked``. Finalized executions are
immutable except through ``/correct`` (reason required; an immutable
``EXECHIST#`` record is written and the change is audited).

Run counts only count finalized results; everything else is ``not_run``.
Skipped/blocked/not_applicable are never counted as passed. Each run keeps its
own ``commit_sha``; results are never merged across runs or commits.
The run item also keeps ``case_results`` ({case_id: {result, at}}) for the
plans module's progress computation, and every finalize/correct updates the
case's ``latest_*`` attributes.
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from shared import db
from shared.errors import ApiError, conflict, not_found, validation_error
from shared.ids import ulid
from shared.pagination import encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso

from . import cases as case_mod
from . import common
from . import plans as plan_mod
from .common import Issues
from .keys import CASE, EVID, EXEC, EXECHIST, PLAN, RUN, version_sk
from .settings import plain

MAX_SCAN = 1000  # runs examined per list request when filters are applied
MAX_EVIDENCE = 20
EXEC_BODY_BYTES = 131072
STEP_TEXT_MAX = 2000
_deser = TypeDeserializer()


# ---------------------------------------------------------------- serialization


def public_run(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        "run_id": item["run_id"],
        "project_id": item.get("project_id"),
        "plan_id": item.get("plan_id"),
        "plan_name": item.get("plan_name"),
        "name": item.get("name"),
        "repository": item.get("repository"),
        "branch": item.get("branch"),
        "commit_sha": item.get("commit_sha"),
        "build_id": item.get("build_id"),
        "environment": item.get("environment"),
        "tester": item.get("tester"),
        "status": item.get("status", "in_progress"),
        "started_at": item.get("started_at"),
        "completed_at": item.get("completed_at"),
        "notes": item.get("notes"),
        "counts": plan_mod.with_pass_rate(item.get("counts") or {}),
        "version": int(item.get("version", 1)),
        "created_by": item.get("created_by"),
    }
    return {k: v for k, v in out.items() if v is not None}


def exec_summary(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        "run_id": item["run_id"],
        "case_id": item["case_id"],
        "case_version": int(item.get("case_version", 1)),
        "title": item.get("title"),
        "position": int(item.get("position", 0)),
        "result": item.get("result", "not_run"),
        "finalized": bool(item.get("finalized", False)),
        "executed_by": item.get("executed_by"),
        "updated_at": item.get("updated_at"),
        "defect_ids": list(item.get("defect_ids") or []),
    }
    return {k: v for k, v in out.items() if v is not None}


def public_execution(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        **exec_summary(item),
        "case_snapshot": plain(item.get("case_snapshot") or {}),
        "steps": plain(item.get("steps") or []),
        "notes": item.get("notes"),
        "evidence_ids": list(item.get("evidence_ids") or []),
        "started_at": item.get("started_at"),
        "finalized_at": item.get("finalized_at"),
        "version": int(item.get("version", 1)),
        "corrections": plain(item.get("corrections") or []),
    }
    return {k: v for k, v in out.items() if v is not None}


# ---------------------------------------------------------------- reads


def _exec_sk(run_id: str, case_id: str) -> str:
    return f"{EXEC}{run_id}#{case_id}"


def get_run_item(account_id: str, pk: str, run_id: str, *, consistent: bool = False) -> dict[str, Any]:
    common.check_id("run", run_id, "Test run")
    item = common.get_item(pk, f"{RUN}{run_id}", consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Test run not found.")
    return item


def get_exec_item(account_id: str, pk: str, run_id: str, case_id: str, *, consistent=False) -> dict[str, Any]:
    common.check_id("case", case_id, "Execution")
    item = common.get_item(pk, _exec_sk(run_id, case_id), consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Execution not found.")
    return item


def load_executions(account_id: str, pk: str, run_id: str) -> list[dict[str, Any]]:
    items = [i for i in common.load_all(pk, f"{EXEC}{run_id}#") if i.get("account_id") == account_id]
    items.sort(key=lambda i: (int(i.get("position", 0)), i["case_id"]))
    return items


def run_detail(account_id: str, pk: str, run: dict[str, Any]) -> dict[str, Any]:
    executions = load_executions(account_id, pk, run["run_id"])
    return {**public_run(run), "executions": [exec_summary(e) for e in executions]}


def _batch_get(keys: list[dict[str, str]]) -> list[dict[str, Any]]:
    client = db.dynamodb_client()
    table = common.table_name()
    out: list[dict[str, Any]] = []
    for start in range(0, len(keys), 100):
        request = {table: {"Keys": [common.values(k) for k in keys[start : start + 100]], "ConsistentRead": True}}
        for _ in range(10):
            resp = client.batch_get_item(RequestItems=request)
            for raw in resp.get("Responses", {}).get(table, []):
                out.append({k: _deser.deserialize(v) for k, v in raw.items()})
            request = resp.get("UnprocessedKeys") or {}
            if not request:
                break
    return out


# ---------------------------------------------------------------- counts / cross-module data


def _effective(item: dict[str, Any]) -> str:
    return item.get("result", "not_run") if item.get("finalized") else "not_run"


def recompute_run(account_id: str, pk: str, run_id: str) -> list[dict[str, Any]]:
    """Recompute a run's counts and ``case_results`` from its executions."""
    executions = load_executions(account_id, pk, run_id)
    counts = plan_mod.result_counts([_effective(e) for e in executions])
    counts.pop("pass_rate", None)
    case_results = {
        e["case_id"]: {"result": e["result"], "at": e.get("finalized_at") or ""}
        for e in executions
        if e.get("finalized")
    }
    db.platform_table().update_item(
        Key={"pk": pk, "sk": f"{RUN}{run_id}"},
        UpdateExpression="SET #c = :c, case_results = :m, updated_at = :at",
        ConditionExpression="attribute_exists(sk)",
        ExpressionAttributeNames={"#c": "counts"},
        ExpressionAttributeValues={":c": counts, ":m": case_results, ":at": now_iso()},
    )
    return executions


def _update_case_latest(pk: str, run: dict[str, Any], execution: dict[str, Any], *, only_same_run: bool) -> None:
    sets = {
        "latest_result": execution["result"],
        "latest_result_at": execution.get("finalized_at") or now_iso(),
        "latest_run_id": run["run_id"],
        "latest_environment": run.get("environment"),
        "latest_commit_sha": run.get("commit_sha"),
    }
    names = {f"#l{i}": k for i, k in enumerate(sets)}
    vals: dict[str, Any] = {f":l{i}": v for i, v in enumerate(sets.values())}
    parts = [f"#l{i} = :l{i}" for i, (k, v) in enumerate(sets.items()) if v is not None]
    removes = [f"#l{i}" for i, v in enumerate(sets.values()) if v is None]
    vals = {k: v for k, v in vals.items() if v is not None}
    condition = "attribute_exists(sk)"
    if only_same_run:
        condition += " AND (attribute_not_exists(#lr) OR #lr = :run)"
        names["#lr"] = "latest_run_id"
        vals[":run"] = run["run_id"]
    expression = "SET " + ", ".join(parts) + (" REMOVE " + ", ".join(removes) if removes else "")
    try:
        db.platform_table().update_item(
            Key={"pk": pk, "sk": f"{CASE}{execution['case_id']}"},
            UpdateExpression=expression,
            ConditionExpression=condition,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=vals,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


# ---------------------------------------------------------------- runs


RUN_FIELDS = {
    "plan_id",
    "name",
    "repository",
    "branch",
    "commit_sha",
    "build_id",
    "environment",
    "tester",
    "notes",
    "case_ids",
}


def create_run(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    payload = common.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in RUN_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    plan_id = payload.get("plan_id")
    if not common.is_id("plan", plan_id):
        issues.add("plan_id", "must be a test plan id")
    fields: dict[str, Any] = {
        "name": common.text(payload, "name", 200, issues),
        "branch": common.branch(payload, "branch", issues),
        "commit_sha": common.sha(payload, "commit_sha", issues),
        "build_id": common.text(payload, "build_id", 200, issues),
        "environment": common.choice(payload, "environment", common.ENVIRONMENTS, issues, required=True),
        "tester": common.text(payload, "tester", 200, issues),
        "notes": common.text(payload, "notes", 5000, issues, multiline=True),
    }
    repository = payload.get("repository")
    if repository not in (None, ""):
        if not isinstance(repository, str) or not common.REPO_FULL_NAME_RE.match(repository.strip()):
            issues.add("repository", "must be a repository full name (owner/name)")
        else:
            fields["repository"] = repository.strip()
    subset = plan_mod._case_ids(payload.get("case_ids"), issues) if "case_ids" in payload else None
    issues.raise_if_any()

    plan = plan_mod.get_plan_item(account_id, pk, plan_id, consistent=True)
    if plan.get("status") == "archived":
        raise conflict("Runs cannot be started from an archived plan.", "plan_archived")
    members = plan_mod.plan_case_items(account_id, pk, plan_id)
    heads = {c["case_id"]: c for c in case_mod.load_cases(account_id, pk)} if members else {}
    member_ids = [m["case_id"] for m in members]
    if subset:
        for idx, case_id in enumerate(subset):
            if case_id not in member_ids:
                issues.add(f"case_ids[{idx}]", "is not in the plan")
            elif heads.get(case_id, {}).get("status", "archived") == "archived":
                issues.add(f"case_ids[{idx}]", "test case is archived")
        issues.raise_if_any()
        chosen = [m for m in members if m["case_id"] in set(subset)]
    else:
        # Archived (or missing) cases are left out of plan-wide runs.
        chosen = [m for m in members if heads.get(m["case_id"], {}).get("status", "archived") != "archived"]
    if not chosen:
        raise validation_error([{"field": "case_ids", "issue": "the run has no active test cases to execute"}])

    wanted = {
        m["case_id"]: int(m.get("pinned_version") or heads[m["case_id"]].get("current_version", 1)) for m in chosen
    }
    snapshots = {
        s["case_id"]: s
        for s in _batch_get([{"pk": pk, "sk": version_sk(cid, v)} for cid, v in wanted.items()])
        if s.get("account_id") == account_id
    }
    missing = [cid for cid in wanted if cid not in snapshots]
    if missing:
        raise validation_error([{"field": "case_ids", "issue": f"case version not found for {missing[0]}"}])

    run_id = common.new_id("run")
    at = now_iso()
    counts = plan_mod.result_counts(["not_run"] * len(chosen))
    counts.pop("pass_rate")
    run = {
        "pk": pk,
        "sk": f"{RUN}{run_id}",
        "account_id": account_id,
        "project_id": project_id,
        "run_id": run_id,
        "plan_id": plan_id,
        "plan_name": plan.get("name"),
        "status": "in_progress",
        "started_at": at,
        "updated_at": at,
        "counts": counts,
        "case_results": {},
        "version": 1,
        "created_by": actor[:200],
    }
    run.update({k: v for k, v in fields.items() if v is not None})
    db.platform_table().put_item(Item=run, ConditionExpression="attribute_not_exists(sk)")
    with db.platform_table().batch_writer() as batch:
        for position, member in enumerate(chosen, start=1):
            snapshot = case_mod.public_version(snapshots[member["case_id"]])
            batch.put_item(
                Item={
                    "pk": pk,
                    "sk": _exec_sk(run_id, member["case_id"]),
                    "account_id": account_id,
                    "project_id": project_id,
                    "run_id": run_id,
                    "plan_id": plan_id,
                    "case_id": member["case_id"],
                    "case_version": snapshot["version"],
                    "title": snapshot.get("title"),
                    "test_type": snapshot.get("test_type", "manual"),
                    "position": position,
                    "result": "not_run",
                    "finalized": False,
                    "case_snapshot": snapshot,
                    "steps": [
                        {"index": s["index"], "result": "not_run", "evidence_ids": []}
                        for s in snapshot.get("steps") or []
                    ],
                    "evidence_ids": [],
                    "defect_ids": [],
                    "corrections": [],
                    "environment": run["environment"],
                    **({"commit_sha": run["commit_sha"]} if run.get("commit_sha") else {}),
                    **({"repository": run["repository"]} if run.get("repository") else {}),
                    "version": 1,
                    "updated_at": at,
                }
            )
    plan_moved = None
    if plan.get("status") in ("draft", "ready"):
        try:
            common.versioned_update(
                pk,
                f"{PLAN}{plan_id}",
                current_version=int(plan.get("version", 1)),
                sets={"status": "in_progress", "updated_at": at},
                label="test plan",
            )
            plan_moved = plan.get("status")
            record_audit(
                account_id,
                actor,
                "qa.plan_status_changed",
                "qa_plan",
                plan_id,
                {"from": plan_moved, "to": "in_progress", "run_id": run_id},
            )
        except ApiError:
            pass  # someone changed the plan meanwhile; its status stays user-managed
    record_activity(
        account_id,
        type="qa.execution_started",
        title=f"Test run started for {plan.get('name')}",
        project_ids=[project_id],
        repo_name=run.get("repository"),
        actor=actor,
        details={
            "run_id": run_id,
            "plan_id": plan_id,
            "environment": run["environment"],
            "commit_sha": run.get("commit_sha"),
            "case_count": len(chosen),
            "plan_status_from": plan_moved,
        },
    )
    return run_detail(account_id, pk, run)


def _commit_matches(stored: str | None, wanted: str) -> bool:
    if not stored:
        return False
    return stored.startswith(wanted) or wanted.startswith(stored)


def list_runs(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    pk = common.project_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=50, maximum=100)
    issues = Issues()
    plan_id = params.get("plan_id") or None
    if plan_id and not common.is_id("plan", plan_id):
        issues.add("plan_id", "must be a test plan id")
    status = common.choice(params, "status", common.RUN_STATUSES, issues)
    environment = common.choice(params, "environment", common.ENVIRONMENTS, issues)
    commit = common.sha(params, "commit_sha", issues)
    issues.raise_if_any()

    def match(run: dict[str, Any]) -> bool:
        if run.get("account_id") != account_id:
            return False
        if plan_id and run.get("plan_id") != plan_id:
            return False
        if status and run.get("status") != status:
            return False
        if environment and run.get("environment") != environment:
            return False
        return not (commit and not _commit_matches(run.get("commit_sha"), commit))

    out: list[dict[str, Any]] = []
    cursor = params.get("cursor")
    scanned = 0
    next_cursor = None
    while True:
        batch, page_cursor = common.query_page(
            pk, RUN, limit=min(100, max(limit, 25)), cursor=cursor, kind="run", forward=False
        )
        stopped = False
        for item in batch:
            scanned += 1
            if match(item):
                out.append(item)
            if len(out) >= limit or scanned >= MAX_SCAN:
                stopped = True
                is_last = item is batch[-1] and page_cursor is None
                next_cursor = None if is_last else encode_cursor("run", item["sk"])
                break
        if stopped or page_cursor is None:
            break
        cursor = page_cursor
    return [public_run(r) for r in out], {"limit": limit, "next_cursor": next_cursor}


def update_run(account_id: str, project_id: str, run_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    run = get_run_item(account_id, pk, run_id, consistent=True)
    payload = common.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("notes", "status", "expected_version"):
            issues.add(str(key)[:64], "unknown field")
    expected = common.expected_version(payload, issues)
    sets: dict[str, Any] = {}
    removes: list[str] = []
    if "notes" in payload:
        notes = common.text(payload, "notes", 5000, issues, multiline=True)
        if notes:
            sets["notes"] = notes
        elif run.get("notes"):
            removes.append("notes")
    status = common.choice(payload, "status", ("aborted",), issues)
    issues.raise_if_any()
    version = common.check_expected(run, expected, "test run")
    if status == "aborted" and run.get("status") != "aborted":
        if run.get("status") != "in_progress":
            raise conflict("Only a run in progress can be aborted.", "run_not_in_progress")
        at = now_iso()
        sets.update({"status": "aborted", "completed_at": at})
    if not sets and not removes:
        return public_run(run)
    sets["updated_at"] = now_iso()
    common.versioned_update(pk, f"{RUN}{run_id}", current_version=version, sets=sets, removes=removes, label="test run")
    if sets.get("status") == "aborted":
        record_audit(account_id, actor, "qa.run_aborted", "qa_run", run_id, {"project_id": project_id})
    return public_run(get_run_item(account_id, pk, run_id, consistent=True))


def complete_run(account_id: str, project_id: str, run_id: str, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    run = get_run_item(account_id, pk, run_id, consistent=True)
    if run.get("status") != "in_progress":
        raise conflict("Only a run in progress can be completed.", "run_not_in_progress")
    at = now_iso()
    common.versioned_update(
        pk,
        f"{RUN}{run_id}",
        current_version=int(run.get("version", 1)),
        sets={"status": "completed", "completed_at": at, "updated_at": at},
        label="test run",
    )
    recompute_run(account_id, pk, run_id)
    run = get_run_item(account_id, pk, run_id, consistent=True)
    counts = plan_mod.with_pass_rate(run.get("counts") or {})
    record_activity(
        account_id,
        type="qa.execution_completed",
        title=f"Test run completed for {run.get('plan_name')}",
        summary=f"{counts['passed']} passed, {counts['failed']} failed, {counts['blocked']} blocked, "
        f"{counts['skipped']} skipped, {counts['not_run']} not run",
        severity="warning" if counts["failed"] or counts["blocked"] else "success",
        project_ids=[project_id],
        repo_name=run.get("repository"),
        actor=actor,
        details={
            "run_id": run_id,
            "plan_id": run.get("plan_id"),
            "commit_sha": run.get("commit_sha"),
            "counts": counts,
        },
    )
    return run_detail(account_id, pk, run)


# ---------------------------------------------------------------- executions


def _evidence_list(value: Any, name: str, issues: Issues) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > MAX_EVIDENCE:
        issues.add(name, f"must be a list of at most {MAX_EVIDENCE} evidence ids")
        return None
    out: list[str] = []
    for idx, entry in enumerate(value):
        if not common.is_id("evidence", entry):
            issues.add(f"{name}[{idx}]", "must be an evidence id")
            return None
        if entry not in out:
            out.append(entry)
    return out


def _validate_save(payload: Any, execution: dict[str, Any], issues: Issues) -> dict[str, Any]:
    payload = common.body_object(payload)
    for key in payload:
        if key not in ("steps", "result", "notes", "evidence_ids", "expected_version"):
            issues.add(str(key)[:64], "unknown field")
    out: dict[str, Any] = {"expected_version": common.expected_version(payload, issues)}
    if "result" in payload:
        out["result"] = common.choice(payload, "result", common.RESULTS, issues)
    if "notes" in payload:
        out["notes"] = common.text(payload, "notes", 5000, issues, multiline=True)
    if "evidence_ids" in payload:
        out["evidence_ids"] = _evidence_list(payload.get("evidence_ids"), "evidence_ids", issues) or []
    if "steps" in payload:
        raw = payload.get("steps")
        steps = [dict(s) for s in plain(execution.get("steps") or [])]
        by_index = {s["index"]: s for s in steps}
        if not isinstance(raw, list) or len(raw) > 100:
            issues.add("steps", "must be a list of at most 100 step results")
        else:
            for pos, step in enumerate(raw):
                field = f"steps[{pos}]"
                if not isinstance(step, dict):
                    issues.add(field, "must be an object")
                    continue
                unknown = set(step) - {"index", "result", "actual_result", "notes", "evidence_ids"}
                if unknown:
                    issues.add(f"{field}.{sorted(unknown)[0]}", "unknown field")
                    continue
                index = step.get("index")
                if isinstance(index, bool) or not isinstance(index, int) or index not in by_index:
                    issues.add(f"{field}.index", "does not match a step of this test case")
                    continue
                target = by_index[index]
                local = Issues()
                if "result" in step:
                    result = common.choice(step, "result", common.RESULTS, local)
                    if result:
                        target["result"] = result
                for name in ("actual_result", "notes"):
                    if name in step:
                        value = common.text(step, name, STEP_TEXT_MAX, local, multiline=True)
                        if value:
                            target[name] = value
                        else:
                            target.pop(name, None)
                if "evidence_ids" in step:
                    target["evidence_ids"] = _evidence_list(step.get("evidence_ids"), "evidence_ids", local) or []
                for entry in local:
                    issues.add(f"{field}.{entry['field']}", entry["issue"])
        out["steps"] = steps
    return out


def _check_evidence(account_id: str, pk: str, changes: dict[str, Any], issues: Issues) -> None:
    """Every referenced evidence id must exist in this project (unknown evidence is rejected)."""
    ids = set(changes.get("evidence_ids") or [])
    for step in changes.get("steps") or []:
        ids.update(step.get("evidence_ids") or [])
    if not ids:
        return
    found = {
        i["evidence_id"]
        for i in _batch_get([{"pk": pk, "sk": f"{EVID}{e}"} for e in sorted(ids)])
        if i.get("account_id") == account_id and i.get("evidence_id") and i.get("status") != "rejected"
    }
    for evidence_id in sorted(ids - found):
        issues.add("evidence_ids", f"evidence {evidence_id} not found")


def derive_result(steps: list[dict[str, Any]]) -> str | None:
    results = [s.get("result", "not_run") for s in steps]
    if not results:
        return None
    if "failed" in results:
        return "failed"
    if "blocked" in results:
        return "blocked"
    if "not_run" in results:
        return None
    if all(r == "not_applicable" for r in results):
        return "not_applicable"
    if "skipped" in results:
        return "skipped"
    return "passed"


def _load_for_write(account_id: str, project_id: str, run_id: str, case_id: str):
    pk = common.project_pk(account_id, project_id)
    run = get_run_item(account_id, pk, run_id, consistent=True)
    execution = get_exec_item(account_id, pk, run_id, case_id, consistent=True)
    return pk, run, execution


def _apply(pk: str, execution: dict[str, Any], changes: dict[str, Any], extra: dict[str, Any], actor: str) -> None:
    version = common.check_expected(execution, changes.pop("expected_version", None), "execution")
    sets: dict[str, Any] = {"updated_at": now_iso(), "executed_by": actor[:200], **extra}
    removes: list[str] = []
    if not execution.get("started_at"):
        sets["started_at"] = sets["updated_at"]
    for key, value in changes.items():
        if value is None or value == "":
            if key in execution:
                removes.append(key)
        else:
            sets[key] = value
    common.versioned_update(
        pk,
        _exec_sk(execution["run_id"], execution["case_id"]),
        current_version=version,
        sets=sets,
        removes=removes,
        label="execution",
    )


def save_execution(account_id: str, project_id: str, run_id: str, case_id: str, payload: Any, actor: str):
    pk, run, execution = _load_for_write(account_id, project_id, run_id, case_id)
    issues = Issues()
    changes = _validate_save(payload, execution, issues)
    issues.raise_if_any()
    _check_evidence(account_id, pk, changes, issues)
    issues.raise_if_any()
    if run.get("status") != "in_progress":
        raise conflict("The run is not in progress.", "run_not_in_progress")
    if execution.get("finalized"):
        raise conflict("This execution is finalized. Use a correction to change its result.", "execution_finalized")
    if changes.get("result") is None:
        changes.pop("result", None)
    _apply(pk, execution, changes, {}, actor)
    return public_execution(get_exec_item(account_id, pk, run_id, case_id, consistent=True))


def finalize_execution(account_id: str, project_id: str, run_id: str, case_id: str, payload: Any, actor: str):
    pk, run, execution = _load_for_write(account_id, project_id, run_id, case_id)
    issues = Issues()
    changes = _validate_save(payload, execution, issues)
    issues.raise_if_any()
    _check_evidence(account_id, pk, changes, issues)
    issues.raise_if_any()
    if run.get("status") != "in_progress":
        raise conflict("The run is not in progress.", "run_not_in_progress")
    if execution.get("finalized"):
        raise conflict("This execution is already finalized.", "execution_finalized")
    steps = changes.get("steps") or plain(execution.get("steps") or [])
    explicit = changes.pop("result", None)
    step_results = {s.get("result") for s in steps}
    if explicit == "not_run":
        issues.add("result", "an execution cannot be finalized as not_run")
    elif explicit == "passed" and step_results & {"failed", "blocked"}:
        issues.add("result", "cannot be passed while a step failed or is blocked")
    result = explicit or derive_result(steps)
    if result is None and not issues:
        issues.add("result", "required: give a result or record a result for every step")
    issues.raise_if_any()
    at = now_iso()
    _apply(pk, execution, changes, {"result": result, "finalized": True, "finalized_at": at}, actor)
    recompute_run(account_id, pk, run_id)
    final = get_exec_item(account_id, pk, run_id, case_id, consistent=True)
    _update_case_latest(pk, run, final, only_same_run=False)
    if result == "failed":
        record_activity(
            account_id,
            type="qa.test_failed",
            title=f"Test failed: {final.get('title')}",
            severity="warning",
            project_ids=[project_id],
            repo_name=run.get("repository"),
            actor=actor,
            details={
                "run_id": run_id,
                "case_id": case_id,
                "case_version": int(final.get("case_version", 1)),
                "environment": run.get("environment"),
                "commit_sha": run.get("commit_sha"),
            },
        )
    return public_execution(final)


def correct_execution(account_id: str, project_id: str, run_id: str, case_id: str, payload: Any, actor: str):
    pk, run, execution = _load_for_write(account_id, project_id, run_id, case_id)
    payload = common.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("result", "reason", "expected_version"):
            issues.add(str(key)[:64], "unknown field")
    result = common.choice(payload, "result", common.RESULTS, issues, required=True)
    reason = common.text(payload, "reason", 1000, issues, required=True, multiline=True)
    expected = common.expected_version(payload, issues)
    if result == "not_run":
        issues.add("result", "a correction cannot set not_run")
    issues.raise_if_any()
    if not execution.get("finalized"):
        raise conflict("Only finalized executions can be corrected.", "execution_not_finalized")
    if result == execution.get("result"):
        raise validation_error([{"field": "result", "issue": "is the current result"}])
    version = common.check_expected(execution, expected, "execution")
    at = now_iso()
    correction_id = ulid()
    correction = {
        "correction_id": correction_id,
        "from_result": execution.get("result"),
        "to_result": result,
        "reason": reason,
        "actor": actor[:200],
        "at": at,
    }
    history = {
        "pk": pk,
        "sk": f"{EXECHIST}{run_id}#{correction_id}",
        "account_id": account_id,
        "project_id": project_id,
        "run_id": run_id,
        "case_id": case_id,
        **correction,
    }
    table = common.table_name()
    try:
        common.transact(
            [
                {
                    "Update": {
                        "TableName": table,
                        "Key": common.values({"pk": pk, "sk": _exec_sk(run_id, case_id)}),
                        "UpdateExpression": "SET #r = :r, version = :next, updated_at = :at, "
                        "corrections = list_append(if_not_exists(corrections, :empty), :c)",
                        "ConditionExpression": "attribute_exists(sk) AND version = :v AND finalized = :t",
                        "ExpressionAttributeNames": {"#r": "result"},
                        "ExpressionAttributeValues": common.values(
                            {
                                ":r": result,
                                ":next": version + 1,
                                ":v": version,
                                ":at": at,
                                ":t": True,
                                ":empty": [],
                                ":c": [correction],
                            }
                        ),
                    }
                },
                {
                    "Put": {
                        "TableName": table,
                        "Item": common.attr(history),
                        "ConditionExpression": "attribute_not_exists(sk)",
                    }
                },
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise conflict(
                "The execution was changed by someone else. Reload and try again.", "version_conflict"
            ) from exc
        raise
    recompute_run(account_id, pk, run_id)
    final = get_exec_item(account_id, pk, run_id, case_id, consistent=True)
    _update_case_latest(pk, run, final, only_same_run=True)
    record_audit(
        account_id,
        actor,
        "qa.execution_corrected",
        "qa_execution",
        f"{run_id}/{case_id}",
        {"project_id": project_id, "from": correction["from_result"], "to": result, "reason": reason[:500]},
    )
    return public_execution(final)


# ---------------------------------------------------------------- routes


def list_runs_route(ctx):
    items, pagination = list_runs(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_run_route(ctx):
    ctx.require_active()
    return ok(
        create_run(ctx.account_id, ctx.path("projectId"), ctx.json_body(max_bytes=plan_mod.LIST_BODY_BYTES), ctx.actor),
        status=201,
    )


def get_run_route(ctx):
    pk = common.project_pk(ctx.account_id, ctx.path("projectId"))
    return ok(run_detail(ctx.account_id, pk, get_run_item(ctx.account_id, pk, ctx.path("runId"))))


def update_run_route(ctx):
    ctx.require_active()
    return ok(update_run(ctx.account_id, ctx.path("projectId"), ctx.path("runId"), ctx.json_body(), ctx.actor))


def complete_run_route(ctx):
    ctx.require_active()
    return ok(complete_run(ctx.account_id, ctx.path("projectId"), ctx.path("runId"), ctx.actor))


def get_execution_route(ctx):
    pk = common.project_pk(ctx.account_id, ctx.path("projectId"))
    run = get_run_item(ctx.account_id, pk, ctx.path("runId"))
    return ok(public_execution(get_exec_item(ctx.account_id, pk, run["run_id"], ctx.path("caseId"))))


def _exec_route(fn):
    def route(ctx):
        ctx.require_active()
        return ok(
            fn(
                ctx.account_id,
                ctx.path("projectId"),
                ctx.path("runId"),
                ctx.path("caseId"),
                ctx.json_body(max_bytes=EXEC_BODY_BYTES),
                ctx.actor,
            )
        )

    return route


_EXEC = "/v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}"
ROUTES: dict = {
    "GET /v1/qa/projects/{projectId}/runs": list_runs_route,
    "POST /v1/qa/projects/{projectId}/runs": create_run_route,
    "GET /v1/qa/projects/{projectId}/runs/{runId}": get_run_route,
    "PATCH /v1/qa/projects/{projectId}/runs/{runId}": update_run_route,
    "POST /v1/qa/projects/{projectId}/runs/{runId}/complete": complete_run_route,
    f"GET {_EXEC}": get_execution_route,
    f"PUT {_EXEC}": _exec_route(save_execution),
    f"POST {_EXEC}/finalize": _exec_route(finalize_execution),
    f"POST {_EXEC}/correct": _exec_route(correct_execution),
}
