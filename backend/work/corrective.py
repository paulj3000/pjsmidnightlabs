"""Defect-to-task integration (v0.4): corrective tasks and retest recommendations.

Corrective task (``POST /v1/qa/projects/{projectId}/defects/{defectId}/corrective-task``):
a ``defect`` task built from the QA defect (title ``Fix DEF-n: …``, reproduction steps,
expected/actual behaviour, the failed test case, QA evidence references, a default
acceptance criterion "Defect DEF-n retest passes", priority mapped from severity).

Exactly one corrective task exists per defect, across retries, synchronization events and
concurrent requests. The claim is a conditional put of ``CORR#<defect_id>`` in the project's
work partition:

1. ``PutItem CORR#<defect>`` with ``attribute_not_exists(sk)`` (state ``pending``, random
   ``claim_id``). Only one request can win.
2. The winner creates the task, then sets ``task_id`` on the claim (conditional on its
   ``claim_id``) and adds ``corrective_task_id`` to the defect (additive attribute; the
   defect's ``version`` is bumped like any other defect write, plus a ``DEFHIST`` entry).
   If task creation fails the claim is released so the user can retry.
3. A loser reads the claim: with a ``task_id`` it returns that task (``200``,
   ``created: false``); while the winner is still working it waits briefly and otherwise
   answers ``409 corrective_task_in_progress``. A claim left ``pending`` longer than
   ``STALE_CLAIM_SECONDS`` (crashed request) can be taken over, again conditionally.

Retest: when a corrective task is ``ready_for_qa`` or later and its linked pull requests are
merged or its automated results pass, moving the linked defect(s) to ``ready_for_retest`` is
*recommended*. ``POST …/request-retest`` performs that move on an explicit user request
through the QA defects module's own transition rules. Nothing here ever verifies or closes a
defect or verifies/completes a task.
"""

from __future__ import annotations

import secrets
import time
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity
from qa import common as qa_c
from qa import defects as qa_defects
from qa.keys import DEFECT, DEFHIST, qa_partition
from shared import db
from shared.errors import ApiError, conflict, not_found
from shared.ids import ulid
from shared.responses import ok
from shared.timeutil import now, now_iso, parse_iso

from . import common as c
from .keys import CORR
from .requirements import ProjectData, plain

SEVERITY_PRIORITY = {"critical": "critical", "high": "high", "medium": "medium", "low": "low", "informational": "low"}
# Task statuses from which a retest of the linked defects makes sense.
RETEST_READY_STATUSES = frozenset({"ready_for_qa", "qa_in_progress", "verified", "completed"})
AWAITING_RETEST = frozenset({"ready_for_retest", "retesting"})
STALE_CLAIM_SECONDS = 120
CLAIM_WAIT_SECONDS = 3.0
CLAIM_POLL_SECONDS = 0.2
INPUT_FIELDS = {"assigned_agent_id", "assigned_developer", "priority", "milestone_id", "acceptance_criteria"}
MAX_EXTRA_CRITERIA = 20


# ---------------------------------------------------------------- task payload


def _section(title: str, value: Any) -> list[str]:
    text = str(value or "").strip()
    return [title + ":", text, ""] if text else []


def build_task_payload(defect: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    """The corrective task's create payload (plain text everywhere)."""
    defect = plain(defect)
    key = defect.get("key") or "DEF-?"
    lines = [f"Corrective task for QA defect {key} (severity {defect.get('severity', 'medium')}).", ""]
    for title, name in (
        ("Description", "description"),
        ("Steps to reproduce", "reproduction_steps"),
        ("Expected behavior", "expected_behavior"),
        ("Actual behavior", "actual_behavior"),
    ):
        lines += _section(title, defect.get(name))
    facts = []
    for label, name in (
        ("Environment", "environment"),
        ("Affected version", "affected_version"),
        ("Affected commit", "affected_commit"),
        ("Repository", "repository"),
        ("Failed test case", "case_id"),
        ("QA run", "run_id"),
    ):
        if defect.get(name):
            facts.append(f"{label}: {defect[name]}")
    evidence_ids = list(defect.get("evidence_ids") or [])
    if evidence_ids:
        facts.append("QA evidence: " + ", ".join(evidence_ids))
    if facts:
        lines += ["Details:", *facts, ""]
    lines.append("The defect is verified and closed only in the QA Manager after a passing retest.")
    description = "\n".join(lines).strip()[:20000]

    criterion: dict[str, Any] = {"text": f"Defect {key} retest passes"}
    if evidence_ids:
        refs: list[str] = []
        for evid in evidence_ids:
            if len(",".join([*refs, evid])) > 200:
                break
            refs.append(evid)
        criterion["evidence"] = {
            "kind": "note",
            "ref": ",".join(refs),
            "note": f"QA evidence attached to {key}: {', '.join(evidence_ids)}"[:2000],
        }
    criteria = [criterion, *({"text": t} for t in options.get("acceptance_criteria") or [])]
    payload: dict[str, Any] = {
        "title": f"Fix {key}: {defect.get('title') or ''}".strip()[:200],
        "description": description,
        "type": "defect",
        "priority": options.get("priority") or SEVERITY_PRIORITY.get(defect.get("severity"), "medium"),
        "acceptance_criteria": criteria,
        "defect_ids": [defect["defect_id"]],
        "metadata": {"source_defect": key},
    }
    if defect.get("severity") in c.TASK_SEVERITIES:
        payload["severity"] = defect["severity"]
    if defect.get("case_id"):
        payload["test_case_ids"] = [defect["case_id"]]
    if defect.get("repository") and c.REPO_FULL_NAME_RE.match(str(defect["repository"])):
        payload["repository"] = defect["repository"]
    for name in ("assigned_agent_id", "assigned_developer", "milestone_id"):
        if options.get(name):
            payload[name] = options[name]
    return payload


def _options(payload: Any) -> dict[str, Any]:
    payload = c.body_object(payload)
    issues = c.Issues()
    for key in payload:
        if key not in INPUT_FIELDS:
            issues.add(key, "unknown field")
    out: dict[str, Any] = {}
    priority = c.choice(payload, "priority", c.TASK_PRIORITIES, issues)
    if priority:
        out["priority"] = priority
    for name in ("assigned_agent_id", "assigned_developer", "milestone_id"):
        value = c.text(payload, name, 120, issues)
        if value:
            out[name] = value  # format and existence are validated by tasks.create_task
    extra = c.string_list(payload, "acceptance_criteria", issues, max_items=MAX_EXTRA_CRITERIA, max_length=2000)
    if extra:
        out["acceptance_criteria"] = extra
    issues.raise_if_any()
    return out


# ---------------------------------------------------------------- claim (CORR#<defect>)


def _claim_key(pk: str, defect_id: str) -> dict[str, str]:
    return {"pk": pk, "sk": f"{CORR}{defect_id}"}


def _try_claim(pk: str, account_id: str, project_id: str, defect_id: str, actor: str) -> str | None:
    claim_id = secrets.token_hex(12)
    try:
        db.platform_table().put_item(
            Item={
                **_claim_key(pk, defect_id),
                "account_id": account_id,
                "project_id": project_id,
                "defect_id": defect_id,
                "state": "pending",
                "claim_id": claim_id,
                "claimed_at": now_iso(),
                "claimed_by": actor[:200],
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
        return claim_id
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise


def _take_over(pk: str, defect_id: str, claim: dict[str, Any], actor: str) -> str | None:
    """Replace a stale pending claim (its request died) — conditional, so only one request wins."""
    claim_id = secrets.token_hex(12)
    try:
        db.platform_table().update_item(
            Key=_claim_key(pk, defect_id),
            UpdateExpression="SET claim_id = :new, claimed_at = :at, claimed_by = :by",
            ConditionExpression="claim_id = :old AND attribute_not_exists(task_id)",
            ExpressionAttributeValues={
                ":new": claim_id,
                ":old": claim.get("claim_id"),
                ":at": now_iso(),
                ":by": actor[:200],
            },
        )
        return claim_id
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise


def _release(pk: str, defect_id: str, claim_id: str) -> None:
    try:
        db.platform_table().delete_item(
            Key=_claim_key(pk, defect_id),
            ConditionExpression="claim_id = :c AND attribute_not_exists(task_id)",
            ExpressionAttributeValues={":c": claim_id},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def _is_stale(claim: dict[str, Any]) -> bool:
    try:
        return (now() - parse_iso(str(claim.get("claimed_at")))).total_seconds() > STALE_CLAIM_SECONDS
    except (TypeError, ValueError):
        return True


def _existing_task(account_id: str, project_id: str, task_id: str) -> dict[str, Any]:
    from . import tasks

    return tasks.public_task(tasks.get_task(account_id, project_id, task_id, consistent=True))


def _link_defect(account_id: str, project_id: str, defect: dict[str, Any], task: dict[str, Any], actor: str) -> None:
    """Additive ``corrective_task_id`` on the QA defect (version bumped, history recorded)."""
    qa_pk = qa_partition(account_id, project_id)
    ts = now_iso()
    try:
        db.platform_table().update_item(
            Key={"pk": qa_pk, "sk": f"{DEFECT}{defect['defect_id']}"},
            UpdateExpression="SET corrective_task_id = :t, updated_at = :at ADD version :one",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeValues={":t": task["task_id"], ":at": ts, ":one": 1},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return  # defect removed meanwhile; the claim still prevents duplicates
        raise
    db.platform_table().put_item(
        Item={
            "pk": qa_pk,
            "sk": f"{DEFHIST}{defect['defect_id']}#{ulid()}",
            "account_id": account_id,
            "project_id": project_id,
            "defect_id": defect["defect_id"],
            "at": ts,
            "actor": actor[:200],
            "action": "linked",
            "fields": ["corrective_task_id"],
            "note": f"Corrective task {task.get('key')} created",
        }
    )


def create_corrective_task(
    account_id: str, project_id: str, defect_id: str, payload: Any, actor: str
) -> tuple[dict[str, Any], bool]:
    """Returns ``(task, created)``. Idempotent per defect (see the module docstring)."""
    from . import tasks

    pk = c.work_pk(account_id, project_id)
    options = _options(payload)
    qa_c.check_id("defect", defect_id, "Defect")
    defect = qa_c.get_item(qa_partition(account_id, project_id), f"{DEFECT}{defect_id}", consistent=True)
    if not defect or defect.get("account_id") != account_id:
        raise not_found("Defect not found.")
    claim_id = _try_claim(pk, account_id, project_id, defect_id, actor)
    deadline = time.monotonic() + CLAIM_WAIT_SECONDS
    while claim_id is None:
        claim = c.get_item(pk, f"{CORR}{defect_id}", consistent=True)
        if claim is None:  # released by a failed request: try again
            claim_id = _try_claim(pk, account_id, project_id, defect_id, actor)
            continue
        if claim.get("task_id"):
            try:
                return _existing_task(account_id, project_id, claim["task_id"]), False
            except ApiError as exc:
                if exc.status != 404:
                    raise
                raise conflict(
                    "The corrective task recorded for this defect no longer exists.", "corrective_task_missing"
                ) from exc
        if _is_stale(claim):
            claim_id = _take_over(pk, defect_id, claim, actor)
            continue
        if time.monotonic() >= deadline:
            raise conflict(
                "A corrective task for this defect is being created by another request. Retry shortly.",
                "corrective_task_in_progress",
            )
        time.sleep(CLAIM_POLL_SECONDS)

    try:
        task = tasks.create_task(account_id, project_id, build_task_payload(defect, options), actor, source="user")
    except BaseException:
        _release(pk, defect_id, claim_id)
        raise
    db.platform_table().update_item(
        Key=_claim_key(pk, defect_id),
        UpdateExpression="SET task_id = :t, task_key = :k, #s = :linked, linked_at = :at",
        ConditionExpression="claim_id = :c",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={
            ":t": task["task_id"],
            ":k": task.get("key"),
            ":linked": "linked",
            ":at": now_iso(),
            ":c": claim_id,
        },
    )
    _link_defect(account_id, project_id, defect, task, actor)
    record_activity(
        account_id,
        type="work.corrective_task_created",
        title=f"Corrective task {task.get('key')} created for defect {defect.get('key')}",
        severity="warning" if defect.get("severity") in ("critical", "high") else "info",
        project_ids=[project_id],
        agent_id=task.get("assigned_agent_id"),
        actor=actor,
        details={"task_id": task["task_id"], "defect_id": defect_id, "defect_key": defect.get("key")},
    )
    return task, True


# ---------------------------------------------------------------- retest


def _linked_defects(account_id: str, project_id: str, task: dict[str, Any]) -> list[dict[str, Any]]:
    data = ProjectData(account_id, project_id)
    ids = list(task.get("defect_ids") or [])
    if not ids:
        return []
    from .requirements import batch_get

    found = batch_get(data.qa_pk, [f"{DEFECT}{d}" for d in ids])
    return [
        found[f"{DEFECT}{d}"]
        for d in ids
        if f"{DEFECT}{d}" in found and found[f"{DEFECT}{d}"].get("account_id") == account_id
    ]


def _can_move(defect: dict[str, Any]) -> bool:
    return "ready_for_retest" in qa_defects.TRANSITIONS.get(defect.get("status", "open"), ())


def retest_recommendation(account_id: str, project_id: str, task: dict[str, Any]) -> dict[str, Any]:
    data = ProjectData(account_id, project_id)
    reasons: list[str] = []
    defects = _linked_defects(account_id, project_id, task)
    status = task.get("status")
    ready = status in RETEST_READY_STATUSES
    if ready:
        reasons.append(f"{task.get('key')} is {status}.")
    else:
        reasons.append(f"{task.get('key')} is {status}; a retest is recommended once it reaches ready for QA.")
    prs = data.task_pull_requests(task)
    merged = [pr for pr in prs if pr.get("merged")]
    automated = data.automated(task)
    signal = False
    if merged:
        signal = True
        reasons.append(f"{len(merged)} of {len(prs)} linked pull request(s) merged.")
    elif prs:
        reasons.append("No linked pull request is merged yet.")
    else:
        reasons.append("No pull requests are linked to the task.")
    if automated["reports"]:
        if automated["failed"]:
            reasons.append(f"{automated['failed']} automated suite(s) failed on the task's latest commits.")
        elif automated["passed"]:
            signal = True
            reasons.append(f"{automated['passed']} automated suite(s) passed on the task's latest commits.")
    else:
        reasons.append("No automated test reports matched the task's commits or branches.")
    movable = [d for d in defects if _can_move(d)]
    if not defects:
        reasons.append("No QA defects are linked to the task.")
    elif not movable:
        reasons.append("No linked defect is in a state that can move to ready for retest.")
    recommend = ready and signal and not automated["failed"] and bool(movable)
    if recommend:
        reasons.append("Recommended: move the linked defect(s) to ready for retest. Defects are never closed here.")
    return {
        "recommend": recommend,
        "reasons": reasons,
        "defects": [
            {
                "defect_id": d["defect_id"],
                "key": d.get("key"),
                "status": d.get("status"),
                "can_move": _can_move(d),
            }
            for d in defects
        ],
    }


def request_retest(account_id: str, project_id: str, task_id: str, payload: Any, actor: str) -> dict[str, Any]:
    from . import tasks

    payload = c.body_object(payload)
    issues = c.Issues()
    for key in payload:
        if key != "note":
            issues.add(key, "unknown field")
    note = c.text(payload, "note", 2000, issues, multiline=True)
    issues.raise_if_any()
    task = tasks.get_task(account_id, project_id, task_id, consistent=True)
    if task.get("status") not in RETEST_READY_STATUSES:
        raise conflict(
            f"{task.get('key')} is {task.get('status')}; request a retest once the task is ready for QA.",
            "task_not_ready_for_retest",
        )
    moved: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for defect in _linked_defects(account_id, project_id, task):
        entry = {"defect_id": defect["defect_id"], "key": defect.get("key"), "status": defect.get("status")}
        if defect.get("status") in AWAITING_RETEST:
            skipped.append({**entry, "reason": "already awaiting retest"})
            continue
        if not _can_move(defect):
            skipped.append({**entry, "reason": f"cannot move from {defect.get('status')} to ready_for_retest"})
            continue
        try:
            updated = qa_defects.update_defect(
                account_id,
                project_id,
                defect["defect_id"],
                {"status": "ready_for_retest", "note": note or f"Retest requested from {task.get('key')}"},
                actor,
            )
        except ApiError as exc:
            skipped.append({**entry, "reason": exc.message})
            continue
        moved.append({**entry, "status": updated.get("status")})
    if moved:
        tasks.write_history(
            account_id,
            project_id,
            task_id,
            {
                "type": "link",
                "reason": "Retest requested for " + ", ".join(str(m["key"]) for m in moved),
                "actor": actor,
                "actor_type": "user",
            },
        )
        record_activity(
            account_id,
            type="work.retest_requested",
            title=f"Retest requested for {', '.join(str(m['key']) for m in moved)} ({task.get('key')})",
            project_ids=[project_id],
            actor=actor,
            details={"task_id": task_id, "defect_ids": [m["defect_id"] for m in moved]},
        )
    task = tasks.get_task(account_id, project_id, task_id, consistent=True)
    out = retest_recommendation(account_id, project_id, task)
    out["moved"] = moved
    out["skipped"] = skipped
    return out


# ---------------------------------------------------------------- routes


def corrective_route(ctx):
    ctx.require_active()
    task, created = create_corrective_task(
        ctx.account_id, ctx.path("projectId"), ctx.path("defectId"), ctx.json_body(), ctx.actor
    )
    return ok({"task": task, "created": created}, status=201 if created else 200)


def retest_route(ctx):
    from . import tasks

    task = tasks.get_task(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"))
    return ok(retest_recommendation(ctx.account_id, ctx.path("projectId"), task))


def request_retest_route(ctx):
    ctx.require_active()
    return ok(request_retest(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.json_body(), ctx.actor))


ROUTES = {
    "POST /v1/qa/projects/{projectId}/defects/{defectId}/corrective-task": corrective_route,
    "GET /v1/projects/{projectId}/tasks/{taskId}/retest": retest_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/request-retest": request_retest_route,
}

__all__ = ["ROUTES", "build_task_payload", "create_corrective_task", "request_retest", "retest_recommendation"]
