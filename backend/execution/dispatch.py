"""Deterministic dispatch of approved jobs to hosts, and the dispatch preview.

A dispatched job carries ``host_id`` and sits in that host's queue (``ACCT#<a>#JOBQ#<host_id>`` on gsi1) until
the host claims it. Host choice is deterministic (no AI scheduling):

1. only hosts with no blocking reason (``eligibility.host_reasons`` incl. online status) are eligible;
2. the agent profile's bound host first, then most free slots, then fewest queued jobs, then ``host_id``.

Dispatch also requires the job-level rules (account, project, agent, approval) and that the task's gating
dependencies are satisfied (``work.dependencies.unsatisfied``). Claim re-checks everything again.

WIP limits (``work.wip``, v0.5.1): a host at its active-job limit is not eligible (reason in its candidate
entry); an agent profile or capability group at its limit is a job-level reason. Dispatch answers
``409 wip_limit_reached`` naming the limit and the current count; the count items are updated in the same
transaction as the dispatch, so concurrent dispatches cannot exceed a limit. A user may override a WIP limit
(``wip_override: true`` + ``wip_override_reason``) only where the project's work settings allow it.
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.conditions import Key

from qa.common import Issues, body_object
from shared import db
from shared.errors import ApiError, conflict
from shared.responses import ok
from work import wip as work_wip

from . import bridge, budgets, eligibility, jobs, jobstore, keys, profiles
from .clock import now_iso
from .common import is_id
from .jobstore import SLOT_HOST, Update

DISPATCHABLE = frozenset({"queued", "scheduled"})


def _queued_count(account_id: str, host_id: str) -> int:
    resp = db.platform_table().query(
        IndexName="gsi1",
        KeyConditionExpression=Key("gsi1pk").eq(keys.job_queue_gsi(account_id, host_id)),
        Select="COUNT",
        Limit=100,
    )
    return int(resp.get("Count", 0))


def job_level_reasons(
    account_id: str, job: dict[str, Any], settings: dict[str, Any], *, include_budget: bool = True
) -> list[str]:
    """Job-level dispatch reasons, account gates (remote execution disabled, emergency stop) first.

    ``include_budget=False``: without the budget reasons, which ``dispatch_item`` checks after the WIP limits."""
    policy = bridge.get_project_policy(account_id, job["project_id"])
    agent = profiles.find_agent_profile(account_id, job.get("agent_profile_id"))
    execution = profiles.find_execution_profile(account_id, job.get("execution_profile_id"))
    needs = eligibility.requires_approval(settings, policy, agent) or bool(job.get("requires_approval", True))
    reasons = [
        *eligibility.account_reasons(settings),
        *eligibility.project_reasons(policy, job),
        *eligibility.agent_reasons(agent, execution, job),
        *eligibility.approval_reasons(job, needs),
        *(budgets.job_reasons(account_id, job) if include_budget else []),  # v0.5.1: hard-limit policy, budgets
    ]
    if job.get("status") not in DISPATCHABLE:
        reasons.insert(0, f"The job is {str(job.get('status')).replace('_', ' ')}, not queued.")
    return reasons


def candidates(account_id: str, job: dict[str, Any], settings: dict[str, Any]) -> list[dict[str, Any]]:
    agent = profiles.find_agent_profile(account_id, job.get("agent_profile_id"))
    out = []
    wip_cache: dict[str, Any] = {}
    for host in bridge.list_hosts(account_id):
        status = bridge.host_status(host, settings)
        reasons = eligibility.host_reasons(host, job, agent, status=status)
        wip_reason = work_wip.host_block(account_id, job, host["host_id"], wip_cache)
        if wip_reason:
            reasons.append(wip_reason)
        used = len(jobstore.slot_jobs(account_id, SLOT_HOST, host["host_id"]))
        maximum = bridge.host_max_concurrent(host)
        out.append(
            {
                "host_id": host["host_id"],
                "display_name": host.get("display_name") or host.get("hostname") or host["host_id"],
                "status": status,
                "eligible": not reasons,
                "reasons": reasons,
                "available_slots": max(0, maximum - used),
                "max_concurrent": maximum,
                "queued_jobs": _queued_count(account_id, host["host_id"]) if not reasons else None,
                "preferred": bool(agent and agent.get("host_id") == host["host_id"]),
                "wip_limited": bool(wip_reason),
            }
        )
    out.sort(
        key=lambda c: (
            not c["eligible"],
            not c["preferred"],
            -c["available_slots"],
            c["queued_jobs"] if c["queued_jobs"] is not None else 10**6,
            c["host_id"],
        )
    )
    return out


def preview(account_id: str, job_id: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id)
    settings = bridge.get_settings(account_id)
    job_reasons = job_level_reasons(account_id, job, settings)
    blocked = bridge.unsatisfied_dependencies(account_id, job["project_id"], job["task_id"])
    if blocked:
        job_reasons.append(f"{len(blocked)} prerequisite task(s) are not complete.")
    work_policy = work_wip.project_policy(account_id, job["project_id"])
    wip_violations = work_wip.job_level_block(account_id, job, work_policy)
    job_reasons.extend(v["message"] for v in wip_violations)
    items = candidates(account_id, job, settings)
    for item in items:
        if job_reasons:
            item["reasons"] = [*job_reasons, *item["reasons"]]
            item["eligible"] = False
    selected = next((c["host_id"] for c in items if c["eligible"]), None)
    return {
        "items": items,
        "job_reasons": job_reasons,
        "dependencies": blocked,
        "selected_host_id": selected,
        "wip": {
            "violations": wip_violations,
            "hosts_at_limit": [c["host_id"] for c in items if c.get("wip_limited")],
            "override_possible": bool(work_policy.get("allow_wip_override")),
        },
    }


def dispatch_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("host_id", "wip_override", "wip_override_reason"):
            issues.add(str(key)[:64], "unknown field")
    host_id = payload.get("host_id")
    if host_id is not None and not is_id("host", host_id):
        issues.add("host_id", "host not found")
    override = payload.get("wip_override", False)
    if not isinstance(override, bool):
        issues.add("wip_override", "must be a boolean")
    reason = payload.get("wip_override_reason")
    if reason is not None and (not isinstance(reason, str) or len(reason) > 2000):
        issues.add("wip_override_reason", "must be text of at most 2000 characters")
    issues.raise_if_any()
    job = jobstore.get_job(account_id, job_id, consistent=True)
    return jobs.public_job(
        dispatch_item(
            account_id,
            job,
            actor,
            host_id=host_id,
            wip_override=override is True,
            wip_override_reason=(reason or "").strip() or None,
            by_user=True,
        )
    )


def dispatch_item(
    account_id: str,
    job: dict[str, Any],
    actor: str,
    *,
    host_id: str | None = None,
    wip_override: bool = False,
    wip_override_reason: str | None = None,
    by_user: bool = False,
) -> dict[str, Any]:
    settings = bridge.get_settings(account_id)
    if job.get("status") not in DISPATCHABLE:
        raise conflict(
            f"A job that is {str(job.get('status')).replace('_', ' ')} cannot be dispatched.", "invalid_transition"
        )
    # Order of checks (v0.5.1): account gates (remote execution disabled, emergency stop) and the other job-level
    # rules, dependencies, host choice, then WIP limits, then budgets. Dispatch reserves nothing itself: the budget
    # reservation is part of the claim transaction, so a WIP rejection can never leave a reservation behind.
    gates = eligibility.account_reasons(settings)
    if gates:
        raise ApiError(409, "not_dispatchable", "The job cannot be dispatched.", [{"reason": r} for r in gates])
    reasons = job_level_reasons(account_id, job, settings, include_budget=False)
    if reasons:
        raise ApiError(409, "not_dispatchable", "The job cannot be dispatched.", [{"reason": r} for r in reasons])
    blocked = bridge.unsatisfied_dependencies(account_id, job["project_id"], job["task_id"])
    if blocked:
        details = [
            {"task_id": b.get("task_id"), "key": b.get("key"), "status": b.get("status")}
            for b in blocked[:20]
            if isinstance(b, dict)
        ]
        raise ApiError(409, "dependencies_incomplete", "Prerequisite tasks are not complete.", details)
    options = candidates(account_id, job, settings)

    def only_wip(c: dict[str, Any]) -> bool:  # ineligible solely because of its WIP limit
        return not c["eligible"] and c.get("wip_limited") and len(c["reasons"]) == 1

    if host_id:
        chosen = next((c for c in options if c["host_id"] == host_id), None)
        if chosen is None:
            raise ApiError(404, "not_found", "Host not found.")
        if not chosen["eligible"] and not only_wip(chosen):
            raise ApiError(
                409, "host_not_eligible", "The host cannot run this job.", [{"reason": r} for r in chosen["reasons"]]
            )
    else:
        chosen = next((c for c in options if c["eligible"]), None) or next((c for c in options if only_wip(c)), None)
        if chosen is None:
            raise conflict("No eligible host is available for this job.", "no_eligible_host")
    work_policy = work_wip.project_policy(account_id, job["project_id"])

    def plan() -> work_wip.Guard:
        return work_wip.plan_dispatch(
            account_id,
            job,
            chosen["host_id"],
            policy=work_policy,
            override=wip_override,
            reason=wip_override_reason,
            actor_is_user=by_user,
        )

    guard = plan()
    budget_reasons = budgets.job_reasons(account_id, job)
    if budget_reasons:
        raise ApiError(
            409, "not_dispatchable", "The job cannot be dispatched.", [{"reason": r} for r in budget_reasons]
        )
    at = now_iso()
    # check_version: two dispatchers choosing different hosts at once must not both succeed (lost update).
    upd = Update(account_id, job, check_version=True)
    not_before = job.get("scheduled_at") if job.get("status") == "scheduled" else (job.get("queued_at") or at)
    upd.set(
        host_id=chosen["host_id"],
        dispatched_at=at,
        dispatched_by=str(actor)[:200],
        updated_at=at,
        **jobstore.queue_keys(account_id, job, chosen["host_id"], not_before),
    )
    try:
        updated = jobs.transition(
            account_id,
            job,
            job["status"],
            actor,
            reason=f"dispatched to host {chosen['display_name']}",
            update=upd,
            extra=guard.items or None,
        )
    except ApiError as exc:
        if exc.status == 409 and guard.items:
            plan()  # a concurrent dispatch took the last slot: answer wip_limit_reached with the fresh count
        raise
    work_wip.record_dispatch_override(account_id, job, guard, actor=actor, reason=wip_override_reason)
    return updated


# ---------------------------------------------------------------- routes


def dispatch_route(ctx):
    ctx.require_active()
    return ok(dispatch_job(ctx.account_id, ctx.path("jobId"), ctx.json_body(), ctx.actor))


def preview_route(ctx):
    return ok(preview(ctx.account_id, ctx.path("jobId")))


ROUTES: dict = {
    "POST /v1/jobs/{jobId}/dispatch": dispatch_route,
    "GET /v1/jobs/{jobId}/dispatch-preview": preview_route,
}
