"""Scheduled AI reports (§24): the hourly EventBridge tick of the ``ai`` stack (only deployed when
``PML_AI_ENABLED=true`` **and** ``PML_AI_SCHEDULED_REPORTS_ENABLED=true``).

Per tick (bounded): find opted-in accounts through the sparse ``gsi1`` entries of their report schedules
(``AIPMSCHED#<shard>``; Query only, never a Scan), re-read each schedule from the account's own partition, and for
every report entry whose period is due and not yet claimed:

1. claim the period (conditional put — overlapping ticks or retries can never produce a second report);
2. skip and record when AI is off for the platform or the account, when the account has not enabled scheduled AI,
   or when an applicable AI budget (account day/month, feature, project) has no money left;
3. otherwise enqueue the report run through the engine (``trigger="scheduled"``, idempotency key per period), which
   applies every engine check again (feature allows scheduling, route, budget pre-check, per-account concurrency).

Transient refusals (per-account concurrency cap, queue unavailable) release the claim so a later tick in the same
period retries; other refusals are recorded as ``failed`` with the error code. Nothing here calls a provider or
executes anything: the AI worker runs the queued report like any other run.

Environment: ``PLATFORM_TABLE``, ``PML_ENVIRONMENT``, ``PML_AI_ENABLED``, ``PML_AI_SCHEDULED_REPORTS_ENABLED``,
``PML_AI_BEDROCK_ENABLED``, ``PML_AI_QUEUE_URL``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from boto3.dynamodb.conditions import Key

from ai_features import _pm_schedule as schedule
from shared import db
from shared.logs import get_logger, log
from shared.timeutil import now

logger = get_logger("ai_pm_scheduler")
MAX_ACCOUNTS_PER_TICK = 200
MAX_RUNS_PER_TICK = 100
TRANSIENT_CODES = frozenset({"ai_concurrency_limit", "service_unavailable", "ai_queue_unavailable"})
ACTOR = "scheduler:ai-reports"


@dataclass
class Tick:
    at: datetime
    accounts: int = 0
    enqueued: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    failed: dict[str, int] = field(default_factory=dict)
    retry_later: int = 0
    timezone_fallbacks: int = 0

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def fail(self, reason: str) -> None:
        self.failed[reason] = self.failed.get(reason, 0) + 1

    def summary(self) -> dict[str, Any]:
        return {
            "accounts": self.accounts,
            "enqueued": self.enqueued,
            "skipped": self.skipped,
            "failed": self.failed,
            "retry_later": self.retry_later,
            "timezone_fallbacks": self.timezone_fallbacks,
        }


def opted_in_accounts(limit: int = MAX_ACCOUNTS_PER_TICK) -> list[str]:
    """Account ids with an enabled schedule (sparse index; bounded)."""
    out: list[str] = []
    for shard in range(schedule.SHARDS):
        kwargs: dict[str, Any] = {
            "IndexName": "gsi1",
            "KeyConditionExpression": Key("gsi1pk").eq(f"{schedule.GSI_PREFIX}{shard}"),
            "Limit": 100,
        }
        while len(out) < limit:
            resp = db.platform_table().query(**kwargs)
            for item in resp.get("Items", []):
                account_id = item.get("account_id")
                if isinstance(account_id, str) and item.get("gsi1sk") == account_id and account_id not in out:
                    out.append(account_id)
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return out[:limit]


def budget_block(account_id: str, feature: str, project_id: str | None) -> str | None:
    """'budget_exhausted' when an applicable AI budget bucket has no money left (limits set and spent)."""
    from ai_engine import budgets

    status = budgets.status(account_id)

    def empty(view: dict[str, Any]) -> bool:
        return any(
            view[period]["limit_usd"] is not None and (view[period]["remaining_usd"] or 0) <= 0
            for period in ("day", "month")
        )

    if empty(status["account"]):
        return "budget_exhausted"
    for view in status.get("scoped") or []:
        applies = (view["scope"] == "feature" and view["owner"] == feature) or (
            view["scope"] == "project" and project_id and view["owner"] == project_id
        )
        if applies and empty(view):
            return "budget_exhausted"
    return None


def account_block(account_id: str) -> str | None:
    from ai_engine.settings import get_settings

    settings = get_settings(account_id)
    if not settings.get("effective_enabled"):
        return "ai_disabled"
    if not settings.get("scheduled_enabled"):
        return "scheduled_ai_disabled"
    return None


def run_account(account_id: str, tick: Tick) -> None:
    item = schedule._load(account_id)
    if not item or not item.get("enabled"):
        return
    sched = schedule.stored(account_id)
    configured = str(sched.get("timezone") or "UTC")
    tz, fell_back = schedule.resolve_zone(configured)
    fallback = {"configured": configured[:64], "used": "UTC"} if fell_back else None
    if fell_back:  # never crash or stop the schedule: compute periods in UTC and record it in the history
        tick.timezone_fallbacks += 1
        log(logger, logging.WARNING, "ai report schedule timezone fallback", used="UTC")
    checked = False  # the account's settings are read once per account, only when something is due
    blocked: str | None = None
    for entry in sched["entries"]:
        if tick.enqueued >= MAX_RUNS_PER_TICK:
            tick.retry_later += 1
            continue
        period = schedule.due_period(sched, entry["cadence"], tick.at, tz)
        if period is None:
            continue
        feature, run_input = schedule.feature_for(entry["report_type"])
        if not schedule.claim(account_id, period, entry, feature, fallback):
            continue  # already handled in this period
        if not checked:
            blocked, checked = account_block(account_id), True
        reason = blocked or budget_block(account_id, feature, entry.get("project_id"))
        if reason:
            schedule.record(account_id, period, entry, "skipped", reason)
            tick.skip(reason)
            continue
        _enqueue(account_id, period, entry, feature, run_input, tick)


def _enqueue(account_id: str, period: str, entry: dict, feature: str, run_input: dict, tick: Tick) -> None:
    from ai_engine.runs import enqueue_run
    from shared.errors import ApiError

    key = f"pmreport:{period}:{entry['report_type']}:{entry.get('project_id') or 'account'}"
    try:
        run = enqueue_run(
            account_id,
            actor=ACTOR,
            feature=feature,
            input={**run_input, **({"period_label": period} if feature == "pm.report" else {})},
            project_id=entry.get("project_id"),
            idempotency_key=key,
            trigger="scheduled",
        )
    except ApiError as err:  # AiEngineError is an ApiError
        code = getattr(err, "code", "error")
        if code in TRANSIENT_CODES or err.status == 503:
            schedule.release(account_id, period, entry)
            tick.retry_later += 1
            return
        schedule.record(account_id, period, entry, "failed", code)
        tick.fail(code)
        return
    schedule.record(account_id, period, entry, "enqueued", None, run.get("run_id"))
    tick.enqueued += 1


def run_tick(at: datetime | None = None) -> dict[str, Any]:
    tick = Tick(at or now())
    if not schedule.platform_enabled():
        log(logger, logging.INFO, "ai report schedule disabled")
        return {"disabled": True, **tick.summary()}
    for account_id in opted_in_accounts():
        tick.accounts += 1
        try:
            run_account(account_id, tick)
        except Exception as exc:  # one account never stops the others
            tick.fail(type(exc).__name__)
            logger.exception("ai report schedule account failed", extra={"fields": {"error": type(exc).__name__}})
    summary = tick.summary()
    log(logger, logging.INFO, "ai report schedule tick", **{k: v for k, v in summary.items() if k != "skipped"})
    return {"disabled": False, **summary}


def handler(event, context):
    return run_tick()
