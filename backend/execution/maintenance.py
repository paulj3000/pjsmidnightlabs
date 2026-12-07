"""Maintenance evaluator (scheduled every minute): lease expiry, waiting-job expiry and automatic dispatch.

* ``evaluate_leases()`` reads the expired part of every ``JOBLEASE#<shard>`` (gsi1, sorted by expiry):
  ``claimed``/``starting`` (agent never started) → back to ``queued`` for the same host, the attempt counted;
  after ``max_attempts`` attempts since the last user retry → ``failed``. ``running``/``cancelling`` →
  ``recovery_required`` (side effects possible: never restarted automatically). A ``cancelling`` job that never
  started → ``cancelled``. Every write is conditioned on the lease id, fence and expiry that were read, so a lease
  renewed in the meantime wins.
* ``expire_waiting()`` reads ``JOBDEADLINE#<shard>`` markers: a job still ``awaiting_approval``/``queued``/
  ``scheduled`` past its ``deadline_at`` → ``expired``.
* ``auto_dispatch()`` reads ``JOBPENDING#<shard>`` (approved, not yet dispatched) in priority order and dispatches
  only when *both* the account and the project enabled ``automatic_dispatch_enabled`` (both off by default).
  Host choice is the same deterministic rule as manual dispatch.

All reads are bounded (``limit`` per shard per run).
"""

from __future__ import annotations

import logging
from typing import Any

from boto3.dynamodb.conditions import Key

from shared import db
from shared.errors import ApiError
from shared.logs import get_logger, log

from . import bridge, dispatch, jobs, jobstore, keys
from .clock import now_iso
from .common import LEASED_STATUSES
from .eligibility import account_reasons
from .jobstore import Update

logger = get_logger("execution.maintenance")
SYSTEM_ACTOR = "system:maintenance"
AUTO_DISPATCH_ACTOR = "system:auto-dispatch"
WAITING = frozenset({"awaiting_approval", "queued", "scheduled"})


def _query_before(pk_name: str, pk: str, sk_name: str, upper: str, limit: int, index: str | None = None):
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key(pk_name).eq(pk) & Key(sk_name).lt(upper),
        "ScanIndexForward": True,
        "Limit": limit,
    }
    if index:
        kwargs["IndexName"] = index
    return db.platform_table().query(**kwargs).get("Items", [])


def _split(sk: str, parts: int) -> list[str] | None:
    values = str(sk).split("#")
    return values if len(values) == parts else None


# ---------------------------------------------------------------- leases


def expire_lease(account_id: str, job: dict[str, Any], at: str) -> str | None:
    """Apply lease expiry to one job. Returns the new status, or None when nothing changed."""
    status = job.get("status")
    if status not in LEASED_STATUSES or not job.get("lease_expires_at") or job["lease_expires_at"] > at:
        return None
    settings = bridge.get_settings(account_id)
    upd = Update(account_id, job)
    upd.condition(
        "lease_id = :l AND fence = :f AND lease_expires_at = :e",
        l=job.get("lease_id"),
        f=int(job.get("fence", 0)),
        e=job["lease_expires_at"],
    )
    upd.remove("lease_id", "lease_expires_at", "gsi1pk", "gsi1sk", "stage")
    upd.set(updated_at=at)
    reason = "lease expired"
    if status in ("claimed", "starting"):
        used = int(job.get("attempt", 0)) - int(job.get("retry_base", 0))
        if used >= int(settings.get("max_attempts", 3)):
            to_status = "failed"
            reason = f"lease expired before the agent started; {used} attempt(s) used"
            upd.set(
                finished_at=at,
                error={"code": "max_attempts", "message": "The host stopped responding before starting the job."},
            )
        else:
            to_status = "queued"
            reason = "lease expired before the agent started; requeued"
            upd.set(**jobstore.queue_keys(account_id, job, job.get("host_id"), at), queued_at=at)
    elif status == "cancelling" and not job.get("started_at"):
        to_status = "cancelled"
        upd.set(finished_at=at)
    else:
        to_status = "recovery_required"
        reason = "lease expired while the agent was running; side effects are possible"
        upd.set(
            finished_at=at,
            error={
                "code": "lease_expired",
                "message": "The host stopped renewing the lease while the agent was running. Reconcile the job.",
            },
        )
    from .jobs import _attempt_outcome

    try:
        jobs.transition(
            account_id,
            job,
            to_status,
            SYSTEM_ACTOR,
            reason=reason,
            update=upd,
            extra=_attempt_outcome(account_id, job, "lease_expired"),
        )
    except ApiError:
        return None  # renewed, completed or changed concurrently: that write wins
    return to_status


def evaluate_leases(limit: int = 100) -> dict[str, Any]:
    at = now_iso()
    changed: dict[str, list[str]] = {}
    for shard in range(keys.LEASE_SHARDS):
        for entry in _query_before("gsi1pk", f"JOBLEASE#{shard}", "gsi1sk", at, limit, index="gsi1"):
            parts = _split(entry.get("gsi1sk", ""), 3)
            if not parts or entry.get("account_id") != parts[1]:
                continue
            account_id, job_id = parts[1], parts[2]
            job = jobstore.find_job(account_id, job_id)
            if job is None:
                continue
            try:
                result = expire_lease(account_id, job, at)
            except Exception as exc:  # one bad item must not stop the evaluator
                log(logger, logging.WARNING, "lease expiry failed", job_id=job_id, error=type(exc).__name__)
                continue
            if result:
                changed.setdefault(result, []).append(job_id)
    return changed


# ---------------------------------------------------------------- waiting deadlines


def expire_waiting(limit: int = 100) -> list[str]:
    at = now_iso()
    expired = []
    table = db.platform_table()
    for shard in range(jobstore.DEADLINE_SHARDS):
        for marker in _query_before("pk", f"JOBDEADLINE#{shard}", "sk", at, limit):
            account_id, job_id = marker.get("account_id"), marker.get("job_id")
            job = jobstore.find_job(account_id, job_id) if account_id and job_id else None
            if job and job.get("status") in WAITING and job.get("deadline_at") and job["deadline_at"] <= at:
                upd = Update(account_id, job).remove("gsi1pk", "gsi1sk").set(finished_at=at)
                try:
                    jobs.transition(
                        account_id, job, "expired", SYSTEM_ACTOR, reason="waited past its deadline", update=upd
                    )
                    expired.append(job_id)
                except ApiError:
                    pass
            table.delete_item(Key={"pk": marker["pk"], "sk": marker["sk"]})
    return expired


# ---------------------------------------------------------------- automatic dispatch


def auto_dispatch(limit: int = 50) -> dict[str, Any]:
    at = now_iso()
    entries = []
    for shard in range(jobstore.PENDING_SHARDS):
        resp = db.platform_table().query(
            IndexName="gsi1",
            KeyConditionExpression=Key("gsi1pk").eq(f"JOBPENDING#{shard}"),
            ScanIndexForward=True,
            Limit=limit,
        )
        for entry in resp.get("Items", []):
            parts = _split(entry.get("gsi1sk", ""), 4)
            if parts and parts[1] <= at and entry.get("account_id") == parts[2]:
                entries.append(parts)
    entries.sort()  # (rank, not_before, account, job): deterministic, highest priority first
    settings_cache: dict[str, dict[str, Any]] = {}
    policy_cache: dict[tuple[str, str], dict[str, Any]] = {}
    dispatched, skipped = [], []
    for _rank, _not_before, account_id, job_id in entries[:limit]:
        if account_id not in settings_cache:
            settings_cache[account_id] = bridge.get_settings(account_id)
        settings = settings_cache[account_id]
        if not settings.get("automatic_dispatch_enabled") or account_reasons(settings):
            continue
        job = jobstore.find_job(account_id, job_id)
        if job is None or job.get("status") not in ("queued", "scheduled") or job.get("host_id"):
            continue
        key = (account_id, job["project_id"])
        if key not in policy_cache:
            policy_cache[key] = bridge.get_project_policy(account_id, job["project_id"])
        if not policy_cache[key].get("automatic_dispatch_enabled"):
            continue
        try:
            dispatch.dispatch_item(account_id, job, AUTO_DISPATCH_ACTOR)
            dispatched.append(job_id)
        except ApiError as err:
            skipped.append({"job_id": job_id, "code": err.code})
    return {"dispatched": dispatched, "skipped": skipped}


def _rules_due() -> dict[str, Any]:
    """Workflow-rule outbox replay, retries and lease reconciliation (``rules.runner.run_due``)."""
    from rules import runner

    return runner.run_due()


def run(event: Any = None, context: Any = None) -> dict[str, Any]:
    """Scheduled entry point (EventBridge, every minute)."""
    result: dict[str, Any] = {}
    for name, step in (
        ("leases", evaluate_leases),
        ("expired", expire_waiting),
        ("auto_dispatch", auto_dispatch),
        ("rules", _rules_due),
    ):
        try:
            result[name] = step()
        except Exception as exc:  # each step is independent
            log(logger, logging.ERROR, "maintenance step failed", step=name, error=type(exc).__name__)
            result[name] = {"error": type(exc).__name__}
    return result


handler = run
ROUTES: dict = {}
