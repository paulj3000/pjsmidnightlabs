"""Remote execution cost budgets (v0.5.1): limits, atomic reservations, settlement and usage enforcement.

Scope and honesty rules (owner requirement):

* Every amount carries a **cost kind**: ``provider_reported`` (the provider itself reported the cost),
  ``estimated`` (a reservation or an estimate, never exact), ``subscription`` (flat-rate plan; no per-job
  cost exists) or ``unknown``. Reported and estimated spend are stored and shown in separate fields.
* Monetary *hard* enforcement exists only where the provider reports cost while running or at completion
  (``provider_reported``); everything else is a reservation-based estimate. Overshoot is possible between two
  lease renewals and when the provider reports cost only at the end (see ``docs/orchestrator/budgets.md``).

Budgets: per job (``max_cost_usd`` / ``max_tokens`` / ``max_duration_seconds`` from the agent and execution
profiles), per agent profile (daily / monthly), per project (daily / monthly) and per account (daily /
monthly). Day and month buckets are **UTC** calendar days (``YYYY-MM-DD``) and months (``YYYY-MM``); a job's
spend is attributed to the buckets of the moment its reservation was made (the claim), also when it settles
after midnight.

Storage (``ACCT#<a>#BUDGET``):

==============================================  ===========================================================
sk                                              item
==============================================  ===========================================================
SETTINGS                                        account budget settings (versioned)
PROJPOLICY#<project_id>                         project budget policy (versioned)
AGENTLIMIT#<agent_profile_id>                   agent profile spending limits (versioned)
CTR#D#<YYYY-MM-DD>#<scope>#<owner_id>           daily counter (scope: account | project | agent_profile)
CTR#M#<YYYY-MM>#<scope>#<owner_id>              monthly counter
RES#<job_id>#<attempt:04d>                      reservation of one job attempt (active → settled | released)
EVT#<ulid>                                      budget event (TTL 90 days)
GUARD#<counter sk>#<threshold>                  "threshold already notified" guard (TTL with the counter)
==============================================  ===========================================================

Counter fields: ``committed_usd`` (open reservations + settled spend; the value limits are checked against),
``reserved_usd`` (open reservations, estimated), ``spent_provider_reported_usd``, ``spent_estimated_usd``,
``jobs_reserved``, ``jobs_settled``, ``jobs_released``, ``jobs_subscription``, ``jobs_unknown``,
``tokens_reported``.

Atomicity: the claim transaction (``claims.try_claim``) carries one conditional ``ADD`` per counter
(``committed_usd <= limit - amount``) plus the reservation put, so concurrent claims can never commit more
than a shared budget. Settlement is one transaction conditioned on the reservation still being ``active``,
so a duplicate completion (or any second leave-lease transition) never counts twice.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_audit
from qa import common as qc
from qa.common import Issues
from qa.settings import plain
from shared import db
from shared.errors import ApiError, conflict, not_found
from shared.ids import ulid
from shared.logs import get_logger, log
from shared.responses import ok
from shared.timeutil import iso, parse_iso

from . import jobstore, profiles
from .clock import now, now_iso
from .common import COST_KINDS, DEFAULT_MAX_OFFLINE_SECONDS, LEASED_STATUSES, MAX_OFFLINE_SECONDS

logger = get_logger("execution.budgets")

# ---------------------------------------------------------------- cost kinds / providers

COST_KIND_LABELS = {
    "provider_reported": "Provider reported",
    "estimated": "Estimated",
    "subscription": "Subscription (no per-job cost)",
    "unknown": "Unknown",
}
# What each provider can tell us about cost. ``hard_cost_limit``: a monetary limit can be enforced from
# provider-reported numbers (still subject to the overshoot window between renewals).
PROVIDER_COST: dict[str, dict[str, Any]] = {
    "claude_code": {
        "cost_kind": "provider_reported",
        "reports_cost": "when_present",
        "reports_tokens": True,
        "hard_cost_limit": True,
        "note": "The CLI's JSON result may include a total cost; it is provider-reported only when present. "
        "Cost is usually known only at the end of a run, so a running job can overshoot until then.",
    },
    "codex": {
        "cost_kind": "estimated",
        "reports_cost": "never",
        "reports_tokens": True,
        "hard_cost_limit": False,
        "note": "Token usage may be reported; cost is not. Spend is the reservation or a host estimate.",
    },
    "copilot_cli": {
        "cost_kind": "subscription",
        "reports_cost": "never",
        "reports_tokens": False,
        "hard_cost_limit": False,
        "note": "Billed through a subscription; no per-job cost exists. Only time and output limits apply.",
    },
    "opencode": {
        "cost_kind": "estimated",
        "reports_cost": "estimated",
        "reports_tokens": True,
        "hard_cost_limit": False,
        "note": "OpenCode reports tokens and an estimated cost per model step (models.dev price catalog; zero for "
        "subscription logins, local and unpriced models). It has no native spending cap: the host stops the job "
        "when the summed estimate reaches the job's cost limit (one step may overshoot).",
    },
    "custom": {
        "cost_kind": "unknown",
        "reports_cost": "configured",
        "reports_tokens": False,
        "hard_cost_limit": False,
        "note": "Unknown unless the execution profile declares the cost kind its local command reports.",
    },
    "simulated": {
        "cost_kind": "provider_reported",
        "reports_cost": "synthetic",
        "reports_tokens": True,
        "hard_cost_limit": True,
        "simulated": True,
        "note": "Synthetic numbers reported by the simulated provider (tests and demonstrations only).",
    },
}
CANCEL_BUDGET = "budget_exhausted"
CANCEL_TIME = "time_limit"

# ---------------------------------------------------------------- settings

DEFAULT_THRESHOLDS = [50, 80, 100]
MAX_LIMIT_USD = Decimal("1000000")
MAX_JOB_ESTIMATE_USD = Decimal("10000")
DEFAULT_JOB_ESTIMATE_USD = Decimal("1")
MIN_OFFLINE_SECONDS = 60
MAX_DURATION_SECONDS = 86400
MAX_REASON = 500
EVENT_TTL_DAYS = 90
COUNTER_TTL_DAYS = 400
MAX_LOADED = 1000

DEFAULT_ACCOUNT: dict[str, Any] = {
    "daily_limit_usd": None,
    "monthly_limit_usd": None,
    "warning_thresholds": DEFAULT_THRESHOLDS,
    "require_hard_cost_limit": False,
    "default_job_estimate_usd": DEFAULT_JOB_ESTIMATE_USD,
    "max_job_duration_seconds": None,
    "max_offline_seconds": DEFAULT_MAX_OFFLINE_SECONDS,
}
DEFAULT_PROJECT: dict[str, Any] = {
    "daily_limit_usd": None,
    "monthly_limit_usd": None,
    "require_hard_cost_limit": False,
    "cost_limit_exception": False,
    "cost_limit_exception_reason": None,
    "max_job_duration_seconds": None,
}
DEFAULT_AGENT: dict[str, Any] = {"daily_limit_usd": None, "monthly_limit_usd": None}
READ_ONLY = {"version", "updated_at", "updated_by", "project_id", "agent_profile_id"}
SCOPES = ("account", "project", "agent_profile")
SCOPE_LABELS = {"account": "account", "project": "project", "agent_profile": "agent profile"}
SPENT_FIELDS = {"provider_reported": "spent_provider_reported_usd", "estimated": "spent_estimated_usd"}
EVENT_TYPES = (
    "reserved",
    "settled",
    "released",
    "threshold",
    "exhausted",
    "cancel_requested",
    "overshoot",
    "policy_exception_used",
    "policy_exception_granted",
    "policy_exception_revoked",
    "claim_refused",
)

SETTINGS_SK = "SETTINGS"
PROJPOLICY = "PROJPOLICY#"
AGENTLIMIT = "AGENTLIMIT#"
CTR = "CTR#"
RES = "RES#"
EVT = "EVT#"
GUARD = "GUARD#"
_Q = Decimal("0.000001")


def budget_pk(account_id: str) -> str:
    return f"ACCT#{account_id}#BUDGET"


# ---------------------------------------------------------------- numbers


def dec(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = Decimal(str(value)).quantize(_Q)
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() else None


def num(value: Any) -> float | None:
    """Decimal → float for JSON (``None`` stays ``None``)."""
    if value is None:
        return None
    return float(value)


def money_text(value: Any) -> str:
    return f"${float(value or 0):,.2f}"


# ---------------------------------------------------------------- cost kind


def cost_kind(provider: str | None, execution: dict[str, Any] | None = None) -> str:
    if provider == "custom" and execution and execution.get("cost_kind") in COST_KINDS:
        return str(execution["cost_kind"])
    return str(PROVIDER_COST.get(str(provider), {}).get("cost_kind", "unknown"))


def hard_enforceable(kind: str) -> bool:
    return kind == "provider_reported"


def capabilities() -> list[dict[str, Any]]:
    return [
        {
            "provider": provider,
            "cost_kind": spec["cost_kind"],
            "cost_kind_label": COST_KIND_LABELS[spec["cost_kind"]],
            "reports_cost": spec["reports_cost"],
            "reports_tokens": spec["reports_tokens"],
            "hard_cost_limit": spec["hard_cost_limit"],
            "simulated": bool(spec.get("simulated")),
            "note": spec["note"],
        }
        for provider, spec in PROVIDER_COST.items()
    ]


def job_limit_fields(agent: dict[str, Any], execution: dict[str, Any]) -> dict[str, Any]:
    """Job-level cost/token limits (stored in ``job.limits`` at creation; part of the approved execution hash)."""
    out: dict[str, Any] = {}
    costs = [dec(v) for v in (agent.get("max_cost_usd"), execution.get("max_cost_usd")) if v is not None]
    costs = [c for c in costs if c is not None]
    if costs:
        out["max_cost_usd"] = min(costs)
    if execution.get("max_tokens") is not None:
        out["max_tokens"] = int(execution["max_tokens"])
    return out


# ---------------------------------------------------------------- periods


def periods(at: datetime | None = None) -> dict[str, str]:
    at = at or now()
    return {"day": at.strftime("%Y-%m-%d"), "month": at.strftime("%Y-%m")}


def resets(at: datetime | None = None) -> dict[str, str]:
    at = at or now()
    day_start = at.replace(hour=0, minute=0, second=0, microsecond=0)
    next_day = day_start + timedelta(days=1)
    month_start = day_start.replace(day=1)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    return {"day_resets_at": iso(next_day), "month_resets_at": iso(next_month)}


def counter_sk(period_kind: str, period: str, scope: str, owner_id: str) -> str:
    return f"{CTR}{'D' if period_kind == 'day' else 'M'}#{period}#{scope}#{owner_id}"


# ---------------------------------------------------------------- stored configuration


def _stored(account_id: str, sk: str) -> dict[str, Any] | None:
    item = qc.get_item(budget_pk(account_id), sk, consistent=True)
    return item if item and item.get("account_id") == account_id else None


def _public(defaults: dict[str, Any], item: dict[str, Any] | None, **ids: Any) -> dict[str, Any]:
    out: dict[str, Any] = {**ids}
    for key, default in defaults.items():
        value = item.get(key, default) if item else default
        if isinstance(value, Decimal) and key.endswith("_usd"):
            out[key] = num(value)
        elif isinstance(value, list | tuple | set):
            out[key] = [int(v) for v in value]
        else:
            out[key] = plain(value)
    out["version"] = int((item or {}).get("version", 1))
    out["updated_at"] = (item or {}).get("updated_at")
    out["updated_by"] = (item or {}).get("updated_by")
    return out


def get_account_settings(account_id: str) -> dict[str, Any]:
    return _public(DEFAULT_ACCOUNT, _stored(account_id, SETTINGS_SK))


def get_project_policy(account_id: str, project_id: str) -> dict[str, Any]:
    return _public(DEFAULT_PROJECT, _stored(account_id, f"{PROJPOLICY}{project_id}"), project_id=project_id)


def get_agent_limits(account_id: str, agent_profile_id: str) -> dict[str, Any]:
    return _public(
        DEFAULT_AGENT, _stored(account_id, f"{AGENTLIMIT}{agent_profile_id}"), agent_profile_id=agent_profile_id
    )


def _money_field(payload: dict, name: str, issues: Issues, maximum: Decimal = MAX_LIMIT_USD) -> Any:
    """Returns ``...`` when absent, ``None`` to clear, else a Decimal."""
    if name not in payload:
        return ...
    value = payload[name]
    if value is None:
        return None
    amount = dec(value) if isinstance(value, int | float) and not isinstance(value, bool) else None
    if amount is None or amount < 0 or amount > maximum:
        issues.add(name, f"must be null or a number between 0 and {maximum}")
        return ...
    return amount


def _int_field(payload: dict, name: str, issues: Issues, low: int, high: int, *, nullable: bool = True) -> Any:
    if name not in payload:
        return ...
    value = payload[name]
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        issues.add(name, f"must be {'null or ' if nullable else ''}an integer between {low} and {high}")
        return ...
    return value


def _bool_field(payload: dict, name: str, issues: Issues) -> Any:
    if name not in payload:
        return ...
    if not isinstance(payload[name], bool):
        issues.add(name, "must be true or false")
        return ...
    return payload[name]


def _thresholds(payload: dict, issues: Issues) -> Any:
    if "warning_thresholds" not in payload:
        return ...
    value = payload["warning_thresholds"]
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= 5
        or any(isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 100 for v in value)
    ):
        issues.add("warning_thresholds", "must be 1-5 integer percentages between 1 and 100")
        return ...
    return sorted(set(value))


def _unknown(payload: dict, allowed: set[str], issues: Issues) -> None:
    for key in payload:
        if key not in allowed and key not in READ_ONLY:
            issues.add(str(key)[:64], "unknown field")


def _save(account_id: str, sk: str, stored: dict | None, changes: dict[str, Any], actor: str, label: str, **ids):
    version = int((stored or {}).get("version", 1))
    at = now_iso()
    if stored:
        sets = {k: v for k, v in changes.items() if v is not None}
        removes = [k for k, v in changes.items() if v is None]
        qc.versioned_update(
            budget_pk(account_id),
            sk,
            current_version=version,
            sets={**sets, "updated_at": at, "updated_by": actor[:200]},
            removes=removes,
            label=label,
        )
        return
    item = {
        **ids,
        **{k: v for k, v in changes.items() if v is not None},
        "pk": budget_pk(account_id),
        "sk": sk,
        "account_id": account_id,
        "version": version + 1,
        "updated_at": at,
        "updated_by": actor[:200],
    }
    try:
        db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                f"The {label} was changed by someone else. Reload and try again.", "version_conflict"
            ) from exc
        raise


def _changes(current: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for key, value in values.items():
        if value is ...:
            continue
        old = current.get(key)
        new_cmp = num(value) if isinstance(value, Decimal) else value
        if old != new_cmp:
            out[key] = value
    return out


def _check_daily_monthly(merged: dict[str, Any]) -> None:
    daily, monthly = merged.get("daily_limit_usd"), merged.get("monthly_limit_usd")
    if daily is not None and monthly is not None and float(daily) > float(monthly):
        raise ApiError(
            422,
            "validation_error",
            "Request validation failed.",
            [{"field": "daily_limit_usd", "issue": "must not exceed monthly_limit_usd"}],
        )


def update_account_settings(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = qc.body_object(payload)
    issues = Issues()
    _unknown(payload, {*DEFAULT_ACCOUNT, "expected_version"}, issues)
    expected = qc.expected_version(payload, issues)
    values = {
        "daily_limit_usd": _money_field(payload, "daily_limit_usd", issues),
        "monthly_limit_usd": _money_field(payload, "monthly_limit_usd", issues),
        "warning_thresholds": _thresholds(payload, issues),
        "require_hard_cost_limit": _bool_field(payload, "require_hard_cost_limit", issues),
        "default_job_estimate_usd": _money_field(payload, "default_job_estimate_usd", issues, MAX_JOB_ESTIMATE_USD),
        "max_job_duration_seconds": _int_field(payload, "max_job_duration_seconds", issues, 60, MAX_DURATION_SECONDS),
        "max_offline_seconds": _int_field(
            payload, "max_offline_seconds", issues, MIN_OFFLINE_SECONDS, MAX_OFFLINE_SECONDS, nullable=False
        ),
    }
    if values["default_job_estimate_usd"] is None:
        issues.add("default_job_estimate_usd", "must be a number (use 0 to reserve nothing)")
    issues.raise_if_any()
    stored = _stored(account_id, SETTINGS_SK)
    current = _public(DEFAULT_ACCOUNT, stored)
    qc.check_expected(current, expected, "budget settings")
    changes = _changes(current, values)
    _check_daily_monthly({**current, **{k: v for k, v in changes.items()}})
    if not changes:
        return current
    _save(account_id, SETTINGS_SK, stored, changes, actor, "budget settings")
    record_audit(account_id, actor, "budget.settings_updated", "budget_settings", None, {"changes": plain(changes)})
    return get_account_settings(account_id)


def update_project_policy(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    qc.require_project(account_id, project_id)
    payload = qc.body_object(payload)
    issues = Issues()
    _unknown(payload, {*DEFAULT_PROJECT, "expected_version"}, issues)
    expected = qc.expected_version(payload, issues)
    values: dict[str, Any] = {
        "daily_limit_usd": _money_field(payload, "daily_limit_usd", issues),
        "monthly_limit_usd": _money_field(payload, "monthly_limit_usd", issues),
        "require_hard_cost_limit": _bool_field(payload, "require_hard_cost_limit", issues),
        "cost_limit_exception": _bool_field(payload, "cost_limit_exception", issues),
        "max_job_duration_seconds": _int_field(payload, "max_job_duration_seconds", issues, 60, MAX_DURATION_SECONDS),
        "cost_limit_exception_reason": ...,
    }
    if "cost_limit_exception_reason" in payload:
        values["cost_limit_exception_reason"] = qc.text(
            payload, "cost_limit_exception_reason", MAX_REASON, issues, multiline=True
        )
    issues.raise_if_any()
    sk = f"{PROJPOLICY}{project_id}"
    stored = _stored(account_id, sk)
    current = _public(DEFAULT_PROJECT, stored, project_id=project_id)
    qc.check_expected(current, expected, "project budget policy")
    changes = _changes(current, values)
    merged = {**current, **changes}
    _check_daily_monthly(merged)
    if merged.get("cost_limit_exception") and not merged.get("cost_limit_exception_reason"):
        raise ApiError(
            422,
            "validation_error",
            "Request validation failed.",
            [{"field": "cost_limit_exception_reason", "issue": "required when cost_limit_exception is true"}],
        )
    if changes.get("cost_limit_exception") is False:
        changes["cost_limit_exception_reason"] = None
    if not changes:
        return current
    _save(account_id, sk, stored, changes, actor, "project budget policy", project_id=project_id)
    record_audit(
        account_id,
        actor,
        "budget.project_policy_updated",
        "project_budget_policy",
        project_id,
        {"changes": plain(changes)},
    )
    if "cost_limit_exception" in changes:
        granted = bool(changes["cost_limit_exception"])
        action = "budget.policy_exception_granted" if granted else "budget.policy_exception_revoked"
        record_audit(
            account_id,
            actor,
            action,
            "project_budget_policy",
            project_id,
            {"reason": merged.get("cost_limit_exception_reason") if granted else None},
        )
        _event(
            account_id,
            "policy_exception_granted" if granted else "policy_exception_revoked",
            scope="project",
            owner_id=project_id,
            project_id=project_id,
            actor=actor,
            message=(merged.get("cost_limit_exception_reason") or "") if granted else "exception revoked",
        )
    elif changes.get("cost_limit_exception_reason") and merged.get("cost_limit_exception"):
        record_audit(
            account_id,
            actor,
            "budget.policy_exception_granted",
            "project_budget_policy",
            project_id,
            {"reason": merged.get("cost_limit_exception_reason")},
        )
    return get_project_policy(account_id, project_id)


def update_agent_limits(account_id: str, agent_profile_id: str, payload: Any, actor: str) -> dict[str, Any]:
    profiles.get_agent_profile(account_id, agent_profile_id)  # 404 for other accounts' profiles
    payload = qc.body_object(payload)
    issues = Issues()
    _unknown(payload, {*DEFAULT_AGENT, "expected_version"}, issues)
    expected = qc.expected_version(payload, issues)
    values = {
        "daily_limit_usd": _money_field(payload, "daily_limit_usd", issues),
        "monthly_limit_usd": _money_field(payload, "monthly_limit_usd", issues),
    }
    issues.raise_if_any()
    sk = f"{AGENTLIMIT}{agent_profile_id}"
    stored = _stored(account_id, sk)
    current = _public(DEFAULT_AGENT, stored, agent_profile_id=agent_profile_id)
    qc.check_expected(current, expected, "agent profile budget")
    changes = _changes(current, values)
    _check_daily_monthly({**current, **changes})
    if not changes:
        return current
    _save(account_id, sk, stored, changes, actor, "agent profile budget", agent_profile_id=agent_profile_id)
    record_audit(
        account_id, actor, "budget.agent_limits_updated", "agent_profile", agent_profile_id, {"changes": plain(changes)}
    )
    return get_agent_limits(account_id, agent_profile_id)


# ---------------------------------------------------------------- plan (what a claim would reserve)


def _cached(cache: dict[str, Any], key: str, loader):
    if key not in cache:
        cache[key] = loader()
    return cache[key]


def _effective(account_id: str, job: dict[str, Any], cache: dict[str, Any] | None = None) -> dict[str, Any]:
    cache = cache if cache is not None else {}
    settings = _cached(cache, "budget:settings", lambda: get_account_settings(account_id))
    policy = _cached(
        cache, f"budget:policy:{job['project_id']}", lambda: get_project_policy(account_id, job["project_id"])
    )
    agent_id = job.get("agent_profile_id") or ""
    agent = _cached(cache, f"budget:agent:{agent_id}", lambda: get_agent_limits(account_id, agent_id))
    execution = _cached(
        cache,
        f"exec:{job.get('execution_profile_id')}",
        lambda: profiles.find_execution_profile(account_id, job.get("execution_profile_id")),
    )
    return {"settings": settings, "policy": policy, "agent": agent, "execution": execution}


def effective_limits(account_id: str, job: dict[str, Any], cache: dict[str, Any] | None = None) -> dict[str, Any]:
    """The ``limits`` object of the job assignment (contract §limits)."""
    eff = _effective(account_id, job, cache)
    base = plain(dict(job.get("limits") or {}))
    durations = [
        int(base.get("max_duration_seconds") or profiles.DEFAULT_DURATION_SECONDS),
        eff["settings"].get("max_job_duration_seconds"),
        eff["policy"].get("max_job_duration_seconds"),
    ]
    attempt = int(job.get("attempt", 0))
    max_cost = base.get("max_cost_usd")
    max_tokens = base.get("max_tokens")
    return {
        "max_duration_seconds": int(min(int(d) for d in durations if d)),
        "max_offline_seconds": int(eff["settings"].get("max_offline_seconds") or DEFAULT_MAX_OFFLINE_SECONDS),
        "max_output_bytes": int(base.get("max_output_bytes") or profiles.DEFAULT_OUTPUT_BYTES),
        "max_tokens": int(max_tokens) if max_tokens is not None else None,
        "max_cost_usd": float(max_cost) if max_cost is not None else None,
        "cost_enforcement": cost_kind(job.get("provider"), eff["execution"]),
        "budget_reservation_id": reservation_id(job["job_id"], attempt) if attempt else None,
    }


def assignment_limits(account_id: str, job: dict[str, Any]) -> dict[str, Any]:
    """Fail-safe wrapper for the claim response: never breaks a claim (falls back to the stored limits)."""
    try:
        return effective_limits(account_id, job)
    except Exception as exc:
        log(logger, logging.ERROR, "assignment limits failed", job_id=job.get("job_id"), error=type(exc).__name__)
        base = plain(dict(job.get("limits") or {}))
        base.setdefault("max_offline_seconds", DEFAULT_MAX_OFFLINE_SECONDS)
        base.setdefault("cost_enforcement", cost_kind(job.get("provider")))
        base.setdefault("budget_reservation_id", None)
        return base


def reservation_id(job_id: str, attempt: int) -> str:
    return f"bres_{job_id.split('_', 1)[-1]}_{int(attempt):04d}"


def reservation_sk(job_id: str, attempt: int) -> str:
    return f"{RES}{job_id}#{int(attempt):04d}"


def _hard_limit(eff: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    kind = cost_kind(job.get("provider"), eff["execution"])
    max_cost = (job.get("limits") or {}).get("max_cost_usd")
    required = bool(eff["settings"].get("require_hard_cost_limit")) or bool(
        eff["policy"].get("require_hard_cost_limit")
    )
    problems = []
    if required and not hard_enforceable(kind):
        problems.append(
            f"The provider {job.get('provider')} cannot report cost (cost kind: {kind}), so a hard monetary "
            "limit cannot be enforced."
        )
    if required and max_cost is None:
        problems.append("The job has no max_cost_usd (set it on the agent or execution profile).")
    exception = bool(eff["policy"].get("cost_limit_exception"))
    return {
        "required": required,
        "satisfied": not problems,
        "problems": problems,
        "exception": bool(problems) and exception,
        "exception_reason": eff["policy"].get("cost_limit_exception_reason") if problems and exception else None,
        "cost_kind": kind,
    }


def _amount(eff: dict[str, Any], job: dict[str, Any], kind: str) -> Decimal:
    if kind == "subscription":
        return Decimal("0").quantize(_Q)
    max_cost = dec((job.get("limits") or {}).get("max_cost_usd"))
    if max_cost is not None:
        return max_cost
    return dec(eff["settings"].get("default_job_estimate_usd")) or Decimal("0").quantize(_Q)


def _counter_specs(account_id: str, job: dict[str, Any], eff: dict[str, Any], at: datetime) -> list[dict[str, Any]]:
    per = periods(at)
    owners = (
        ("account", account_id, eff["settings"]),
        ("project", job["project_id"], eff["policy"]),
        ("agent_profile", job.get("agent_profile_id") or "none", eff["agent"]),
    )
    specs = []
    for scope, owner, limits in owners:
        for period_kind in ("day", "month"):
            limit = dec(limits.get("daily_limit_usd" if period_kind == "day" else "monthly_limit_usd"))
            specs.append(
                {
                    "scope": scope,
                    "owner_id": owner,
                    "period_kind": period_kind,
                    "period": per[period_kind],
                    "limit": limit,
                    "sk": counter_sk(period_kind, per[period_kind], scope, owner),
                }
            )
    return specs


def _label(spec: dict[str, Any]) -> str:
    period = "daily" if spec["period_kind"] == "day" else "monthly"
    return f"{SCOPE_LABELS[spec['scope']]} {period} budget (UTC {spec['period']})"


def plan(account_id: str, job: dict[str, Any], cache: dict[str, Any] | None = None) -> dict[str, Any]:
    """What a claim of ``job`` would reserve now, and every budget reason it cannot (empty = allowed)."""
    eff = _effective(account_id, job, cache)
    hard = _hard_limit(eff, job)
    kind = hard["cost_kind"]
    amount = _amount(eff, job, kind)
    specs = _counter_specs(account_id, job, eff, now())
    reasons: list[str] = []
    if hard["problems"] and not hard["exception"]:
        reasons.extend(f"A hard cost limit is required by policy: {p}" for p in hard["problems"])
    for spec in specs:
        if spec["limit"] is None:
            continue
        item = qc.get_item(budget_pk(account_id), spec["sk"], consistent=True) or {}
        committed = dec(item.get("committed_usd")) or Decimal("0")
        spec["committed"] = committed
        if committed + amount > spec["limit"]:
            reasons.append(
                f"The {_label(spec)} is exhausted: {money_text(committed)} committed (reported, estimated and "
                f"reserved) of {money_text(spec['limit'])}; this job would reserve an estimated "
                f"{money_text(amount)}."
            )
    return {"amount": amount, "cost_kind": kind, "counters": specs, "hard": hard, "reasons": reasons, "eff": eff}


def job_reasons(account_id: str, job: dict[str, Any], cache: dict[str, Any] | None = None) -> list[str]:
    """Budget reasons for dispatch preview / dispatch / claim eligibility (fail-closed on errors)."""
    try:
        return plan(account_id, job, cache)["reasons"]
    except ApiError:
        raise
    except Exception as exc:
        log(logger, logging.ERROR, "budget check failed", job_id=job.get("job_id"), error=type(exc).__name__)
        return ["The budget check could not be completed; try again."]


def check_submit(account_id: str, job: dict[str, Any]) -> None:
    """409 at submit when policy requires a hard cost limit the job/provider cannot satisfy (no exception)."""
    hard = _hard_limit(_effective(account_id, job), job)
    if hard["problems"] and not hard["exception"]:
        raise ApiError(
            409,
            "hard_cost_limit_unsupported",
            "A hard cost limit is required by the project or account budget policy, and this job cannot satisfy "
            "it. Use a provider that reports cost and set max_cost_usd, or record an audited policy exception "
            "on the project.",
            [{"reason": p} for p in hard["problems"]],
        )


# ---------------------------------------------------------------- reservation (inside the claim transaction)


def _counter_update(account_id: str, spec: dict[str, Any], adds: dict[str, Decimal | int], *, check: Decimal | None):
    names = {"#scope": "scope"}
    values: dict[str, Any] = {
        ":a": account_id,
        ":scope": spec["scope"],
        ":o": spec["owner_id"],
        ":pk": spec["period_kind"],
        ":p": spec["period"],
        ":ttl": int(now().timestamp()) + COUNTER_TTL_DAYS * 86400,
    }
    add_parts = []
    for idx, (field, amount) in enumerate(adds.items()):
        names[f"#f{idx}"] = field
        values[f":v{idx}"] = amount
        add_parts.append(f"#f{idx} :v{idx}")
    expression = (
        "SET account_id = :a, #scope = :scope, owner_id = :o, period_kind = :pk, period = :p, "
        "expires_at = if_not_exists(expires_at, :ttl)"
    )
    if spec.get("limit") is not None:
        names["#lim"] = "limit_usd"
        values[":lim"] = spec["limit"]
        expression += ", #lim = :lim"
    if add_parts:
        expression += " ADD " + ", ".join(add_parts)
    update: dict[str, Any] = {
        "TableName": jobstore.get_settings().platform_table,
        "Key": jobstore.serialize({"pk": budget_pk(account_id), "sk": spec["sk"]}),
        "UpdateExpression": expression,
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": jobstore.serialize(values),
    }
    if check is not None:
        update["ConditionExpression"] = (
            "committed_usd <= :headroom"
            if check < 0
            else "attribute_not_exists(committed_usd) OR committed_usd <= :headroom"
        )
        update["ExpressionAttributeValues"][":headroom"] = jobstore.serialize({"x": check})["x"]
    return {"Update": update}


def claim_items(account_id: str, job: dict[str, Any], attempt: int) -> list[dict[str, Any]]:
    """Transaction items that reserve the job's budget at claim (one conditional ADD per counter + the
    reservation). Appended to the claim transaction, so the claim and the reservation succeed or fail together."""
    p = plan(account_id, job)
    amount = p["amount"]
    items = []
    for spec in p["counters"]:
        check = (spec["limit"] - amount) if spec["limit"] is not None else None
        items.append(
            _counter_update(
                account_id, spec, {"committed_usd": amount, "reserved_usd": amount, "jobs_reserved": 1}, check=check
            )
        )
    hard = p["hard"]
    limits = job.get("limits") or {}
    reservation = {
        "pk": budget_pk(account_id),
        "sk": reservation_sk(job["job_id"], attempt),
        "account_id": account_id,
        "reservation_id": reservation_id(job["job_id"], attempt),
        "job_id": job["job_id"],
        "attempt": int(attempt),
        "project_id": job.get("project_id"),
        "agent_profile_id": job.get("agent_profile_id"),
        "provider": job.get("provider"),
        "cost_kind": p["cost_kind"],
        "amount_usd": amount,
        "counted_usd": amount,
        "max_cost_usd": dec(limits.get("max_cost_usd")),
        "max_tokens": limits.get("max_tokens"),
        "counters": [spec["sk"] for spec in p["counters"]],
        "status": "active",
        "reserved_at": now_iso(),
        "hard_limit_required": hard["required"],
        "policy_exception": hard["exception"],
        "policy_exception_reason": hard["exception_reason"],
        "expires_at": int(now().timestamp()) + COUNTER_TTL_DAYS * 86400,
    }
    items.append(jobstore.put_item({k: v for k, v in reservation.items() if v is not None}))
    return items


def claim_failed(codes: list[str], start: int) -> bool:
    """True when the claim transaction was cancelled by a budget item (index ``start`` and later)."""
    return any(code == "ConditionalCheckFailed" for code in codes[start:])


# ---------------------------------------------------------------- events / notifications


def _event(account_id: str, type_: str, **fields: Any) -> None:
    try:
        at = now()
        item = {
            "pk": budget_pk(account_id),
            "sk": f"{EVT}{ulid(at)}",
            "account_id": account_id,
            "type": type_,
            "at": iso(at),
            "expires_at": int(at.timestamp()) + EVENT_TTL_DAYS * 86400,
            **{k: jobstore.dynamo(v) for k, v in fields.items() if v is not None},
        }
        db.platform_table().put_item(Item=item)
    except Exception as exc:
        log(logger, logging.WARNING, "budget event not stored", type=type_, error=type(exc).__name__)


def _notify(account_id: str, type_: str, severity: str, title: str, body: str, **kw: Any) -> None:
    from notifications.store import notify

    notify(account_id, type_, severity, title, body=body, **kw)


def _guard(account_id: str, counter: str, mark: str, expires_at: int) -> bool:
    try:
        db.platform_table().put_item(
            Item={
                "pk": budget_pk(account_id),
                "sk": f"{GUARD}{counter}#{mark}",
                "account_id": account_id,
                "expires_at": expires_at,
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def check_thresholds(account_id: str, counter_sks: list[str], *, job: dict[str, Any] | None = None) -> None:
    """Warning / exhaustion notifications for the given counters (each threshold once per bucket). Never raises."""
    try:
        thresholds = get_account_settings(account_id).get("warning_thresholds") or DEFAULT_THRESHOLDS
        for sk in counter_sks:
            item = qc.get_item(budget_pk(account_id), sk, consistent=True) or {}
            limit = dec(item.get("limit_usd"))
            if limit is None:
                continue
            committed = dec(item.get("committed_usd")) or Decimal("0")
            percent = float(committed / limit * 100) if limit > 0 else (100.0 if committed > 0 else 0.0)
            if limit == 0 and committed == 0:
                continue
            spec = {
                "scope": item.get("scope"),
                "owner_id": item.get("owner_id"),
                "period_kind": item.get("period_kind"),
                "period": item.get("period"),
            }
            for threshold in sorted(int(t) for t in thresholds):
                if percent < threshold:
                    continue
                expires = int(item.get("expires_at") or 0) or int(now().timestamp()) + COUNTER_TTL_DAYS * 86400
                if not _guard(account_id, sk, str(threshold), expires):
                    continue
                exhausted = threshold >= 100
                title = f"Budget exhausted: {_label(spec)}" if exhausted else f"Budget at {threshold}%: {_label(spec)}"
                body = (
                    f"{money_text(committed)} committed of {money_text(limit)}. Committed includes provider-reported "
                    "spend, estimated spend and open reservations; estimates are not exact."
                )
                project_id = spec["owner_id"] if spec["scope"] == "project" else (job or {}).get("project_id")
                _notify(
                    account_id,
                    "budget.exhausted" if exhausted else "budget.warning",
                    "critical" if exhausted else "warning",
                    title,
                    body,
                    project_id=project_id,
                    link="/infrastructure/budgets",
                    dedupe_key=f"{sk}#{threshold}",
                )
                _event(
                    account_id,
                    "exhausted" if exhausted else "threshold",
                    scope=spec["scope"],
                    owner_id=spec["owner_id"],
                    period=spec["period"],
                    period_kind=spec["period_kind"],
                    threshold=threshold,
                    committed_usd=committed,
                    limit_usd=limit,
                    project_id=project_id,
                    job_id=(job or {}).get("job_id"),
                    message=title,
                )
    except Exception as exc:
        log(logger, logging.WARNING, "budget thresholds not checked", error=type(exc).__name__)


def after_claim(account_id: str, job: dict[str, Any]) -> None:
    res = _reservation(account_id, job["job_id"], int(job.get("attempt", 0)))
    if not res:
        return
    _event(
        account_id,
        "reserved",
        job_id=job["job_id"],
        attempt=int(job.get("attempt", 0)),
        project_id=job.get("project_id"),
        agent_profile_id=job.get("agent_profile_id"),
        cost_kind=res.get("cost_kind"),
        estimated_usd=res.get("amount_usd"),
        message=f"Reserved an estimated {money_text(res.get('amount_usd'))} ({res.get('cost_kind')}).",
    )
    if res.get("policy_exception"):
        _event(
            account_id,
            "policy_exception_used",
            job_id=job["job_id"],
            project_id=job.get("project_id"),
            message=str(res.get("policy_exception_reason") or "")[:MAX_REASON],
        )
        record_audit(
            account_id,
            "system:budgets",
            "budget.policy_exception_used",
            "job",
            job["job_id"],
            {"project_id": job.get("project_id"), "reason": res.get("policy_exception_reason")},
        )
    check_thresholds(account_id, list(res.get("counters") or []), job=job)


def refused_claim(account_id: str, job: dict[str, Any]) -> None:
    _event(
        account_id,
        "claim_refused",
        job_id=job.get("job_id"),
        project_id=job.get("project_id"),
        message="A claim was refused because a shared budget was committed concurrently.",
    )


# ---------------------------------------------------------------- usage


def parse_usage(value: Any, issues: Issues, *, renewal: bool = False) -> dict[str, Any] | None:
    """``{provider_reported?: {...numbers}, estimated?: {...numbers}, elapsed_seconds?, cost_kind?}``."""
    if value is None:
        return None
    allowed = {"provider_reported", "estimated", "elapsed_seconds", "cost_kind"}
    if not isinstance(value, dict) or set(value) - allowed:
        issues.add("usage", "must be {provider_reported?, estimated?, elapsed_seconds?, cost_kind?}")
        return None
    out: dict[str, Any] = {}
    for kind in ("provider_reported", "estimated"):
        numbers = value.get(kind)
        if numbers is None:
            continue
        if not isinstance(numbers, dict) or len(numbers) > 20:
            issues.add(f"usage.{kind}", "must be an object of at most 20 numbers")
            return None
        clean: dict[str, Any] = {}
        for name, number in numbers.items():
            if (
                not isinstance(name, str)
                or not name.replace("_", "").isalnum()
                or len(name) > 64
                or isinstance(number, bool)
                or not isinstance(number, int | float)
                or number < 0
                or number > 10**12
            ):
                issues.add(f"usage.{kind}", "keys must be simple names and values non-negative numbers")
                return None
            clean[name] = number
        out[kind] = clean
    elapsed = value.get("elapsed_seconds")
    if elapsed is not None:
        if isinstance(elapsed, bool) or not isinstance(elapsed, int | float) or not 0 <= elapsed <= 10**7:
            issues.add("usage.elapsed_seconds", "must be a non-negative number")
            return None
        out["elapsed_seconds"] = elapsed
    kind = value.get("cost_kind")
    if kind is not None:
        if kind not in COST_KINDS:
            issues.add("usage.cost_kind", "must be one of: " + ", ".join(COST_KINDS))
            return None
        out["cost_kind"] = kind
    return out


def _tokens(numbers: dict[str, Any] | None) -> int | None:
    if not numbers:
        return None
    if numbers.get("total_tokens") is not None:
        return int(numbers["total_tokens"])
    parts = [numbers.get(k) for k in ("input_tokens", "output_tokens")]
    if all(p is None for p in parts):
        return None
    return int(sum(float(p or 0) for p in parts))


def _reservation(account_id: str, job_id: str, attempt: int) -> dict[str, Any] | None:
    if attempt < 1:
        return None
    return _stored(account_id, reservation_sk(job_id, attempt))


def _reported(res: dict[str, Any], usage: dict[str, Any] | None) -> dict[str, Any]:
    """Provider-reported numbers, trusted only when the provider's cost kind is ``provider_reported``."""
    if not usage or res.get("cost_kind") != "provider_reported":
        return {}
    return plain(usage.get("provider_reported") or {})


def on_lease_renewal(
    account_id: str,
    job: dict[str, Any],
    usage: dict[str, Any] | None,
    *,
    stopping: bool = False,
    deferred: list[Callable[[], None]] | None = None,
) -> str | None:
    """Record running usage; returns ``budget_exhausted`` / ``time_limit`` when the job must be cancelled.

    ``stopping``: the job is already being cancelled; usage is still recorded, no new reason is returned.
    ``deferred``: when given, the cancel event / notification is appended to it instead of being recorded now, so
    a caller whose conditional job write can lose (and retry) records it once, only after its write succeeded.
    Recording running usage itself is retry-safe (conditioned on the reservation's ``counted_usd``)."""
    if stopping or job.get("status") == "cancelling":
        res = _reservation(account_id, job["job_id"], int(job.get("attempt", 0)))
        if res and res.get("status") == "active" and usage:
            _store_running(account_id, res, usage, dec(_reported(res, usage).get("cost_usd")))
        return None
    limits = effective_limits(account_id, job)
    reason: str | None = None
    message = ""
    started = job.get("started_at")
    if started:
        elapsed = (now() - parse_iso(started)).total_seconds()
        if usage and usage.get("elapsed_seconds") is not None:
            elapsed = max(elapsed, float(usage["elapsed_seconds"]))
        if elapsed > limits["max_duration_seconds"]:
            reason = CANCEL_TIME
            message = f"Time limit of {limits['max_duration_seconds']} s exceeded ({int(elapsed)} s)."
    res = _reservation(account_id, job["job_id"], int(job.get("attempt", 0)))
    if res and res.get("status") == "active" and usage:
        reported = _reported(res, usage)
        cost = dec(reported.get("cost_usd"))
        tokens = _tokens(reported)
        _store_running(account_id, res, usage, cost)
        max_cost = dec(limits.get("max_cost_usd"))
        if reason is None and cost is not None and max_cost is not None and cost >= max_cost:
            reason = CANCEL_BUDGET
            message = f"Provider-reported cost {money_text(cost)} reached the job limit {money_text(max_cost)}."
        max_tokens = limits.get("max_tokens")
        if reason is None and tokens is not None and max_tokens is not None and tokens >= int(max_tokens):
            reason = CANCEL_BUDGET
            message = f"Provider-reported tokens {tokens} reached the job limit {max_tokens}."
        if reason is None and cost is not None:
            over = _shared_over_limit(account_id, res)
            if over:
                reason = CANCEL_BUDGET
                message = f"The {over} is exceeded by provider-reported spend."
    if reason:
        record = functools.partial(_record_cancel, account_id, dict(job), reason, message)
        if deferred is None:
            record()
        else:
            deferred.append(record)
    return reason


def _record_cancel(account_id: str, job: dict[str, Any], reason: str, message: str) -> None:
    _event(
        account_id,
        "cancel_requested",
        job_id=job["job_id"],
        attempt=int(job.get("attempt", 0)),
        project_id=job.get("project_id"),
        reason=reason,
        message=message,
    )
    if reason == CANCEL_BUDGET:
        _notify(
            account_id,
            "budget.exhausted",
            "critical",
            f"Job for {job.get('task_key') or job.get('task_id')} cancelled: {reason.replace('_', ' ')}",
            message,
            project_id=job.get("project_id"),
            link=f"/orchestrator/jobs/{job['job_id']}",
            dedupe_key=f"cancel:{job['job_id']}:{int(job.get('attempt', 0))}:{reason}",
        )


def _store_running(account_id: str, res: dict[str, Any], usage: dict[str, Any], cost: Decimal | None) -> None:
    """Saves the running usage; provider-reported cost above the counted amount is added to the counters."""
    counted = dec(res.get("counted_usd")) or Decimal("0")
    sets = {"running_usage": usage, "last_usage_at": now_iso()}
    upd_values = {":active": "active", ":old": counted}
    if cost is None or cost <= counted:
        try:
            qc_update(
                account_id,
                res["sk"],
                sets,
                condition="#status = :active",
                values={":active": "active"},
            )
        except ClientError:
            return
        return
    delta = cost - counted
    names = {"#status": "status", "#ru": "running_usage", "#lu": "last_usage_at", "#cu": "counted_usd"}
    values = {
        **upd_values,
        ":ru": usage,
        ":lu": now_iso(),
        ":new": cost,
    }
    items: list[dict[str, Any]] = [
        {
            "Update": {
                "TableName": jobstore.get_settings().platform_table,
                "Key": jobstore.serialize({"pk": budget_pk(account_id), "sk": res["sk"]}),
                "UpdateExpression": "SET #ru = :ru, #lu = :lu, #cu = :new",
                "ConditionExpression": "#status = :active AND #cu = :old",
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": jobstore.serialize(values),
            }
        }
    ]
    for sk in res.get("counters") or []:
        items.append(_counter_add(account_id, sk, {"committed_usd": delta}))
    try:
        db.dynamodb_client().transact_write_items(TransactItems=items)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        return
    res["counted_usd"] = cost
    check_thresholds(account_id, list(res.get("counters") or []), job={"job_id": res.get("job_id")})


def qc_update(account_id: str, sk: str, sets: dict[str, Any], *, condition: str, values: dict[str, Any]) -> None:
    names = {"#status": "status"}
    vals = dict(values)
    parts = []
    for idx, (name, value) in enumerate(sets.items()):
        names[f"#s{idx}"] = name
        vals[f":s{idx}"] = jobstore.dynamo(value)
        parts.append(f"#s{idx} = :s{idx}")
    db.platform_table().update_item(
        Key={"pk": budget_pk(account_id), "sk": sk},
        UpdateExpression="SET " + ", ".join(parts),
        ConditionExpression=condition,
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=vals,
    )


def _counter_add(account_id: str, sk: str, adds: dict[str, Any]) -> dict[str, Any]:
    names, values, parts = {}, {}, []
    for idx, (field, amount) in enumerate(adds.items()):
        names[f"#f{idx}"] = field
        values[f":v{idx}"] = amount
        parts.append(f"#f{idx} :v{idx}")
    return {
        "Update": {
            "TableName": jobstore.get_settings().platform_table,
            "Key": jobstore.serialize({"pk": budget_pk(account_id), "sk": sk}),
            "UpdateExpression": "ADD " + ", ".join(parts),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": jobstore.serialize(values),
        }
    }


def _shared_over_limit(account_id: str, res: dict[str, Any]) -> str | None:
    for sk in res.get("counters") or []:
        item = qc.get_item(budget_pk(account_id), sk, consistent=True) or {}
        limit = dec(item.get("limit_usd"))
        committed = dec(item.get("committed_usd")) or Decimal("0")
        if limit is not None and committed > limit:
            return _label(
                {
                    "scope": item.get("scope", "account"),
                    "period_kind": item.get("period_kind", "day"),
                    "period": item.get("period", ""),
                }
            )
    return None


# ---------------------------------------------------------------- settlement


def settle(account_id: str, job: dict[str, Any], to_status: str) -> dict[str, Any] | None:
    """Settle (or release) the reservation of the job's current attempt. Idempotent: a reservation is
    settled at most once (conditional on ``status = active``); later calls return None."""
    attempt = int(job.get("attempt", 0))
    res = _reservation(account_id, job["job_id"], attempt)
    if not res or res.get("status") != "active":
        return None
    result = plain(job.get("result") or {})
    usage = result.get("usage") or {}
    running = plain(res.get("running_usage") or {})
    counted = dec(res.get("counted_usd")) or Decimal("0")
    kind = res.get("cost_kind") or "unknown"
    reported = _reported(res, usage) or _reported(res, running)
    reported_cost = dec(reported.get("cost_usd"))
    tokens = _tokens(reported)
    started = bool(job.get("started_at")) or bool(running)
    if not started and reported_cost is None and to_status not in ("completed",):
        outcome, final, spent_kind = "released", Decimal("0"), None
    elif reported_cost is not None:
        outcome, final, spent_kind = "settled", reported_cost, "provider_reported"
    elif kind == "subscription":
        outcome, final, spent_kind = "settled", Decimal("0"), "subscription"
    else:
        estimate = dec((usage.get("estimated") or {}).get("cost_usd")) or dec(
            (running.get("estimated") or {}).get("cost_usd")
        )
        outcome, final, spent_kind = "settled", (estimate if estimate is not None else counted), "estimated"
    final = final.quantize(_Q)
    reserved = dec(res.get("amount_usd")) or Decimal("0")
    # committed: drop what is counted now (reservation + reported overshoot), add the final spend;
    # reserved: drop exactly the original reservation.
    adds: dict[str, Any] = {"committed_usd": final - counted, "reserved_usd": -reserved}
    if outcome == "released":
        adds["jobs_released"] = 1
    else:
        adds["jobs_settled"] = 1
        if spent_kind in SPENT_FIELDS:
            adds[SPENT_FIELDS[spent_kind]] = final
        if spent_kind == "subscription":
            adds["jobs_subscription"] = 1
        if kind == "unknown":
            adds["jobs_unknown"] = 1
        if tokens:
            adds["tokens_reported"] = tokens
    at = now_iso()
    sets = {
        "status": outcome,
        "final_usd": final,
        "settled_kind": spent_kind or "released",
        "settled_at": at,
        "final_status": to_status,
    }
    if usage:
        sets["final_usage"] = usage
    names = {f"#s{i}": k for i, k in enumerate(sets)}
    names["#status"] = "status"
    values = {f":s{i}": v for i, v in enumerate(sets.values())}
    values[":active"] = "active"
    items = [
        {
            "Update": {
                "TableName": jobstore.get_settings().platform_table,
                "Key": jobstore.serialize({"pk": budget_pk(account_id), "sk": res["sk"]}),
                "UpdateExpression": "SET " + ", ".join(f"#s{i} = :s{i}" for i in range(len(sets))),
                "ConditionExpression": "#status = :active",
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": jobstore.serialize(values),
            }
        }
    ]
    items.extend(_counter_add(account_id, sk, adds) for sk in res.get("counters") or [])
    try:
        db.dynamodb_client().transact_write_items(TransactItems=items)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            return None  # settled concurrently (duplicate completion): counted exactly once
        raise
    _event(
        account_id,
        outcome,
        job_id=job["job_id"],
        attempt=attempt,
        project_id=job.get("project_id"),
        agent_profile_id=job.get("agent_profile_id"),
        cost_kind=spent_kind or "released",
        provider_reported_usd=final if spent_kind == "provider_reported" else None,
        estimated_usd=final if spent_kind == "estimated" else None,
        message=(
            "Reservation released (the agent never started)."
            if outcome == "released"
            else f"Settled {money_text(final)} ({COST_KIND_LABELS.get(spent_kind or '', spent_kind)})."
        ),
    )
    max_cost = dec(res.get("max_cost_usd"))
    if outcome == "settled" and max_cost is not None and final > max_cost:
        _event(
            account_id,
            "overshoot",
            job_id=job["job_id"],
            project_id=job.get("project_id"),
            cost_kind=spent_kind,
            provider_reported_usd=final if spent_kind == "provider_reported" else None,
            estimated_usd=final if spent_kind == "estimated" else None,
            limit_usd=max_cost,
            message=f"Final spend {money_text(final)} exceeded the job limit {money_text(max_cost)}.",
        )
    check_thresholds(account_id, list(res.get("counters") or []), job=job)
    return {"status": outcome, "final_usd": final, "kind": spent_kind}


def on_transition(account_id: str, job: dict[str, Any], from_status: str | None, to_status: str) -> None:
    """Hook from ``jobs.after_transition``: claim → reservation events; leaving the lease → settle. Never raises."""
    try:
        if to_status == "claimed" and from_status not in LEASED_STATUSES:
            after_claim(account_id, job)
        elif from_status in LEASED_STATUSES and to_status not in LEASED_STATUSES:
            settle(account_id, job, to_status)
    except Exception as exc:
        log(logger, logging.ERROR, "budget hook failed", job_id=job.get("job_id"), error=type(exc).__name__)


# ---------------------------------------------------------------- reads


def _bucket(item: dict[str, Any] | None, limit: Any, period_kind: str, period: str) -> dict[str, Any]:
    item = item or {}
    limit_d = dec(limit)
    committed = dec(item.get("committed_usd")) or Decimal("0")
    reported = dec(item.get("spent_provider_reported_usd")) or Decimal("0")
    estimated = dec(item.get("spent_estimated_usd")) or Decimal("0")
    reserved = dec(item.get("reserved_usd")) or Decimal("0")
    percent = None
    if limit_d is not None and limit_d > 0:
        percent = round(float(committed / limit_d * 100), 1)
    return {
        "period_kind": period_kind,
        "period": period,
        "limit_usd": num(limit_d),
        "committed_usd": num(committed),
        "provider_reported_usd": num(reported),
        "estimated_usd": num(estimated),
        "reserved_usd": num(reserved),
        "remaining_usd": num(max(limit_d - committed, Decimal("0"))) if limit_d is not None else None,
        "percent_used": percent,
        "exhausted": limit_d is not None and committed >= limit_d and (limit_d > 0 or committed > 0),
        "includes_estimates": (estimated + reserved) > 0,
        "jobs": {
            "reserved": int(item.get("jobs_reserved", 0)),
            "settled": int(item.get("jobs_settled", 0)),
            "released": int(item.get("jobs_released", 0)),
            "subscription": int(item.get("jobs_subscription", 0)),
            "unknown": int(item.get("jobs_unknown", 0)),
        },
        "tokens_reported": int(item.get("tokens_reported", 0)),
    }


def status(account_id: str, params: dict[str, str] | None = None) -> dict[str, Any]:
    params = params or {}
    at = now()
    per = periods(at)
    pk = budget_pk(account_id)
    counters: dict[str, dict[str, Any]] = {}
    for prefix in (f"{CTR}D#{per['day']}#", f"{CTR}M#{per['month']}#"):
        for item in qc.load_all(pk, prefix, maximum=MAX_LOADED):
            if item.get("account_id") == account_id:
                counters[item["sk"]] = item
    settings = get_account_settings(account_id)
    project_filter = (params.get("project_id") or "").strip()
    agent_filter = (params.get("agent_profile_id") or "").strip()
    if project_filter:
        qc.require_project(account_id, project_filter)
    if agent_filter:
        profiles.get_agent_profile(account_id, agent_filter)

    def scope_view(scope: str, owner: str, limits: dict[str, Any]) -> dict[str, Any]:
        return {
            "day": _bucket(
                counters.get(counter_sk("day", per["day"], scope, owner)),
                limits.get("daily_limit_usd"),
                "day",
                per["day"],
            ),
            "month": _bucket(
                counters.get(counter_sk("month", per["month"], scope, owner)),
                limits.get("monthly_limit_usd"),
                "month",
                per["month"],
            ),
        }

    def owners(scope: str, prefix: str) -> set[str]:
        found = {str(i.get("owner_id")) for i in counters.values() if i.get("scope") == scope}
        found |= {
            str(i["sk"][len(prefix) :])
            for i in qc.load_all(pk, prefix, maximum=MAX_LOADED)
            if i.get("account_id") == account_id
        }
        return found

    projects = []
    for project_id in sorted(owners("project", PROJPOLICY)):
        if project_filter and project_id != project_filter:
            continue
        policy = get_project_policy(account_id, project_id)
        projects.append({"project_id": project_id, "policy": policy, **scope_view("project", project_id, policy)})
    if project_filter and not projects:
        policy = get_project_policy(account_id, project_filter)
        projects.append(
            {"project_id": project_filter, "policy": policy, **scope_view("project", project_filter, policy)}
        )
    agents = []
    for agent_id in sorted(owners("agent_profile", AGENTLIMIT)):
        if agent_filter and agent_id != agent_filter:
            continue
        limits = get_agent_limits(account_id, agent_id)
        agents.append({"agent_profile_id": agent_id, "limits": limits, **scope_view("agent_profile", agent_id, limits)})
    if agent_filter and not agents:
        limits = get_agent_limits(account_id, agent_filter)
        agents.append(
            {"agent_profile_id": agent_filter, "limits": limits, **scope_view("agent_profile", agent_filter, limits)}
        )
    return {
        "timezone": "UTC",
        "day": per["day"],
        "month": per["month"],
        **resets(at),
        "account": {"settings": settings, **scope_view("account", account_id, settings)},
        "projects": projects,
        "agent_profiles": agents,
        "providers": capabilities(),
        "cost_kinds": [{"cost_kind": k, "label": COST_KIND_LABELS[k]} for k in COST_KINDS],
    }


def _public_event(item: dict[str, Any]) -> dict[str, Any]:
    out = {k: plain(v) for k, v in item.items() if k not in ("pk", "sk", "account_id", "expires_at")}
    out["event_id"] = "bev_" + str(item["sk"])[len(EVT) :].lower()
    return out


def list_events(account_id: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from shared.pagination import parse_limit

    limit = parse_limit(params.get("limit"), default=50, maximum=200)
    items, next_cursor = qc.query_page(
        budget_pk(account_id), EVT, limit=limit, cursor=params.get("cursor"), kind="bev", forward=False
    )
    filters = {k: (params.get(k) or "").strip() for k in ("project_id", "job_id", "type")}
    out = [
        _public_event(i)
        for i in items
        if i.get("account_id") == account_id and all(not v or i.get(k) == v for k, v in filters.items())
    ]
    return out, {"limit": limit, "next_cursor": next_cursor}


def _public_reservation(item: dict[str, Any]) -> dict[str, Any]:
    kind = item.get("settled_kind") if item.get("status") != "active" else None
    final = dec(item.get("final_usd"))
    return {
        "reservation_id": item.get("reservation_id"),
        "attempt": int(item.get("attempt", 0)),
        "status": item.get("status"),
        "cost_kind": item.get("cost_kind"),
        "reserved_estimate_usd": num(item.get("amount_usd")),
        "counted_usd": num(item.get("counted_usd")),
        "provider_reported_usd": num(final) if kind == "provider_reported" else None,
        "estimated_usd": num(final) if kind == "estimated" else None,
        "settled_kind": kind,
        "reserved_at": item.get("reserved_at"),
        "settled_at": item.get("settled_at"),
        "running_usage": plain(item.get("running_usage")) if item.get("running_usage") else None,
        "final_usage": plain(item.get("final_usage")) if item.get("final_usage") else None,
        "policy_exception": bool(item.get("policy_exception")),
        "policy_exception_reason": item.get("policy_exception_reason"),
        "overshoot": bool(
            final is not None and item.get("max_cost_usd") is not None and final > dec(item["max_cost_usd"])
        ),
    }


def job_budget(account_id: str, job_id: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id)  # 404 for other accounts' jobs
    eff = _effective(account_id, job)
    hard = _hard_limit(eff, job)
    kind = hard["cost_kind"]
    reservations = [
        _public_reservation(i)
        for i in qc.load_all(budget_pk(account_id), f"{RES}{job_id}#", maximum=200)
        if i.get("account_id") == account_id
    ]
    provider = PROVIDER_COST.get(str(job.get("provider")), {})
    return {
        "job_id": job_id,
        "provider": job.get("provider"),
        "simulated": job.get("provider") == "simulated",
        "cost_kind": kind,
        "cost_kind_label": COST_KIND_LABELS[kind],
        "hard_cost_enforcement": hard_enforceable(kind),
        "provider_note": provider.get("note"),
        "limits": effective_limits(account_id, job),
        "policy": {
            "hard_limit_required": hard["required"],
            "satisfied": hard["satisfied"],
            "problems": hard["problems"],
            "policy_exception": hard["exception"],
            "policy_exception_reason": hard["exception_reason"],
        },
        "reservations": reservations,
        "status_reasons": plan(account_id, job)["reasons"]
        if job.get("status") in ("queued", "scheduled", "awaiting_approval", "draft")
        else [],
    }


# ---------------------------------------------------------------- routes


def get_settings_route(ctx):
    return ok(get_account_settings(ctx.account_id))


def put_settings_route(ctx):
    ctx.require_active()
    return ok(update_account_settings(ctx.account_id, ctx.json_body(), ctx.actor))


def get_project_policy_route(ctx):
    project_id = ctx.path("projectId")
    qc.require_project(ctx.account_id, project_id)
    return ok(get_project_policy(ctx.account_id, project_id))


def put_project_policy_route(ctx):
    ctx.require_active()
    return ok(update_project_policy(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor))


def get_agent_limits_route(ctx):
    agent_profile_id = ctx.path("agentProfileId")
    try:
        profiles.get_agent_profile(ctx.account_id, agent_profile_id)
    except ApiError as exc:
        raise not_found("Agent profile not found.") from exc
    return ok(get_agent_limits(ctx.account_id, agent_profile_id))


def put_agent_limits_route(ctx):
    ctx.require_active()
    return ok(update_agent_limits(ctx.account_id, ctx.path("agentProfileId"), ctx.json_body(), ctx.actor))


def status_route(ctx):
    return ok(status(ctx.account_id, ctx.params))


def events_route(ctx):
    items, pagination = list_events(ctx.account_id, ctx.params)
    return ok({"items": items}, pagination=pagination)


def job_budget_route(ctx):
    return ok(job_budget(ctx.account_id, ctx.path("jobId")))


ROUTES: dict = {
    "GET /v1/budgets/settings": get_settings_route,
    "PUT /v1/budgets/settings": put_settings_route,
    "GET /v1/budgets/status": status_route,
    "GET /v1/budgets/events": events_route,
    "GET /v1/projects/{projectId}/budget-policy": get_project_policy_route,
    "PUT /v1/projects/{projectId}/budget-policy": put_project_policy_route,
    "GET /v1/agent-profiles/{agentProfileId}/budget": get_agent_limits_route,
    "PUT /v1/agent-profiles/{agentProfileId}/budget": put_agent_limits_route,
    "GET /v1/jobs/{jobId}/budget": job_budget_route,
}
