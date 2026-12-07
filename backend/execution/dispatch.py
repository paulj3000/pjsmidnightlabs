"""Deterministic dispatch of approved jobs to hosts, and the dispatch preview.

A dispatched job carries ``host_id`` and sits in that host's queue (``ACCT#<a>#JOBQ#<host_id>`` on gsi1) until
the host claims it. Host choice is deterministic (no AI scheduling):

1. only hosts with no blocking reason (``eligibility.host_reasons`` incl. online status) are eligible;
2. the agent profile's bound host first, then most free slots, then fewest queued jobs, then ``host_id``.

Dispatch also requires the job-level rules (account, project, agent, approval) and that the task's gating
dependencies are satisfied (``work.dependencies.unsatisfied``). Claim re-checks everything again.
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.conditions import Key

from qa.common import Issues, body_object
from shared import db
from shared.errors import ApiError, conflict
from shared.responses import ok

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


def job_level_reasons(account_id: str, job: dict[str, Any], settings: dict[str, Any]) -> list[str]:
    policy = bridge.get_project_policy(account_id, job["project_id"])
    agent = profiles.find_agent_profile(account_id, job.get("agent_profile_id"))
    execution = profiles.find_execution_profile(account_id, job.get("execution_profile_id"))
    needs = eligibility.requires_approval(settings, policy, agent) or bool(job.get("requires_approval", True))
    reasons = [
        *eligibility.account_reasons(settings),
        *eligibility.project_reasons(policy, job),
        *eligibility.agent_reasons(agent, execution, job),
        *eligibility.approval_reasons(job, needs),
        *budgets.job_reasons(account_id, job),  # v0.5.1: hard-limit policy and exhausted budgets
    ]
    if job.get("status") not in DISPATCHABLE:
        reasons.insert(0, f"The job is {str(job.get('status')).replace('_', ' ')}, not queued.")
    return reasons


def candidates(account_id: str, job: dict[str, Any], settings: dict[str, Any]) -> list[dict[str, Any]]:
    agent = profiles.find_agent_profile(account_id, job.get("agent_profile_id"))
    out = []
    for host in bridge.list_hosts(account_id):
        status = bridge.host_status(host, settings)
        reasons = eligibility.host_reasons(host, job, agent, status=status)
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
    }


def dispatch_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key != "host_id":
            issues.add(str(key)[:64], "unknown field")
    host_id = payload.get("host_id")
    if host_id is not None and not is_id("host", host_id):
        issues.add("host_id", "host not found")
    issues.raise_if_any()
    job = jobstore.get_job(account_id, job_id, consistent=True)
    return jobs.public_job(dispatch_item(account_id, job, actor, host_id=host_id))


def dispatch_item(account_id: str, job: dict[str, Any], actor: str, *, host_id: str | None = None) -> dict[str, Any]:
    settings = bridge.get_settings(account_id)
    if job.get("status") not in DISPATCHABLE:
        raise conflict(
            f"A job that is {str(job.get('status')).replace('_', ' ')} cannot be dispatched.", "invalid_transition"
        )
    reasons = job_level_reasons(account_id, job, settings)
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
    if host_id:
        chosen = next((c for c in options if c["host_id"] == host_id), None)
        if chosen is None:
            raise ApiError(404, "not_found", "Host not found.")
        if not chosen["eligible"]:
            raise ApiError(
                409, "host_not_eligible", "The host cannot run this job.", [{"reason": r} for r in chosen["reasons"]]
            )
    else:
        chosen = next((c for c in options if c["eligible"]), None)
        if chosen is None:
            raise conflict("No eligible host is available for this job.", "no_eligible_host")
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
    return jobs.transition(
        account_id,
        job,
        job["status"],
        actor,
        reason=f"dispatched to host {chosen['display_name']}",
        update=upd,
    )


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
