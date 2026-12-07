"""AI report schedules (§24): per-account opt-in configuration, due-period computation, claims and the
``ai.report_ready`` notification. The scheduler Lambda (``ai_api/pm_scheduler.py``) drives it.

Scheduled reports are **off three times by default**:

1. Platform flag ``PML_AI_SCHEDULED_REPORTS_ENABLED`` (build environment, default false). While false (or while
   ``PML_AI_ENABLED`` is false) the ``ai`` stack creates no schedule rule and no scheduler function, and an account
   cannot turn its schedule on (409 ``ai_scheduled_reports_unavailable``).
2. The account's report schedule (``enabled``, default false).
3. The engine's per-account ``scheduled_enabled`` AI setting (default false); without it the engine refuses runs
   with ``trigger="scheduled"`` (the scheduler records the skip instead of trying).

Storage (platform table, account-scoped):

=========================================  =======================================================================
pk = ACCT#<account_id>#AIPM, sk            item
=========================================  =======================================================================
REPORTSCHED                                the schedule (versioned). While enabled it carries the sparse index keys
                                           ``gsi1pk = AIPMSCHED#<shard>``, ``gsi1sk = <account_id>`` so the scheduler
                                           finds opted-in accounts with a bounded Query (never a Scan)
REPORTRUN#<period>#<report_type>#<scope>   claim + record of one scheduled report per period (conditional put:
                                           at most one per period, so overlapping ticks never duplicate);
                                           ``status`` enqueued | skipped | failed, ``reason``, ``run_id``,
                                           ``timezone_fallback`` when the period was computed in UTC; TTL 60 d
=========================================  =======================================================================
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from typing import Any

from botocore.exceptions import ClientError

from shared import db
from shared.errors import ApiError, conflict, validation_error
from shared.timeutil import iso, now, now_iso

SCHEDULE_SK = "REPORTSCHED"
RUN_PREFIX = "REPORTRUN#"
GSI_PREFIX = "AIPMSCHED#"
SHARDS = 4
CLAIM_TTL_DAYS = 60
MAX_ENTRIES = 10
HISTORY_LIMIT = 30
TZ_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]{0,30}(/[A-Za-z0-9_+\-]{1,30}){0,2}$")
PROJECT_RE = re.compile(r"^prj_[0-9a-z]{26}$")
TRUE_VALUES = frozenset({"true", "1", "yes", "on"})

PROJECT_REPORT_TYPES = (
    "daily_summary",
    "morning_plan",
    "end_of_day",
    "weekly_project",
    "weekly_quality",
    "weekly_qa",
    "agent_productivity",
    "release_readiness",
)
ACCOUNT_REPORT_TYPES = ("cross_project_executive",)
REPORT_TYPES = PROJECT_REPORT_TYPES + ACCOUNT_REPORT_TYPES
REPORT_LABELS = {
    "daily_summary": "Daily development summary",
    "morning_plan": "Morning development plan",
    "end_of_day": "End-of-day report",
    "weekly_project": "Weekly project report",
    "weekly_quality": "Weekly engineering quality report",
    "weekly_qa": "Weekly QA report",
    "agent_productivity": "Agent productivity summary",
    "release_readiness": "Release readiness report",
    "cross_project_executive": "Cross-project executive report",
}
CADENCES = ("daily", "weekly")
DEFAULT_SCHEDULE: dict[str, Any] = {
    "enabled": False,
    "timezone": "UTC",
    "hour": 7,
    "weekday": 0,  # Monday (weekly reports)
    "notify": True,
    "entries": [],
    "version": 0,
}
FIELDS = ("enabled", "timezone", "hour", "weekday", "notify", "entries")


def partition(account_id: str) -> str:
    return f"ACCT#{account_id}#AIPM"


def shard(account_id: str) -> int:
    return sum(account_id.encode()) % SHARDS


def platform_enabled() -> bool:
    """True only when both the AI platform flag and the scheduled-reports flag are on."""

    def flag(name: str) -> bool:
        return (os.environ.get(name) or "").strip().lower() in TRUE_VALUES

    return flag("PML_AI_ENABLED") and flag("PML_AI_SCHEDULED_REPORTS_ENABLED")


def feature_for(report_type: str) -> tuple[str, dict[str, Any]]:
    """The AI feature and run input of a report type."""
    if report_type in ACCOUNT_REPORT_TYPES:
        return "pm.portfolio", {"mode": "executive_report"}
    return "pm.report", {"report_type": report_type}


# ---------------------------------------------------------------- time zones and periods


def zone(name: str):
    """``UTC`` always works; other IANA names need the runtime's time zone database (the Lambda functions bundle no
    ``tzdata`` package: they rely on the runtime's system database). Raises ``ValueError`` when the name cannot be
    resolved. The schedule API validates with this same lookup, so it only accepts zones the runtime can resolve."""
    if name == "UTC":
        return UTC
    if not isinstance(name, str) or not TZ_RE.match(name):
        raise ValueError(name)
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(name) from exc


def resolve_zone(name: Any) -> tuple[Any, bool]:
    """``(tzinfo, fallback)`` for a scheduler tick: never raises. A zone that cannot be resolved (time zone database
    missing on the runtime, or a stored name that is no longer known) falls back to UTC with ``fallback=True``."""
    try:
        return zone(name), False
    except Exception:  # a broken tz lookup must never stop the tick
        return UTC, True


def due_period(schedule: dict[str, Any], cadence: str, at: datetime, tz: Any = None) -> str | None:
    """The period key (``YYYY-MM-DD`` or ``YYYY-Www``) whose scheduled time has passed at ``at``, else None.

    Daily: the local date once local time reaches ``hour``. Weekly: the ISO week once local time reaches ``weekday``
    at ``hour``. Hourly ticks retry a period until it has a claim, so a missed tick is caught up within the period.
    ``tz`` is the resolved zone (``resolve_zone``); by default the schedule's zone, with the UTC fallback.
    """
    if tz is None:
        tz, _ = resolve_zone(str(schedule.get("timezone") or "UTC"))
    local = at.astimezone(tz)
    hour = int(schedule.get("hour") or 0)
    if cadence == "daily":
        return local.date().isoformat() if local.hour >= hour else None
    weekday = int(schedule.get("weekday") or 0)
    if (local.weekday(), local.hour) < (weekday, hour):
        return None
    year, week, _ = local.isocalendar()
    return f"{year}-W{week:02d}"


# ---------------------------------------------------------------- read / write


def _load(account_id: str) -> dict[str, Any] | None:
    item = (
        db.platform_table()
        .get_item(Key={"pk": partition(account_id), "sk": SCHEDULE_SK}, ConsistentRead=True)
        .get("Item")
    )
    if item and item.get("account_id") != account_id:
        return None
    return item


def stored(account_id: str) -> dict[str, Any]:
    item = _load(account_id) or {}
    out = {k: item.get(k, v) for k, v in DEFAULT_SCHEDULE.items()}
    out["hour"], out["weekday"], out["version"] = int(out["hour"]), int(out["weekday"]), int(out["version"])
    out["entries"] = [dict(e) for e in out["entries"] or []]
    for key in ("updated_at", "updated_by"):
        if item.get(key):
            out[key] = item[key]
    return out


def history(account_id: str, limit: int = HISTORY_LIMIT) -> list[dict[str, Any]]:
    from boto3.dynamodb.conditions import Key

    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(partition(account_id)) & Key("sk").begins_with(RUN_PREFIX),
        ScanIndexForward=False,
        Limit=limit,
    )
    keys = ("period", "report_type", "project_id", "status", "reason", "run_id", "at", "feature", "timezone_fallback")
    return [{k: i.get(k) for k in keys} for i in resp.get("Items", []) if i.get("account_id") == account_id]


def public(account_id: str) -> dict[str, Any]:
    from ai_engine.settings import get_settings

    settings = get_settings(account_id)
    out = stored(account_id)
    out["platform_enabled"] = platform_enabled()
    out["scheduled_ai_enabled"] = bool(settings.get("scheduled_enabled"))
    out["ai_enabled"] = bool(settings.get("effective_enabled"))
    out["report_types"] = [
        {"report_type": t, "label": REPORT_LABELS[t], "scope": "account" if t in ACCOUNT_REPORT_TYPES else "project"}
        for t in REPORT_TYPES
    ]
    out["history"] = history(account_id)
    out["notes"] = [
        "Scheduled reports are opt-in: the platform must allow them, this schedule must be enabled and scheduled AI "
        "must be enabled in AI settings.",
        "Every scheduled report is an AI run: it needs AI enabled, a route and budget like any other run; a run that "
        "would exceed an AI budget is skipped and recorded.",
        "Reports can always be generated on demand.",
    ]
    return out


def _validate(payload: Any, current: dict[str, Any], account_id: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ApiError(400, "invalid_request", "The request body must be a JSON object.")
    unknown = set(payload) - set(FIELDS) - {"version"}
    issues: list[dict[str, str]] = [{"field": k, "issue": "unknown field"} for k in sorted(unknown)]
    out = {k: current[k] for k in FIELDS}
    for name in ("enabled", "notify"):
        if name in payload:
            if not isinstance(payload[name], bool):
                issues.append({"field": name, "issue": "must be true or false"})
            else:
                out[name] = payload[name]
    for name, low, high in (("hour", 0, 23), ("weekday", 0, 6)):
        if name in payload:
            value = payload[name]
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                issues.append({"field": name, "issue": f"must be an integer between {low} and {high}"})
            else:
                out[name] = value
    if "timezone" in payload:
        tz = payload["timezone"]
        try:
            if not isinstance(tz, str) or not TZ_RE.match(tz):
                raise ValueError(tz)
            zone(tz)
            out["timezone"] = tz
        except ValueError:
            issues.append({"field": "timezone", "issue": "must be an IANA time zone name such as UTC or Europe/Berlin"})
    if "entries" in payload:
        out["entries"] = _entries(payload["entries"], issues, account_id)
    if issues:
        raise validation_error(issues)
    return out


def _entries(value: Any, issues: list[dict[str, str]], account_id: str) -> list[dict[str, Any]]:
    from projects.service import get_project

    if not isinstance(value, list) or len(value) > MAX_ENTRIES:
        issues.append({"field": "entries", "issue": f"must be a list of at most {MAX_ENTRIES} report entries"})
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()
    for idx, entry in enumerate(value):
        where = f"entries[{idx}]"
        if not isinstance(entry, dict) or set(entry) - {"report_type", "project_id", "cadence"}:
            issues.append({"field": where, "issue": "must be {report_type, project_id, cadence}"})
            continue
        rtype, pid, cadence = entry.get("report_type"), entry.get("project_id"), entry.get("cadence")
        if rtype not in REPORT_TYPES:
            issues.append({"field": f"{where}.report_type", "issue": "unknown report type"})
            continue
        if cadence not in CADENCES:
            issues.append({"field": f"{where}.cadence", "issue": "must be daily or weekly"})
            continue
        if rtype in ACCOUNT_REPORT_TYPES:
            if pid is not None:
                issues.append({"field": f"{where}.project_id", "issue": "must be null for an account-wide report"})
                continue
        else:
            if not isinstance(pid, str) or not PROJECT_RE.match(pid):
                issues.append({"field": f"{where}.project_id", "issue": "a project report needs a project"})
                continue
            try:
                get_project(account_id, pid)  # 404 for unknown and foreign projects alike
            except ApiError:
                issues.append({"field": f"{where}.project_id", "issue": "unknown project"})
                continue
        if (rtype, pid) in seen:
            issues.append({"field": where, "issue": "duplicate report entry"})
            continue
        seen.add((rtype, pid))
        out.append({"report_type": rtype, "project_id": pid, "cadence": cadence})
    return out


def update(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    current = stored(account_id)
    if isinstance(payload, dict) and "version" in payload and payload["version"] != current["version"]:
        raise conflict("The report schedule was changed elsewhere. Reload and retry.", "version_conflict")
    values = _validate(payload, current, account_id)
    if values["enabled"] and not platform_enabled():
        raise ApiError(
            409,
            "ai_scheduled_reports_unavailable",
            "Scheduled AI reports are not available on this platform (PML_AI_SCHEDULED_REPORTS_ENABLED is off). "
            "Reports can still be generated on demand.",
        )
    if values["enabled"] and not values["entries"]:
        raise validation_error([{"field": "entries", "issue": "add at least one report before enabling the schedule"}])
    version = current["version"]
    item: dict[str, Any] = {
        "pk": partition(account_id),
        "sk": SCHEDULE_SK,
        "account_id": account_id,
        **values,
        "version": version + 1,
        "updated_at": now_iso(),
        "updated_by": str(actor)[:200],
    }
    if values["enabled"]:  # sparse index entry: only opted-in accounts are visible to the scheduler
        item["gsi1pk"] = f"{GSI_PREFIX}{shard(account_id)}"
        item["gsi1sk"] = account_id
    try:
        db.platform_table().put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(sk) OR #v = :v",
            ExpressionAttributeNames={"#v": "version"},
            ExpressionAttributeValues={":v": version},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict("The report schedule was changed elsewhere. Reload and retry.", "version_conflict") from exc
        raise
    from activity.service import record_audit

    record_audit(
        account_id,
        actor,
        "ai.pm.report_schedule.updated",
        "ai_report_schedule",
        account_id,
        {"enabled": values["enabled"], "entries": len(values["entries"]), "notify": values["notify"]},
    )
    return public(account_id)


# ---------------------------------------------------------------- claims (one scheduled report per period)


def claim_sk(period: str, report_type: str, project_id: str | None) -> str:
    return f"{RUN_PREFIX}{period}#{report_type}#{project_id or 'ACCOUNT'}"


def claim(
    account_id: str,
    period: str,
    entry: dict[str, Any],
    feature: str,
    timezone_fallback: dict[str, str] | None = None,
) -> bool:
    """Conditional put: False when this period's report was already claimed (by this or an overlapping tick).
    ``timezone_fallback`` (``{"configured", "used"}``) records that the period was computed in UTC because the
    schedule's zone could not be resolved; it is part of the history entry."""
    at = now()
    try:
        db.platform_table().put_item(
            Item={
                **({"timezone_fallback": timezone_fallback} if timezone_fallback else {}),
                "pk": partition(account_id),
                "sk": claim_sk(period, entry["report_type"], entry.get("project_id")),
                "account_id": account_id,
                "period": period,
                "report_type": entry["report_type"],
                "project_id": entry.get("project_id"),
                "feature": feature,
                "status": "claimed",
                "at": iso(at),
                "expires_at": int(at.timestamp()) + CLAIM_TTL_DAYS * 86400,
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


def record(account_id: str, period: str, entry: dict[str, Any], status: str, reason: str | None, run_id=None):
    db.platform_table().update_item(
        Key={"pk": partition(account_id), "sk": claim_sk(period, entry["report_type"], entry.get("project_id"))},
        UpdateExpression="SET #s = :s, reason = :r, run_id = :run, recorded_at = :at",
        ConditionExpression="account_id = :a",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": status, ":r": reason, ":run": run_id, ":at": now_iso(), ":a": account_id},
    )


def release(account_id: str, period: str, entry: dict[str, Any]) -> None:
    """Drop a claim after a transient refusal so a later tick in the same period retries."""
    db.platform_table().delete_item(
        Key={"pk": partition(account_id), "sk": claim_sk(period, entry["report_type"], entry.get("project_id"))}
    )


# ---------------------------------------------------------------- notification (worker, on_result)


def report_ready(outcome, *, title: str) -> dict[str, Any] | None:
    """One ``ai.report_ready`` notification for a *scheduled* report run whose schedule has ``notify`` on.
    User-requested reports do not notify (the user is looking at them)."""
    from ai_engine import runs

    item = runs.get_item(outcome.account_id, outcome.run_id) or {}
    if item.get("trigger") != "scheduled":
        return None
    if not stored(outcome.account_id).get("notify"):
        return {"notified": False}
    from notifications.store import notify

    label = "Simulated report" if outcome.simulated else "AI report"
    result = notify(
        outcome.account_id,
        "ai.report_ready",
        "info",
        f"{label} ready: {title}"[:300],
        body="A scheduled AI report was generated. AI output is advisory; check the cited evidence.",
        project_id=outcome.project_id,
        link=f"/ai/pm/reports?run={outcome.run_id}",
        idempotency_key=f"ai-report:{outcome.run_id}",
        origin="system",
    )
    return {"notified": result is not None}
