"""Host-side job coordination: atomic claim, lease renewal (with fencing) and idempotent completion.

Fencing: every claim increments the job's ``fence`` and issues a new ``lease_id``. Every later host call must
carry both and they are part of the DynamoDB condition of the write, so a worker whose lease expired (and whose
job was requeued and claimed again, possibly by another host) is rejected with ``409 stale_lease`` and can never
change the job again.

Claim (contract §A): read ``ACCT#<a>#JOBQ#<host_id>`` (gsi1) in priority order, skip entries whose
``not_before`` is in the future, re-check *every* safety rule (account, emergency stop, project, kill switch,
provider, repository, host flags, local config, agent profile, approval bound to the current ``prompt_hash``), then
one transaction: the job update conditioned on ``status IN (queued, scheduled) AND fence = :f AND host_id = :h``,
the host and agent slot sets conditioned on capacity, the attempt record and the history entry. Two hosts (or
two pollers of one host) can never both win.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from qa.common import Issues, body_object, choice
from qa.settings import plain
from shared import db
from shared.errors import conflict, not_found
from shared.logs import get_logger, log

from . import bridge, budgets, eligibility, jobs, jobstore, keys, profiles
from .clock import after, now_iso
from .common import HOST_OUTCOMES, LEASED_STATUSES, check_id
from .jobstore import SLOT_AGENT, SLOT_HOST, Update
from .redaction import redact_text, redact_value

logger = get_logger("execution.claims")
QUEUE_READ_LIMIT = 50
MAX_JOBS_PER_CLAIM = 5
RENEW_ATTEMPTS = 5  # status can change at most 3 times while leased (claimed→starting→running→cancelling)
MAX_SUMMARY = 4000
MAX_LINKS = 100
MAX_COMMITS = 50
MAX_COMMIT_MESSAGE = 500
SHA_CHARS = set("0123456789abcdef")


def stale_lease() -> Exception:
    return conflict("This lease is no longer valid for the job (expired, reclaimed or completed).", "stale_lease")


# ---------------------------------------------------------------- claim


def _claim_payload(payload: Any) -> int:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key != "max_jobs":
            issues.add(str(key)[:64], "unknown field")
    value = payload.get("max_jobs", 1)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_JOBS_PER_CLAIM:
        issues.add("max_jobs", f"must be an integer between 1 and {MAX_JOBS_PER_CLAIM}")
    issues.raise_if_any()
    return value


def job_reasons(
    account_id: str,
    job: dict[str, Any],
    host: dict[str, Any] | None,
    *,
    settings: dict[str, Any],
    cache: dict[str, Any] | None = None,
    host_status: str | None = None,
) -> list[str]:
    """Every reason the job cannot run on ``host`` now (empty = eligible)."""
    cache = cache if cache is not None else {}
    policy_key = f"policy:{job['project_id']}"
    if policy_key not in cache:
        cache[policy_key] = bridge.get_project_policy(account_id, job["project_id"])
    agent_key = f"agent:{job.get('agent_profile_id')}"
    if agent_key not in cache:
        cache[agent_key] = profiles.find_agent_profile(account_id, job.get("agent_profile_id"))
    agent = cache[agent_key]
    exec_key = f"exec:{job.get('execution_profile_id')}"
    if exec_key not in cache:
        cache[exec_key] = profiles.find_execution_profile(account_id, job.get("execution_profile_id"))
    policy = cache[policy_key]
    needs = eligibility.requires_approval(settings, policy, agent) or bool(job.get("requires_approval", True))
    return [
        *eligibility.account_reasons(settings),
        *eligibility.project_reasons(policy, job),
        *eligibility.agent_reasons(agent, cache[exec_key], job),
        *eligibility.approval_reasons(job, needs),
        *eligibility.host_reasons(host, job, agent, status=host_status),
        *budgets.job_reasons(account_id, job, cache),  # v0.5.1 budgets
    ]


def assignment(job: dict[str, Any], lease_seconds: int) -> dict[str, Any]:
    return {
        "job_id": job["job_id"],
        "attempt": int(job["attempt"]),
        "lease_id": job["lease_id"],
        "fence": int(job["fence"]),
        "lease_expires_at": job["lease_expires_at"],
        "lease_seconds": lease_seconds,
        "project_id": job["project_id"],
        "task_id": job["task_id"],
        "task_key": job.get("task_key"),
        "agent_profile_id": job["agent_profile_id"],
        "provider": job["provider"],
        "command_template": job["command_template"],
        "parameters": plain(dict(job.get("parameters") or {})),
        "repository": job["repository"],
        "base_branch": job.get("base_branch"),
        "target_branch": job.get("target_branch"),
        "working_directory_ref": job.get("working_directory_ref"),
        "prompt": job["prompt"],
        "prompt_hash": job["prompt_hash"],
        "acceptance_criteria": list(job.get("acceptance_criteria") or []),
        "limits": budgets.assignment_limits(job["account_id"], job),  # v0.5.1: contract §limits
        "env_allowlist": list(job.get("env_allowlist") or []),
    }


def try_claim(
    account_id: str,
    host: dict[str, Any],
    job: dict[str, Any],
    *,
    lease_seconds: int,
    agent_max: int,
) -> tuple[str, dict[str, Any] | None]:
    """One atomic claim attempt from the snapshot ``job``. Returns (outcome, claimed job).

    outcome: ``claimed`` | ``lost`` (someone else changed the job first) | ``host_full`` | ``agent_full``.
    """
    host_id = host["host_id"]
    fence = int(job.get("fence", 0))
    attempt = int(job.get("attempt", 0)) + 1
    at = now_iso()
    lease_id = f"lse_{secrets.token_hex(16)}"
    expires = after(lease_seconds)
    # check_version: every safety rule was evaluated on this snapshot, so the claim must lose if anything changed
    # in between (e.g. an edit of the repository while reapprove_on_prompt_change is off).
    upd = Update(account_id, job, check_status=False, check_version=True)
    upd.condition("#status IN (:q1, :q2)", q1="queued", q2="scheduled")
    upd.condition("fence = :f", f=fence)
    upd.condition("host_id = :h", h=host_id)
    upd.set(
        status="claimed",
        fence=fence + 1,
        attempt=attempt,
        lease_id=lease_id,
        lease_expires_at=expires,
        lease_renewed_at=at,
        claimed_at=at,
        cancel_requested=False,
        updated_at=at,
        **jobstore.lease_keys(account_id, job["job_id"], expires),
    )
    upd.remove("stage", "started_at", "finished_at", "result", "error", "deadline_at")
    attempt_item = {
        "pk": jobstore.job_pk(account_id),
        "sk": keys.attempt_sk(job["job_id"], attempt),
        "account_id": account_id,
        "job_id": job["job_id"],
        "attempt": attempt,
        "host_id": host_id,
        "lease_id": lease_id,
        "fence": fence + 1,
        "claimed_at": at,
        "log_bytes": 0,
    }
    items = [
        upd.transact(),
        jobstore.slot_add(account_id, SLOT_HOST, host_id, job["job_id"], bridge.host_max_concurrent(host)),
        jobstore.slot_add(account_id, SLOT_AGENT, job["agent_profile_id"], job["job_id"], agent_max),
        jobstore.put_item(attempt_item),
        jobstore.put_item(
            jobstore.history_item(
                account_id,
                job["job_id"],
                from_status=job.get("status"),
                to_status="claimed",
                actor=f"host:{host_id}",
                attempt=attempt,
            )
        ),
    ]
    budget_start = len(items)
    items.extend(budgets.claim_items(account_id, job, attempt))  # v0.5.1: atomic budget reservation
    try:
        db.dynamodb_client().transact_write_items(TransactItems=items)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        codes = jobstore.cancellation_codes(exc)
        if budgets.claim_failed(codes, budget_start) and "ConditionalCheckFailed" not in codes[:budget_start]:
            budgets.refused_claim(account_id, job)
            return "budget_exhausted", None
        if len(codes) > 1 and codes[1] == "ConditionalCheckFailed" and codes[0] != "ConditionalCheckFailed":
            return "host_full", None
        if len(codes) > 2 and codes[2] == "ConditionalCheckFailed" and codes[0] != "ConditionalCheckFailed":
            return "agent_full", None
        return "lost", None
    claimed = jobstore.get_job(account_id, job["job_id"], consistent=True)
    jobs.after_transition(account_id, claimed, job.get("status"), "claimed", f"host:{host_id}", None)
    return "claimed", claimed


def claim(account_id: str, host_id: str, payload: Any) -> dict[str, Any]:
    max_jobs = _claim_payload(payload)
    settings = bridge.get_settings(account_id)
    if eligibility.account_reasons(settings):
        return {"jobs": []}
    host = bridge.get_host(account_id, host_id)
    if host is None:
        return {"jobs": []}
    lease_seconds = int(settings.get("lease_seconds", 300))
    resp = db.platform_table().query(
        IndexName="gsi1",
        KeyConditionExpression=Key("gsi1pk").eq(keys.job_queue_gsi(account_id, host_id)),
        ScanIndexForward=True,
        Limit=QUEUE_READ_LIMIT,
    )
    at = now_iso()
    cache: dict[str, Any] = {}
    out: list[dict[str, Any]] = []
    for entry in resp.get("Items", []):
        if len(out) >= max_jobs:
            break
        parts = str(entry.get("gsi1sk", "")).split("#")
        if len(parts) >= 3 and parts[1] > at:
            continue  # not_before in the future
        job = jobstore.find_job(account_id, entry.get("job_id", ""))
        if job is None or job.get("status") not in ("queued", "scheduled") or job.get("host_id") != host_id:
            continue
        if (job.get("scheduled_at") or "") > at:
            continue
        if job_reasons(account_id, job, host, settings=settings, cache=cache):
            continue
        agent = cache.get(f"agent:{job.get('agent_profile_id')}") or {}
        outcome, claimed = try_claim(
            account_id, host, job, lease_seconds=lease_seconds, agent_max=int(agent.get("max_concurrent", 1) or 1)
        )
        if outcome == "host_full":
            break
        if outcome == "claimed" and claimed is not None:
            out.append(assignment(claimed, lease_seconds))
    return {"jobs": out}


# ---------------------------------------------------------------- lease renewal


def _lease_fields(payload: dict, issues: Issues, *, attempt: bool = False) -> tuple[str, int, int | None]:
    lease_id = payload.get("lease_id")
    if not isinstance(lease_id, str) or not lease_id.startswith("lse_") or len(lease_id) > 64:
        issues.add("lease_id", "required lease id")
    fence = payload.get("fence")
    if isinstance(fence, bool) or not isinstance(fence, int) or fence < 1:
        issues.add("fence", "required positive integer")
    number = None
    if attempt:
        number = payload.get("attempt")
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            issues.add("attempt", "required positive integer")
    return lease_id, fence, number


def leased_job(account_id: str, host_id: str, job_id: str) -> dict[str, Any]:
    check_id("job", job_id, "Job")
    job = jobstore.find_job(account_id, job_id)
    if job is None or job.get("host_id") != host_id:
        raise not_found("Job not found.")
    return job


def _kill_reasons(account_id: str, job: dict[str, Any], host: dict[str, Any] | None, settings: dict) -> list[str]:
    policy = bridge.get_project_policy(account_id, job["project_id"])
    reasons = list(eligibility.account_reasons(settings))
    if not policy.get("execution_enabled") or policy.get("kill_switch"):
        reasons.append("project execution stopped")
    if host is None or not host.get("enabled", True) or not host.get("execution_enabled"):
        reasons.append("host execution disabled")
    return reasons


def renew_lease(account_id: str, host_id: str, job_id: str, payload: Any) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("lease_id", "fence", "status", "stage", "usage"):
            issues.add(str(key)[:64], "unknown field")
    lease_id, fence, _ = _lease_fields(payload, issues)
    usage = budgets.parse_usage(payload.get("usage"), issues, renewal=True)
    requested = choice(payload, "status", ("starting", "running"), issues)
    stage = payload.get("stage")
    if stage is not None and (not isinstance(stage, str) or len(stage) > 64):
        issues.add("stage", "must be a short string")
    issues.raise_if_any()
    for _ in range(RENEW_ATTEMPTS):
        result = _renew_once(account_id, host_id, job_id, lease_id, fence, requested, stage, usage)
        if result is not None:
            return result
    raise stale_lease()


def _renew_once(
    account_id: str,
    host_id: str,
    job_id: str,
    lease_id: str,
    fence: int,
    requested: str | None,
    stage: Any,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """One renewal attempt. ``None`` = the job's status changed between the read and the write (retry).

    Retry-safe for budgets: ``budgets.on_lease_renewal`` stores running usage with a write conditioned on the
    reservation's ``counted_usd``, so re-running it after a lost status race never counts spend twice."""
    job = leased_job(account_id, host_id, job_id)
    if job.get("status") not in LEASED_STATUSES or job.get("lease_id") != lease_id or int(job.get("fence", 0)) != fence:
        raise stale_lease()
    settings = bridge.get_settings(account_id)
    host = bridge.get_host(account_id, host_id)
    kill = _kill_reasons(account_id, job, host, settings)
    current = job["status"]
    to_status = current
    if current == "claimed" and requested in ("starting", "running"):
        to_status = requested
    elif current == "starting" and requested == "running":
        to_status = "running"
    cancel = bool(job.get("cancel_requested")) or current == "cancelling" or bool(kill)
    if kill and to_status != "cancelling":
        to_status = "cancelling"
    # v0.5.1 budgets: running usage, job cost/token limits, shared budgets and the server-side time limit.
    # The cancel event / notification is recorded only after the job write below succeeded (once, even when a lost
    # status race makes this attempt retry).
    deferred: list[Callable[[], None]] = []
    budget_reason = budgets.on_lease_renewal(
        account_id, {**job, "status": to_status}, usage, stopping=cancel, deferred=deferred
    )
    if budget_reason:
        cancel, to_status = True, "cancelling"
    expires = after(int(settings.get("lease_seconds", 300)))
    at = now_iso()
    upd = Update(account_id, job, check_status=False)
    upd.condition("lease_id = :l AND fence = :f", l=lease_id, f=fence)
    upd.condition("#status IN (:s1, :s2, :s3, :s4)", s1="claimed", s2="starting", s3="running", s4="cancelling")
    upd.set(
        lease_expires_at=expires,
        lease_renewed_at=at,
        updated_at=at,
        **jobstore.lease_keys(account_id, job_id, expires),
    )
    if stage:
        upd.set(stage=stage)
    extra = []
    if requested == "running" and not job.get("started_at"):
        upd.set(started_at=at)
        extra.append(
            {
                "Update": {
                    "TableName": jobstore.get_settings().platform_table,
                    "Key": jobstore.serialize(
                        {"pk": jobstore.job_pk(account_id), "sk": keys.attempt_sk(job_id, int(job["attempt"]))}
                    ),
                    "UpdateExpression": "SET started_at = if_not_exists(started_at, :s)",
                    "ExpressionAttributeValues": jobstore.serialize({":s": at}),
                }
            }
        )
    if cancel:
        upd.set(cancel_requested=True)
    if budget_reason:
        upd.set(cancel_reason=budget_reason, cancel_requested_at=at)
    if to_status != current:
        # A status change is conditioned on the status that was read: a concurrent renewal or a user cancel must
        # never be overwritten (running → starting, cancelling → running). The loser re-reads and retries.
        upd.condition("#status = :read_status", read_status=current)
    try:
        if to_status != current:
            reason = ("stopped: " + "; ".join(kill)) if to_status == "cancelling" and kill else None
            if budget_reason:
                reason = f"stopped: {budget_reason.replace('_', ' ')}"
            jobs.transition(account_id, job, to_status, f"host:{host_id}", reason=reason, update=upd, extra=extra)
        else:
            if extra:
                jobstore.transact([upd.transact(), *extra], code="stale_lease", message=str(stale_lease()))
            else:
                upd.apply(code="stale_lease", message=str(stale_lease()))
    except Exception as exc:
        if getattr(exc, "status", None) == 409:
            if to_status != current:
                return None  # lost to a concurrent status change; the next attempt re-reads (and re-validates)
            raise stale_lease() from exc
        raise
    for record in deferred:
        try:
            record()
        except Exception as exc:  # the renewal is stored; a missing budget event must not fail it
            log(logger, logging.WARNING, "budget cancel event not recorded", job_id=job_id, error=type(exc).__name__)
    cancel_reason = budget_reason or job.get("cancel_reason") or _cancel_reason(settings, kill, cancel)
    return {
        "lease_expires_at": expires,
        "cancel_requested": cancel,
        "status": to_status,
        "cancel": cancel,  # v0.5.1 contract: the host must stop the job and complete it as cancelled
        "cancel_reason": cancel_reason if cancel else None,
    }


def _cancel_reason(settings: dict[str, Any], kill: list[str], cancel: bool) -> str | None:
    if not cancel:
        return None
    if settings.get("emergency_stop"):
        return "emergency_stop"
    return "execution_stopped" if kill else "cancel_requested"


# ---------------------------------------------------------------- completion


def _links(payload: dict, issues: Issues) -> tuple[list[dict], list[dict]]:
    commits: list[dict] = []
    raw = payload.get("commits")
    if raw is not None:
        if not isinstance(raw, list) or len(raw) > MAX_COMMITS:
            issues.add("commits", f"must be a list of at most {MAX_COMMITS} commits")
        else:
            for idx, entry in enumerate(raw):
                if not isinstance(entry, dict) or set(entry) - {"sha", "message", "repository"}:
                    issues.add(f"commits[{idx}]", "must be {sha, message?, repository?}")
                    break
                sha = str(entry.get("sha") or "").lower()
                repo = entry.get("repository")
                message = entry.get("message")
                if (
                    (repo is not None and not profiles.is_repository(repo))
                    or not 7 <= len(sha) <= 64
                    or not set(sha) <= SHA_CHARS
                    or (message is not None and not isinstance(message, str))
                ):
                    issues.add(f"commits[{idx}]", "must be {sha: 7-64 hex chars, message?: string, repository?}")
                    break
                commit = {"sha": sha, "repository": repo}
                if message:
                    commit["message"] = redact_text(message.replace("\x00", "")[:MAX_COMMIT_MESSAGE])
                commits.append(commit)
    prs: list[dict] = []
    raw = payload.get("pull_requests")
    if raw is not None:
        if not isinstance(raw, list) or len(raw) > MAX_LINKS:
            issues.add("pull_requests", f"must be a list of at most {MAX_LINKS} pull requests")
        else:
            for idx, entry in enumerate(raw):
                repo = entry.get("repository") if isinstance(entry, dict) else None
                number = entry.get("number") if isinstance(entry, dict) else None
                if (
                    not profiles.is_repository(repo)
                    or isinstance(number, bool)
                    or not isinstance(number, int)
                    or not 1 <= number <= 10**9
                ):
                    issues.add(f"pull_requests[{idx}]", "must be {repository: owner/repo, number}")
                    break
                prs.append({"repository": repo, "number": number})
    return commits, prs


def _small_object(value: Any, name: str, issues: Issues, limit: int = 2048) -> dict | None:
    import json

    if value is None:
        return None
    if not isinstance(value, dict):
        issues.add(name, "must be an object")
        return None
    try:
        raw = json.dumps(value, separators=(",", ":"))
    except (TypeError, ValueError):
        issues.add(name, "must be JSON")
        return None
    if len(raw) > limit:
        issues.add(name, f"must be at most {limit} bytes")
        return None
    return redact_value(json.loads(raw, parse_float=float))


def _complete_payload(payload: Any) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    allowed = {
        "lease_id",
        "fence",
        "attempt",
        "outcome",
        "exit_code",
        "summary",
        "commits",
        "pull_requests",
        "branch",
        "usage",
        "side_effects_possible",
        "worktree",
    }
    for key in payload:
        if key not in allowed:
            issues.add(str(key)[:64], "unknown field")
    lease_id, fence, attempt = _lease_fields(payload, issues, attempt=True)
    outcome = choice(payload, "outcome", HOST_OUTCOMES, issues, required=True)
    exit_code = payload.get("exit_code")
    if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
        issues.add("exit_code", "must be an integer")
    summary = payload.get("summary")
    if summary is not None and not isinstance(summary, str):
        issues.add("summary", "must be a string")
    commits, prs = _links(payload, issues)
    branch = payload.get("branch")
    from qa.common import BRANCH_RE

    if branch is not None and (not isinstance(branch, str) or not BRANCH_RE.match(branch)):
        issues.add("branch", "must be a valid branch name")
    usage = budgets.parse_usage(payload.get("usage"), issues)  # v0.5.1: + cost_kind, elapsed_seconds
    side = payload.get("side_effects_possible", False)
    if not isinstance(side, bool):
        issues.add("side_effects_possible", "must be true or false")
    worktree = _small_object(payload.get("worktree"), "worktree", issues)
    issues.raise_if_any()
    return {
        "lease_id": lease_id,
        "fence": fence,
        "attempt": attempt,
        "outcome": outcome,
        "exit_code": exit_code,
        "summary": redact_text(summary[:MAX_SUMMARY]) if summary else None,
        "commits": commits,
        "pull_requests": prs,
        "branch": branch,
        "usage": usage,
        "side_effects_possible": bool(side),
        "worktree": worktree,
    }


def _status_for(job: dict[str, Any], data: dict[str, Any]) -> str:
    outcome = data["outcome"]
    if outcome == "interrupted":
        if data["side_effects_possible"]:
            return "recovery_required"
        return "interrupted"
    return outcome  # completed | failed | timed_out | cancelled


def complete(account_id: str, host_id: str, job_id: str, payload: Any) -> dict[str, Any]:
    data = _complete_payload(payload)
    job = leased_job(account_id, host_id, job_id)
    attempt = jobstore.attempt_item(account_id, job_id, data["attempt"])
    if attempt and attempt.get("completed_at"):
        if attempt.get("lease_id") == data["lease_id"] and int(attempt.get("fence", 0)) == data["fence"]:
            return {"status": job.get("status"), "duplicate": True}
        raise stale_lease()
    if (
        job.get("status") not in LEASED_STATUSES
        or job.get("lease_id") != data["lease_id"]
        or int(job.get("fence", 0)) != data["fence"]
        or int(job.get("attempt", 0)) != data["attempt"]
    ):
        raise stale_lease()
    for commit in data["commits"]:
        commit["repository"] = commit.get("repository") or job.get("repository")
    to_status = _status_for(job, data)
    at = now_iso()
    result = {
        "outcome": data["outcome"],
        "exit_code": data["exit_code"],
        "summary": data["summary"],
        "commits": data["commits"],
        "pull_requests": data["pull_requests"],
        "branch": data["branch"],
        "usage": data["usage"],
        "side_effects_possible": data["side_effects_possible"],
    }
    result = {k: v for k, v in result.items() if v is not None}
    upd = Update(account_id, job, check_status=False)
    upd.condition(
        "lease_id = :l AND fence = :f AND attempt = :a", l=data["lease_id"], f=data["fence"], a=data["attempt"]
    )
    upd.condition("#status IN (:s1, :s2, :s3, :s4)", s1="claimed", s2="starting", s3="running", s4="cancelling")
    upd.set(finished_at=at, result=result, cancel_requested=False)
    upd.remove("gsi1pk", "gsi1sk", "lease_expires_at")
    if data["worktree"]:
        upd.set(worktree=data["worktree"])
    if to_status in ("failed", "timed_out", "interrupted", "recovery_required"):
        upd.set(
            error={
                "code": "recovery_required" if to_status == "recovery_required" else data["outcome"],
                "message": (data["summary"] or f"The agent reported {data['outcome']}.")[:500],
            }
        )
    attempt_update = {
        "Update": {
            "TableName": jobstore.get_settings().platform_table,
            "Key": jobstore.serialize(
                {"pk": jobstore.job_pk(account_id), "sk": keys.attempt_sk(job_id, data["attempt"])}
            ),
            "UpdateExpression": "SET completed_at = :c, finished_at = :c, outcome = :o, exit_code = :e",
            "ConditionExpression": "attribute_exists(sk) AND attribute_not_exists(completed_at)",
            "ExpressionAttributeValues": jobstore.serialize({":c": at, ":o": data["outcome"], ":e": data["exit_code"]}),
        }
    }
    reason = None
    if to_status == "recovery_required":
        reason = "interrupted after side effects may have happened; reconcile before running again"
    try:
        updated = jobs.transition(
            account_id, job, to_status, f"host:{host_id}", reason=reason, update=upd, extra=[attempt_update]
        )
    except Exception as exc:
        if getattr(exc, "status", None) != 409:
            raise
        attempt = jobstore.attempt_item(account_id, job_id, data["attempt"])
        if attempt and attempt.get("completed_at") and attempt.get("lease_id") == data["lease_id"]:
            current = jobstore.get_job(account_id, job_id, consistent=True)
            return {"status": current.get("status"), "duplicate": True}
        raise stale_lease() from exc
    jobs.record_completion_effects(account_id, updated, data["outcome"])
    return {"status": updated.get("status"), "duplicate": False}
