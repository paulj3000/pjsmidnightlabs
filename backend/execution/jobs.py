"""Execution jobs: creation from a task, editing, approval, scheduling, cancellation, retry and reconciliation.

A job runs one task with one configured agent. Its lifecycle (``common.JOB_TRANSITIONS``) is separate from the
task's: a completed job never completes or verifies the task (see ``record_completion_effects``).

Approval binds to ``prompt_hash`` (SHA-256 over the prompt and everything that changes what would run). Editing
any of those fields re-hashes; an approved job whose hash changes goes back to ``awaiting_approval`` (unless the
account disabled ``reapprove_on_prompt_change``, in which case the carry-over is recorded in the history).

Bounded reads only: list/overview load at most ``MAX_JOBS_LOADED`` jobs of the caller's account partition.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from activity.service import record_activity, record_audit
from qa.common import (
    BRANCH_RE,
    Issues,
    body_object,
    choice,
    expected_version,
    load_all,
    require_project,
    text,
)
from qa.settings import plain
from shared.errors import ApiError, conflict, validation_error
from shared.ids import ulid
from shared.logs import get_logger, log
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import iso, parse_iso

from . import bridge, budgets, jobstore, keys, profiles, prompts
from .clock import now, now_iso
from .common import (
    JOB_STATUSES,
    JOB_TRANSITIONS,
    LEASED_STATUSES,
    PRE_EXECUTION_STATUSES,
    PRIORITY_RANK,
    RECONCILE_RESOLUTIONS,
    RETRYABLE_STATUSES,
    TERMINAL_STATUSES,
    derived_model_provider,
    new_id,
    runtime_for,
)
from .eligibility import requires_approval
from .jobstore import SLOT_HOST, Update

logger = get_logger("execution.jobs")
MAX_JOBS_LOADED = 5000
MAX_PROMPT = 50000
HEARTBEAT_GRACE_SECONDS = 120
EDITABLE_STATUSES = frozenset({"draft", "awaiting_approval", "queued", "scheduled"})
CANCEL_ATTEMPTS = 4
WAITING_STATUSES = frozenset({"awaiting_approval", "queued", "scheduled"})
CREATE_FIELDS = {
    "agent_profile_id",
    "template_id",
    "prompt",
    "base_branch",
    "target_branch",
    "scheduled_at",
    "repository",
    "priority",
}
PATCH_FIELDS = {"prompt", "base_branch", "target_branch", "scheduled_at", "priority", "repository", "expected_version"}
NOTIFY = {
    "awaiting_approval": ("job.awaiting_approval", "warning"),
    "running": ("job.started", "info"),
    "completed": ("job.completed", "info"),
    "failed": ("job.failed", "error"),
    "timed_out": ("job.failed", "error"),
    "recovery_required": ("job.recovery_required", "critical"),
}
ACTIVITY_SEVERITY = {
    "completed": "success",
    "failed": "error",
    "timed_out": "error",
    "recovery_required": "error",
    "interrupted": "warning",
    "expired": "warning",
    "cancelled": "info",
}


# ---------------------------------------------------------------- presentation


def public_job(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        "job_id": item["job_id"],
        "project_id": item.get("project_id"),
        "task_id": item.get("task_id"),
        "task_key": item.get("task_key"),
        "task_title": item.get("task_title"),
        "agent_profile_id": item.get("agent_profile_id"),
        "host_id": item.get("host_id"),
        "provider": item.get("provider"),
        "runtime": runtime_for(item.get("provider")),
        "model": (item.get("parameters") or {}).get("model"),
        "model_provider": derived_model_provider(item.get("provider"), (item.get("parameters") or {}).get("model")),
        "simulated": item.get("provider") == "simulated",
        "execution_profile_id": item.get("execution_profile_id"),
        "command_template": item.get("command_template"),
        "parameters": plain(dict(item.get("parameters") or {})),
        "repository": item.get("repository"),
        "base_branch": item.get("base_branch"),
        "target_branch": item.get("target_branch"),
        "working_directory_ref": item.get("working_directory_ref"),
        "prompt": item.get("prompt"),
        "prompt_hash": item.get("prompt_hash"),
        "template_id": item.get("template_id"),
        "template_version": plain(item.get("template_version")),
        "acceptance_criteria": list(item.get("acceptance_criteria") or []),
        "limits": plain(dict(item.get("limits") or {})),
        "env_allowlist": list(item.get("env_allowlist") or []),
        "priority": item.get("priority", "medium"),
        "scheduled_at": item.get("scheduled_at"),
        "status": item.get("status"),
        "stage": item.get("stage"),
        "attempt": int(item.get("attempt", 0)),
        "fence": int(item.get("fence", 0)),
        "lease_expires_at": item.get("lease_expires_at"),
        "requires_approval": bool(item.get("requires_approval", True)),
        "approved": bool(item.get("approved_prompt_hash"))
        and item.get("approved_prompt_hash") == item.get("prompt_hash")
        and item.get("approved_execution_hash") == item.get("execution_hash"),
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
        "updated_at": item.get("updated_at"),
        "submitted_at": item.get("submitted_at"),
        "approved_at": item.get("approved_at"),
        "approved_by": item.get("approved_by"),
        "dispatched_at": item.get("dispatched_at"),
        "claimed_at": item.get("claimed_at"),
        "started_at": item.get("started_at"),
        "finished_at": item.get("finished_at"),
        "deadline_at": item.get("deadline_at"),
        "result": plain(item.get("result")) if item.get("result") else None,
        "error": plain(item.get("error")) if item.get("error") else None,
        "cancel_requested": bool(item.get("cancel_requested", False)),
        "version": int(item.get("version", 1)),
    }
    return out


def _transition_allowed(current: str, to: str) -> bool:
    return to in JOB_TRANSITIONS.get(current, frozenset())


def _invalid(current: str, action: str) -> Exception:
    return conflict(f"A job that is {current.replace('_', ' ')} cannot be {action}.", "invalid_transition")


# ---------------------------------------------------------------- side effects


def after_transition(
    account_id: str, job: dict[str, Any], from_status: str | None, to_status: str, actor: str, reason: str | None
) -> None:
    """Activity event + stored notification for a job transition. Never raises."""
    try:
        title_key = job.get("task_key") or job.get("task_id")
        record_activity(
            account_id,
            type=f"job.{to_status}",
            title=f"Job for {title_key} is {to_status.replace('_', ' ')}",
            severity=ACTIVITY_SEVERITY.get(to_status, "info"),
            summary=reason,
            project_ids=[job.get("project_id")] if job.get("project_id") else None,
            actor=actor,
            details={
                "job_id": job["job_id"],
                "task_id": job.get("task_id"),
                "from": from_status,
                "to": to_status,
                "attempt": int(job.get("attempt", 0)),
                "host_id": job.get("host_id"),
                "agent_profile_id": job.get("agent_profile_id"),
            },
        )
    except Exception as exc:
        log(logger, logging.WARNING, "job activity not recorded", job_id=job.get("job_id"), error=type(exc).__name__)
    budgets.on_transition(account_id, job, from_status, to_status)  # v0.5.1: reserve events / settle (fail-safe)
    kind = NOTIFY.get(to_status)
    if reason and reason.startswith("lease expired") and to_status in ("queued", "failed"):
        kind = ("agent.heartbeat_lost", "warning")
    if kind:
        bridge.notify(
            account_id,
            type=kind[0],
            severity=kind[1],
            title=f"Job for {job.get('task_key') or job.get('task_id')}: {to_status.replace('_', ' ')}",
            project_id=job.get("project_id"),
            link=f"/orchestrator/jobs/{job['job_id']}",
            dedupe_key=f"{kind[0]}:{job['job_id']}:{int(job.get('attempt', 0))}:{to_status}",
            details={"job_id": job["job_id"], "reason": reason},
        )


def transition(
    account_id: str,
    job: dict[str, Any],
    to_status: str,
    actor: str,
    *,
    reason: str | None = None,
    update: Update | None = None,
    extra: list[dict[str, Any]] | None = None,
    message: str | None = None,
) -> dict[str, Any]:
    """Apply a status change (job update + history [+ slot release] in one transaction)."""
    from_status = job.get("status")
    upd = update or Update(account_id, job)
    upd.set(status=to_status, updated_at=now_iso())
    items = [upd.transact()]
    items.append(
        jobstore.put_item(
            jobstore.history_item(
                account_id,
                job["job_id"],
                from_status=from_status,
                to_status=to_status,
                actor=actor,
                reason=reason,
                attempt=int(job.get("attempt", 0)) or None,
            )
        )
    )
    if from_status in LEASED_STATUSES and to_status not in LEASED_STATUSES:
        items.extend(jobstore.release_slots(account_id, job))
    items.extend(extra or [])
    jobstore.transact(items, message=message)
    updated = jobstore.get_job(account_id, job["job_id"], consistent=True)
    if to_status != from_status:
        after_transition(account_id, updated, from_status, to_status, actor, reason)
        if to_status in WAITING_STATUSES and updated.get("deadline_at"):
            jobstore.put_deadline(account_id, job["job_id"], updated["deadline_at"])
    return updated


def _queue_update(account_id: str, job: dict[str, Any], upd: Update, *, host_id: str | None = None) -> str:
    """Sets the waiting status (queued/scheduled) and the matching queue keys. Returns the status."""
    scheduled_at = job.get("scheduled_at")
    at = now_iso()
    status = "scheduled" if scheduled_at and scheduled_at > at else "queued"
    host = host_id if host_id is not None else job.get("host_id")
    upd.set(**jobstore.queue_keys(account_id, job, host, scheduled_at if status == "scheduled" else at))
    upd.set(deadline_at=iso(now() + timedelta(seconds=jobstore.WAIT_DEADLINE_SECONDS)), queued_at=at)
    return status


# ---------------------------------------------------------------- creation


def _scheduled(payload: dict, issues: Issues) -> str | None:
    value = payload.get("scheduled_at")
    if value in (None, ""):
        return None
    try:
        at = parse_iso(value)
    except (TypeError, ValueError):
        issues.add("scheduled_at", "must be an ISO-8601 timestamp")
        return None
    if at > now() + timedelta(days=90):
        issues.add("scheduled_at", "must be within 90 days")
        return None
    return iso(at)


def _branch(payload: dict, name: str, issues: Issues) -> str | None:
    value = payload.get(name)
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not BRANCH_RE.match(value.strip()) or value.strip().startswith("-"):
        issues.add(name, "must be a valid branch name")
        return None
    return value.strip()


def _task_branch(task: dict[str, Any]) -> str:
    key = str(task.get("key") or task.get("task_id") or "task").lower()
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in key).strip("-") or "task"
    return f"pml/{safe}"


def _parameters(execution: dict[str, Any], agent: dict[str, Any]) -> dict[str, Any]:
    params = plain(dict(execution.get("parameters") or {}))
    allowed = profiles.PARAMETER_SCHEMAS.get(execution.get("command_template") or "", frozenset())
    if agent.get("model") and "model" in allowed and not params.get("model"):
        params["model"] = agent["model"]
    return params


def create_job(account_id: str, project_id: str, task_id: str, payload: Any, actor: str) -> dict[str, Any]:
    project = require_project(account_id, project_id)
    task = bridge.get_task(account_id, project_id, task_id)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in CREATE_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    agent_id = payload.get("agent_profile_id")
    agent = profiles.find_agent_profile(account_id, agent_id) if isinstance(agent_id, str) else None
    if agent is None:
        issues.add("agent_profile_id", "agent profile not found")
    template_id = payload.get("template_id")
    template = None
    if template_id is not None:
        try:
            template = prompts.get_template(account_id, template_id) if prompts.is_template_id(template_id) else None
        except ApiError:
            template = None
        if template is None:
            issues.add("template_id", "prompt template not found")
    prompt = text(payload, "prompt", MAX_PROMPT, issues, multiline=True)
    base_branch = _branch(payload, "base_branch", issues)
    target_branch = _branch(payload, "target_branch", issues)
    scheduled_at = _scheduled(payload, issues)
    priority = choice(payload, "priority", tuple(PRIORITY_RANK), issues)
    repository = payload.get("repository")
    if repository is not None and not profiles.is_repository(repository):
        issues.add("repository", "must be a repository full name (owner/repo)")
    issues.raise_if_any()
    execution = profiles.find_execution_profile(account_id, agent.get("execution_profile_id"))
    if execution is None:
        raise conflict("The agent profile has no execution profile.", "agent_profile_incomplete")
    if execution.get("provider") != agent.get("provider"):
        raise conflict("The agent profile's execution profile uses another provider.", "agent_profile_incomplete")
    repo_choices = list(agent.get("repositories") or [])
    repository = repository or task.get("repository") or (repo_choices[0] if len(repo_choices) == 1 else None)
    if not profiles.is_repository(repository):
        raise validation_error([{"field": "repository", "issue": "required: the task has no repository"}])
    strategy = agent.get("branch_strategy", "task_branch")
    if target_branch is None and strategy == "task_branch":
        target_branch = task.get("target_branch") or _task_branch(task)
    elif target_branch is None and strategy == "existing_branch":
        target_branch = task.get("target_branch")
    template_version = None
    if prompt is None:
        template = template or prompts.default_template_for(task)
        template_id = template["template_id"]
        template_version = int(template.get("version", 1))
        variables = prompts.build_variables(
            account_id,
            project,
            task,
            agent_profile=agent,
            repository=repository,
            base_branch=base_branch,
            target_branch=target_branch,
        )
        prompt, _missing = prompts.render(template["body"], variables)
        prompt = prompt[:MAX_PROMPT]
    limits = {
        "max_duration_seconds": min(
            int(agent.get("max_duration_seconds", profiles.DEFAULT_DURATION_SECONDS)),
            int(execution.get("max_duration_seconds", profiles.DEFAULT_DURATION_SECONDS)),
        ),
        "max_output_bytes": int(execution.get("max_output_bytes", profiles.DEFAULT_OUTPUT_BYTES)),
    }
    limits.update(budgets.job_limit_fields(agent, execution))  # v0.5.1: max_cost_usd / max_tokens
    env = sorted(set(execution.get("env_allowlist") or []) | set(agent.get("env_refs") or []))
    job_id = new_id("job")
    at = now_iso()
    task_priority = task.get("priority") if task.get("priority") in PRIORITY_RANK else "medium"
    job: dict[str, Any] = {
        "pk": jobstore.job_pk(account_id),
        "sk": jobstore.job_sk(job_id),
        "account_id": account_id,
        "job_id": job_id,
        "project_id": project_id,
        "task_id": task.get("task_id", task_id),
        "task_key": task.get("key"),
        "task_title": str(task.get("title") or "")[:300] or None,
        "agent_profile_id": agent["agent_profile_id"],
        "provider": agent["provider"],
        "execution_profile_id": execution["execution_profile_id"],
        "command_template": execution["command_template"],
        "parameters": _parameters(execution, agent),
        "env_allowlist": env,
        "repository": repository,
        "base_branch": base_branch,
        "target_branch": target_branch if strategy != "no_branch" or payload.get("target_branch") else None,
        "working_directory_ref": repository,
        "prompt": prompt,
        "template_id": template_id,
        "template_version": template_version,
        "acceptance_criteria": prompts.acceptance_criteria_list(task),
        "limits": limits,
        "priority": priority or task_priority,
        "scheduled_at": scheduled_at,
        "status": "draft",
        "attempt": 0,
        "retry_base": 0,
        "fence": 0,
        "cancel_requested": False,
        "version": 1,
        "created_at": at,
        "updated_at": at,
        "created_by": actor[:200],
    }
    job = {k: v for k, v in job.items() if v is not None}
    job.update(jobstore.hashes(job))
    jobstore.transact(
        [
            jobstore.put_item(job),
            jobstore.put_item(
                jobstore.history_item(account_id, job_id, from_status=None, to_status="draft", actor=actor)
            ),
        ]
    )
    record_audit(
        account_id,
        actor,
        "execution.job_created",
        "job",
        job_id,
        {"project_id": project_id, "task_id": job["task_id"], "agent_profile_id": job["agent_profile_id"]},
    )
    after_transition(account_id, job, None, "draft", actor, None)
    bridge.record_task_branch(
        account_id,
        project_id,
        job["task_id"],
        actor,
        repository=job.get("repository"),
        branch=job.get("target_branch"),
        job_id=job_id,
        base_branch=job.get("base_branch"),
    )
    return public_job(job)


# ---------------------------------------------------------------- editing


def update_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in PATCH_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    changes: dict[str, Any] = {}
    if "prompt" in payload:
        changes["prompt"] = text(payload, "prompt", MAX_PROMPT, issues, required=True, multiline=True)
    if "base_branch" in payload:
        changes["base_branch"] = _branch(payload, "base_branch", issues)
    if "target_branch" in payload:
        changes["target_branch"] = _branch(payload, "target_branch", issues)
    if "scheduled_at" in payload:
        changes["scheduled_at"] = _scheduled(payload, issues)
    if "priority" in payload:
        changes["priority"] = choice(payload, "priority", tuple(PRIORITY_RANK), issues, required=True)
    if "repository" in payload:
        if not profiles.is_repository(payload.get("repository")):
            issues.add("repository", "must be a repository full name (owner/repo)")
        else:
            changes["repository"] = payload["repository"]
            changes["working_directory_ref"] = payload["repository"]
    expected = expected_version(payload, issues)
    issues.raise_if_any()
    if expected is not None and expected != int(job.get("version", 1)):
        raise conflict("The job was changed by someone else. Reload and try again.", "version_conflict")
    status = job.get("status")
    if status not in EDITABLE_STATUSES:
        raise _invalid(status, "edited")
    changes = {k: v for k, v in changes.items() if plain(job.get(k)) != v}
    if not changes:
        return public_job(job)
    candidate = {**job, **changes}
    new_hashes = jobstore.hashes(candidate)
    # check_version: the hashes are computed from this snapshot; a concurrent edit of another field must make this
    # write lose instead of storing hashes of a prompt/execution that is no longer what is stored.
    upd = Update(account_id, job, check_version=True)
    if expected is not None:
        upd.condition("version = :ev", ev=expected)
    upd.set(**{k: v for k, v in changes.items()}, **new_hashes, updated_at=now_iso(), updated_by=actor[:200])
    if "prompt" in changes:
        upd.remove("template_id", "template_version")
    reason = None
    to_status = status
    approved = job.get("approved_prompt_hash")
    changed = any(new_hashes[k] != job.get(k) for k in new_hashes)
    if approved and changed:
        settings = bridge.get_settings(account_id)
        if settings.get("reapprove_on_prompt_change", True):
            upd.remove("approved_prompt_hash", "approved_execution_hash", "approved_at", "approved_by")
            reason = "approval invalidated: the prompt or execution details changed"
            if status in ("queued", "scheduled") and job.get("requires_approval", True):
                to_status = "awaiting_approval"
                upd.remove("gsi1pk", "gsi1sk", "host_id")
        else:
            upd.set(
                approved_prompt_hash=new_hashes["prompt_hash"], approved_execution_hash=new_hashes["execution_hash"]
            )
            reason = "approval carried over to the changed prompt (reapprove_on_prompt_change is off)"
    if (
        to_status == status
        and status in ("queued", "scheduled")
        and ("scheduled_at" in changes or "priority" in changes)
    ):
        to_status = _queue_update(account_id, candidate, upd)
    if to_status != status or reason:
        updated = transition(account_id, job, to_status, actor, reason=reason, update=upd)
    else:
        updated = upd.apply()
        jobstore.put_history(account_id, job_id, from_status=status, to_status=status, actor=actor, reason="edited")
    record_audit(account_id, actor, "execution.job_updated", "job", job_id, {"fields": sorted(changes)})
    return public_job(updated)


# ---------------------------------------------------------------- lifecycle


def _policy_bundle(account_id: str, job: dict[str, Any]) -> tuple[dict, dict, dict | None]:
    settings = bridge.get_settings(account_id)
    policy = bridge.get_project_policy(account_id, job["project_id"])
    agent = profiles.find_agent_profile(account_id, job.get("agent_profile_id"))
    return settings, policy, agent


def submit_job(account_id: str, job_id: str, actor: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id, consistent=True)
    if job.get("status") != "draft":
        raise _invalid(job.get("status"), "submitted")
    settings, policy, agent = _policy_bundle(account_id, job)
    budgets.check_submit(account_id, job)  # v0.5.1: 409 when a required hard cost limit cannot be enforced
    needs = requires_approval(settings, policy, agent)
    upd = Update(account_id, job).set(submitted_at=now_iso(), requires_approval=needs)
    if needs:
        upd.set(deadline_at=iso(now() + timedelta(seconds=jobstore.WAIT_DEADLINE_SECONDS)))
        to_status = "awaiting_approval"
    else:
        to_status = _queue_update(account_id, job, upd)
    return public_job(transition(account_id, job, to_status, actor, update=upd))


def approve_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("prompt_hash", "note", "expected_version"):
            issues.add(str(key)[:64], "unknown field")
    given = jobstore.normalise_hash(payload.get("prompt_hash"))
    if given is None:
        issues.add("prompt_hash", "required: the SHA-256 prompt hash that was reviewed")
    expected = payload.get("expected_version")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int) or expected < 1):
        issues.add("expected_version", "must be a positive integer")
    note = text(payload, "note", 2000, issues, multiline=True)
    issues.raise_if_any()
    if job.get("status") != "awaiting_approval":
        raise _invalid(job.get("status"), "approved")
    current = jobstore.hashes(job)
    if (
        given != job.get("prompt_hash")
        or given != current["prompt_hash"]
        or current["execution_hash"] != job.get("execution_hash")
        or (expected is not None and int(job.get("version", 0)) != expected)
    ):
        raise conflict("The prompt changed since it was reviewed. Review it again.", "prompt_changed")
    upd = Update(account_id, job).set(
        approved_prompt_hash=current["prompt_hash"],
        approved_execution_hash=current["execution_hash"],
        approved_at=now_iso(),
        approved_by=actor[:200],
        requires_approval=True,
    )
    # Bind the write to exactly what was reviewed: a concurrent edit makes this a conflict, not a silent approval.
    upd.condition("prompt_hash = :aph AND execution_hash = :aeh", aph=given, aeh=current["execution_hash"])
    current = current["prompt_hash"]
    to_status = _queue_update(account_id, job, upd)
    approval = {
        "pk": jobstore.job_pk(account_id),
        "sk": f"{keys.APPROVAL}{job_id}#{ulid()}",
        "account_id": account_id,
        "job_id": job_id,
        "approval_id": new_id("approval"),
        "decision": "approved",
        "by": actor[:200],
        "at": now_iso(),
        "prompt_hash": current,
        "note": note,
    }
    updated = transition(
        account_id,
        job,
        to_status,
        actor,
        reason="approved",
        update=upd,
        extra=[jobstore.put_item({k: v for k, v in approval.items() if v is not None})],
        message="The job changed while it was being approved. Review it again.",
    )
    record_audit(account_id, actor, "execution.job_approved", "job", job_id, {"prompt_hash": current})
    return public_job(updated)


def reject_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key != "reason":
            issues.add(str(key)[:64], "unknown field")
    reason = text(payload, "reason", 2000, issues, multiline=True)
    issues.raise_if_any()
    if job.get("status") != "awaiting_approval":
        raise _invalid(job.get("status"), "rejected")
    approval = {
        "pk": jobstore.job_pk(account_id),
        "sk": f"{keys.APPROVAL}{job_id}#{ulid()}",
        "account_id": account_id,
        "job_id": job_id,
        "approval_id": new_id("approval"),
        "decision": "rejected",
        "by": actor[:200],
        "at": now_iso(),
        "prompt_hash": job.get("prompt_hash"),
        "note": reason,
    }
    upd = Update(account_id, job).remove(
        "approved_prompt_hash", "approved_execution_hash", "approved_at", "approved_by", "deadline_at"
    )
    updated = transition(
        account_id,
        job,
        "draft",
        actor,
        reason=reason or "rejected",
        update=upd,
        extra=[jobstore.put_item({k: v for k, v in approval.items() if v is not None})],
    )
    record_audit(account_id, actor, "execution.job_rejected", "job", job_id, {"reason": reason})
    return public_job(updated)


def cancel_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key != "reason":
            issues.add(str(key)[:64], "unknown field")
    reason = text(payload, "reason", 2000, issues, multiline=True)
    issues.raise_if_any()
    # A lease renewal can move the job (claimed → starting → running) between our read and write; that must not
    # turn a user's cancel into a 409. Re-read and retry; a job that finished meanwhile is refused cleanly below.
    for remaining in range(CANCEL_ATTEMPTS - 1, -1, -1):
        job = jobstore.get_job(account_id, job_id, consistent=True)
        status = job.get("status")
        if status == "cancelling":
            return public_job(job)
        if status == "recovery_required":
            raise conflict("Use reconcile to resolve a job that requires recovery.", "invalid_transition")
        try:
            if status in LEASED_STATUSES:
                upd = Update(account_id, job).set(cancel_requested=True, cancel_requested_at=now_iso())
                updated = transition(
                    account_id, job, "cancelling", actor, reason=reason or "cancel requested", update=upd
                )
            elif _transition_allowed(status, "cancelled"):
                upd = Update(account_id, job).set(finished_at=now_iso()).remove("gsi1pk", "gsi1sk")
                updated = transition(account_id, job, "cancelled", actor, reason=reason or "cancelled", update=upd)
            else:
                raise _invalid(status, "cancelled")
        except ApiError as err:
            if err.code == "job_changed" and remaining:
                continue
            raise
        record_audit(account_id, actor, "execution.job_cancelled", "job", job_id, {"from": status})
        return public_job(updated)
    raise conflict("The job changed while this request ran. Reload and try again.", "job_changed")


def reschedule_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key != "scheduled_at":
            issues.add(str(key)[:64], "unknown field")
    if "scheduled_at" not in payload:
        issues.add("scheduled_at", "required")
    scheduled_at = _scheduled(payload, issues)
    issues.raise_if_any()
    status = job.get("status")
    if status not in EDITABLE_STATUSES:
        raise _invalid(status, "rescheduled")
    upd = Update(account_id, job).set(scheduled_at=scheduled_at, updated_at=now_iso())
    candidate = {**job, "scheduled_at": scheduled_at}
    to_status = status
    if status in ("queued", "scheduled"):
        to_status = _queue_update(account_id, candidate, upd)
    updated = transition(
        account_id, job, to_status, actor, reason=f"rescheduled to {scheduled_at or 'now'}", update=upd
    )
    record_audit(account_id, actor, "execution.job_rescheduled", "job", job_id, {"scheduled_at": scheduled_at})
    return public_job(updated)


def _requeue(account_id: str, job: dict[str, Any], actor: str, reason: str) -> dict[str, Any]:
    """User retry / reconcile-retry: back to the queue (or approval when the approval no longer matches)."""
    settings, policy, agent = _policy_bundle(account_id, job)
    needs = requires_approval(settings, policy, agent) or bool(job.get("requires_approval", True))
    upd = Update(account_id, job).set(
        retry_base=int(job.get("attempt", 0)), cancel_requested=False, requires_approval=needs
    )
    upd.remove("lease_id", "lease_expires_at", "result", "error", "finished_at", "started_at", "claimed_at", "stage")
    approved = jobstore.approval_matches(job)
    if needs and not approved:
        upd.remove("gsi1pk", "gsi1sk")
        upd.set(deadline_at=iso(now() + timedelta(seconds=jobstore.WAIT_DEADLINE_SECONDS)))
        to_status = "awaiting_approval"
    else:
        to_status = _queue_update(account_id, {**job, "scheduled_at": None}, upd)
        upd.remove("scheduled_at")
        to_status = "queued" if to_status == "scheduled" else to_status
    return transition(account_id, job, to_status, actor, reason=reason, update=upd)


def retry_job(account_id: str, job_id: str, actor: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id, consistent=True)
    if job.get("status") not in RETRYABLE_STATUSES:
        raise conflict(
            "Only failed, timed out, interrupted or expired jobs can be retried. "
            "Jobs that require recovery must be reconciled.",
            "not_retryable",
        )
    updated = _requeue(account_id, job, actor, "retried")
    record_audit(account_id, actor, "execution.job_retried", "job", job_id, {"attempt": int(job.get("attempt", 0))})
    return public_job(updated)


def reconcile_job(account_id: str, job_id: str, payload: Any, actor: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("resolution", "note"):
            issues.add(str(key)[:64], "unknown field")
    resolution = choice(payload, "resolution", RECONCILE_RESOLUTIONS, issues, required=True)
    note = text(payload, "note", 2000, issues, required=True, multiline=True)
    issues.raise_if_any()
    if job.get("status") != "recovery_required":
        raise conflict("Only jobs that require recovery can be reconciled.", "invalid_transition")
    reason = f"reconciled ({resolution}): {note}"
    if resolution == "retry":
        updated = _requeue(account_id, job, actor, reason)
    else:
        to_status = {"mark_failed": "failed", "mark_completed_manually": "completed", "cancel": "cancelled"}[resolution]
        upd = Update(account_id, job).set(
            reconciled_at=now_iso(), reconciled_by=actor[:200], reconcile_resolution=resolution
        )
        upd.set(finished_at=job.get("finished_at") or now_iso())
        updated = transition(account_id, job, to_status, actor, reason=reason, update=upd)
    record_audit(account_id, actor, "execution.job_reconciled", "job", job_id, {"resolution": resolution, "note": note})
    return public_job(updated)


# ---------------------------------------------------------------- reads


def load_jobs(account_id: str) -> list[dict[str, Any]]:
    items = load_all(jobstore.job_pk(account_id), keys.JOB, maximum=MAX_JOBS_LOADED, forward=False)
    return [i for i in items if i.get("account_id") == account_id and i.get("job_id")]


def list_jobs(account_id: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    limit = parse_limit(params.get("limit"), default=50, maximum=100)
    statuses = [s for s in (params.get("status") or "").split(",") if s]
    issues = Issues()
    for s in statuses:
        if s not in JOB_STATUSES and s not in ("active", "leased", "terminal"):
            issues.add("status", "must be job statuses (csv) or active, leased, terminal")
            break
    issues.raise_if_any()
    expanded: set[str] = set()
    for s in statuses:
        if s == "leased":
            expanded |= LEASED_STATUSES
        elif s == "terminal":
            expanded |= TERMINAL_STATUSES
        elif s == "active":
            expanded |= set(JOB_STATUSES) - TERMINAL_STATUSES
        else:
            expanded.add(s)
    filters = {k: (params.get(k) or "").strip() for k in ("project_id", "host_id", "agent_profile_id", "task_id")}
    jobs = [
        j
        for j in load_jobs(account_id)
        if (not expanded or j.get("status") in expanded) and all(not v or j.get(k) == v for k, v in filters.items())
    ]
    offset = decode_offset_cursor(params.get("cursor"), len(jobs))
    page = jobs[offset : offset + limit]
    next_cursor = encode_cursor("off", offset + limit) if offset + limit < len(jobs) else None
    return [public_job(j) for j in page], {"limit": limit, "next_cursor": next_cursor}


def overview(account_id: str) -> dict[str, Any]:
    jobs = load_jobs(account_id)
    counts: dict[str, int] = {}
    for job in jobs:
        counts[job.get("status", "draft")] = counts.get(job.get("status", "draft"), 0) + 1
    attention = [j for j in jobs if j.get("status") in ("awaiting_approval", "recovery_required")][:20]
    return {
        "counts": counts,
        "total": len(jobs),
        "recent": [public_job(j) for j in jobs[:10]],
        "attention": [public_job(j) for j in attention],
    }


def history(account_id: str, job_id: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id)
    pk = jobstore.job_pk(account_id)
    hist = [i for i in load_all(pk, f"{keys.JOBHIST}{job_id}#", maximum=1000) if i.get("account_id") == account_id]
    approvals = [i for i in load_all(pk, f"{keys.APPROVAL}{job_id}#", maximum=200) if i.get("account_id") == account_id]
    attempts = [i for i in load_all(pk, f"{keys.ATTEMPT}{job_id}#", maximum=200) if i.get("account_id") == account_id]
    return {
        "job_id": job["job_id"],
        "history": [
            {
                "at": h.get("at"),
                "from": h.get("from"),
                "to": h.get("to"),
                "actor": h.get("actor"),
                "reason": h.get("reason"),
                "attempt": plain(h.get("attempt")),
            }
            for h in hist
        ],
        "approvals": [
            {
                "at": a.get("at"),
                "by": a.get("by"),
                "decision": a.get("decision"),
                "prompt_hash": a.get("prompt_hash"),
                "note": a.get("note"),
            }
            for a in approvals
        ],
        "attempts": [
            {
                "attempt": int(a.get("attempt", 0)),
                "host_id": a.get("host_id"),
                "claimed_at": a.get("claimed_at"),
                "started_at": a.get("started_at"),
                "finished_at": a.get("finished_at"),
                "outcome": a.get("outcome"),
                "exit_code": plain(a.get("exit_code")),
                "log_bytes": int(a.get("log_bytes", 0)),
                "log_truncated": bool(a.get("log_truncated", False)),
            }
            for a in attempts
        ],
    }


# ---------------------------------------------------------------- host restart / emergency stop


def on_heartbeat(account_id: str, host_id: str, running_jobs: list[dict[str, Any]]) -> dict[str, Any]:
    """Reconcile the host's reported running jobs with the jobs leased to it.

    A job leased to this host that the host no longer reports (host restarted, process lost) becomes
    ``interrupted`` when it never started executing (``claimed``/``starting``) and ``recovery_required`` when it
    may have had side effects (``running``/``cancelling``). Jobs leased within the last
    ``HEARTBEAT_GRACE_SECONDS`` are left alone (the claim response may still be in flight).
    Returns ``{cancel_job_ids, interrupted, recovery_required}``: ``cancel_job_ids`` lists reported jobs the
    host must stop (cancel requested, or no longer leased to it).
    """
    reported: dict[str, dict[str, Any]] = {}
    for entry in running_jobs or []:
        if isinstance(entry, dict) and isinstance(entry.get("job_id"), str):
            reported[entry["job_id"]] = entry
    leased_ids = sorted(jobstore.slot_jobs(account_id, SLOT_HOST, host_id))
    cutoff = iso(now() - timedelta(seconds=HEARTBEAT_GRACE_SECONDS))
    interrupted, recovery, cancel = [], [], []
    for job_id in leased_ids[:100]:
        job = jobstore.find_job(account_id, job_id)
        if job is None or job.get("host_id") != host_id or job.get("status") not in LEASED_STATUSES:
            continue
        entry = reported.get(job_id)
        same_lease = (
            entry is not None
            and entry.get("lease_id") == job.get("lease_id")
            and str(entry.get("fence")) == str(int(job.get("fence", 0)))
        )
        if same_lease:
            if job.get("cancel_requested") or job.get("status") == "cancelling":
                cancel.append(job_id)
            continue
        if (job.get("lease_renewed_at") or job.get("claimed_at") or "") > cutoff:
            continue
        pre = job.get("status") in PRE_EXECUTION_STATUSES
        to_status = "interrupted" if pre else "recovery_required"
        if job.get("status") == "cancelling" and not job.get("started_at"):
            to_status = "cancelled"
        upd = Update(account_id, job).condition("lease_id = :l", l=job.get("lease_id"))
        upd.remove("gsi1pk", "gsi1sk", "lease_id", "lease_expires_at").set(
            finished_at=now_iso(),
            error={
                "code": "host_restarted",
                "message": "The host stopped reporting this job (restart or lost process).",
            },
        )
        attempt_upd = _attempt_outcome(account_id, job, "host_lost")
        try:
            transition(
                account_id,
                job,
                to_status,
                f"host:{host_id}",
                reason="heartbeat: host no longer reports the job",
                update=upd,
                extra=attempt_upd,
            )
        except Exception as exc:
            log(logger, logging.INFO, "heartbeat reconcile skipped", job_id=job_id, error=type(exc).__name__)
            continue
        (interrupted if to_status == "interrupted" else recovery).append(job_id)
    for job_id, entry in reported.items():
        if job_id in leased_ids:
            continue
        job = jobstore.find_job(account_id, job_id)
        if job is None or job.get("host_id") != host_id or job.get("lease_id") != entry.get("lease_id"):
            cancel.append(job_id)  # not (or no longer) this host's job: the host must stop it
    return {"cancel_job_ids": sorted(set(cancel)), "interrupted": interrupted, "recovery_required": recovery}


def _attempt_outcome(account_id: str, job: dict[str, Any], outcome: str) -> list[dict[str, Any]]:
    attempt = int(job.get("attempt", 0))
    if attempt < 1:
        return []
    from .jobstore import serialize

    return [
        {
            "Update": {
                "TableName": jobstore.get_settings().platform_table,
                "Key": serialize({"pk": jobstore.job_pk(account_id), "sk": keys.attempt_sk(job["job_id"], attempt)}),
                "UpdateExpression": (
                    "SET outcome = if_not_exists(outcome, :o), finished_at = if_not_exists(finished_at, :f)"
                ),
                "ExpressionAttributeValues": serialize({":o": outcome, ":f": now_iso()}),
            }
        }
    ]


def request_cancel_all(account_id: str, actor: str, reason: str | None = None) -> dict[str, Any]:
    """Emergency stop: cancel requested on every leased job; waiting jobs are held by the claim checks."""
    changed = []
    for job in load_jobs(account_id):
        if job.get("status") in LEASED_STATUSES and job.get("status") != "cancelling":
            try:
                upd = Update(account_id, job).set(cancel_requested=True, cancel_requested_at=now_iso())
                transition(account_id, job, "cancelling", actor, reason=reason or "emergency stop", update=upd)
                changed.append(job["job_id"])
            except Exception as exc:
                log(logger, logging.WARNING, "cancel request failed", job_id=job["job_id"], error=type(exc).__name__)
    return {"cancel_requested": changed}


def cancel_host_jobs(account_id: str, host_id: str, actor: str, reason: str | None = None) -> dict[str, Any]:
    """Deregistration: cancel requested on the host's leased jobs; its queued jobs are cancelled."""
    changed = []
    for job in load_jobs(account_id):
        if job.get("host_id") != host_id:
            continue
        try:
            if job.get("status") in LEASED_STATUSES and job.get("status") != "cancelling":
                upd = Update(account_id, job).set(cancel_requested=True, cancel_requested_at=now_iso())
                transition(account_id, job, "cancelling", actor, reason=reason or "host deregistered", update=upd)
                changed.append(job["job_id"])
            elif job.get("status") in ("queued", "scheduled"):
                upd = Update(account_id, job).remove("gsi1pk", "gsi1sk", "host_id")
                upd.set(**jobstore.queue_keys(account_id, job, None, job.get("queued_at") or now_iso()))
                transition(account_id, job, job["status"], actor, reason=reason or "host deregistered", update=upd)
                changed.append(job["job_id"])
        except Exception as exc:
            log(logger, logging.WARNING, "host job cancel failed", job_id=job["job_id"], error=type(exc).__name__)
    return {"changed": changed}


def on_emergency_stop(account_id: str, actor: str) -> int:
    """Hook called by ``execution.settings.emergency_stop``. Returns the number of jobs told to cancel."""
    return len(request_cancel_all(account_id, actor, "emergency stop")["cancel_requested"])


def on_project_kill_switch(account_id: str, project_id: str, actor: str) -> int:
    """Hook called when a project's kill switch is turned on: cancel requested on its leased jobs."""
    count = 0
    for job in load_jobs(account_id):
        if job.get("project_id") != project_id:
            continue
        if job.get("status") in LEASED_STATUSES and job.get("status") != "cancelling":
            try:
                upd = Update(account_id, job).set(cancel_requested=True, cancel_requested_at=now_iso())
                transition(account_id, job, "cancelling", actor, reason="project kill switch", update=upd)
                count += 1
            except Exception as exc:
                log(logger, logging.WARNING, "cancel request failed", job_id=job["job_id"], error=type(exc).__name__)
    return count


def on_host_deregistered(account_id: str, host_id: str, actor: str) -> int:
    """Hook called by host deregistration (``hosts.hosts.deregister``)."""
    return len(cancel_host_jobs(account_id, host_id, actor, "host deregistered")["changed"])


# ---------------------------------------------------------------- completion side effects


def record_completion_effects(account_id: str, job: dict[str, Any], outcome: str) -> None:
    """Task history (actor_type agent), actual duration and reported commits/PRs. Never completes the task."""
    result = plain(job.get("result") or {})
    duration = None
    if job.get("started_at") and job.get("finished_at"):
        try:
            duration = max(0, int((parse_iso(job["finished_at"]) - parse_iso(job["started_at"])).total_seconds()))
        except ValueError:
            duration = None
    bridge.record_task_result(
        account_id,
        job["project_id"],
        job["task_id"],
        f"agent:{job.get('agent_profile_id')}",
        commits=[{"repository": c.get("repository"), "sha": c.get("sha")} for c in result.get("commits") or []],
        pull_requests=list(result.get("pull_requests") or []),
        duration_seconds=duration,
        job_id=job["job_id"],
        outcome=outcome,
    )
    worktree = plain(job.get("worktree") or {})
    bridge.record_task_branch(
        account_id,
        job["project_id"],
        job["task_id"],
        f"agent:{job.get('agent_profile_id')}",
        repository=job.get("repository"),
        branch=result.get("branch") or job.get("target_branch"),
        job_id=job["job_id"],
        base_branch=job.get("base_branch"),
        worktree_id=worktree.get("worktree_id") if isinstance(worktree, dict) else None,
    )


# ---------------------------------------------------------------- routes


def _job_id(ctx) -> str:
    return ctx.path("jobId")


def list_jobs_route(ctx):
    items, pagination = list_jobs(ctx.account_id, ctx.params)
    return ok({"items": items}, pagination=pagination)


def overview_route(ctx):
    return ok(overview(ctx.account_id))


def create_job_route(ctx):
    ctx.require_active()
    return ok(
        create_job(
            ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.json_body(max_bytes=131072), ctx.actor
        ),
        status=201,
    )


def get_job_route(ctx):
    return ok(public_job(jobstore.get_job(ctx.account_id, _job_id(ctx))))


def update_job_route(ctx):
    ctx.require_active()
    return ok(update_job(ctx.account_id, _job_id(ctx), ctx.json_body(max_bytes=131072), ctx.actor))


def submit_route(ctx):
    ctx.require_active()
    return ok(submit_job(ctx.account_id, _job_id(ctx), ctx.actor))


def approve_route(ctx):
    ctx.require_active()
    return ok(approve_job(ctx.account_id, _job_id(ctx), ctx.json_body(), ctx.actor))


def reject_route(ctx):
    ctx.require_active()
    return ok(reject_job(ctx.account_id, _job_id(ctx), ctx.json_body(), ctx.actor))


def cancel_route(ctx):
    return ok(cancel_job(ctx.account_id, _job_id(ctx), ctx.json_body(), ctx.actor))


def reschedule_route(ctx):
    ctx.require_active()
    return ok(reschedule_job(ctx.account_id, _job_id(ctx), ctx.json_body(), ctx.actor))


def retry_route(ctx):
    ctx.require_active()
    return ok(retry_job(ctx.account_id, _job_id(ctx), ctx.actor))


def reconcile_route(ctx):
    ctx.require_active()
    return ok(reconcile_job(ctx.account_id, _job_id(ctx), ctx.json_body(), ctx.actor))


def history_route(ctx):
    return ok(history(ctx.account_id, _job_id(ctx)))


ROUTES: dict = {
    "GET /v1/jobs": list_jobs_route,
    "GET /v1/jobs/overview": overview_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/jobs": create_job_route,
    "GET /v1/jobs/{jobId}": get_job_route,
    "PATCH /v1/jobs/{jobId}": update_job_route,
    "POST /v1/jobs/{jobId}/submit": submit_route,
    "POST /v1/jobs/{jobId}/approve": approve_route,
    "POST /v1/jobs/{jobId}/reject": reject_route,
    "POST /v1/jobs/{jobId}/cancel": cancel_route,
    "POST /v1/jobs/{jobId}/reschedule": reschedule_route,
    "POST /v1/jobs/{jobId}/retry": retry_route,
    "POST /v1/jobs/{jobId}/reconcile": reconcile_route,
    "GET /v1/jobs/{jobId}/history": history_route,
}
