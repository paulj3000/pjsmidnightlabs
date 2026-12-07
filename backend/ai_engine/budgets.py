"""AI budgets: atomic reservation before every provider call, exactly-once settlement, usage records, notifications.

Mirrors the v0.5.1 execution budget model (``execution/budgets.py``) in the AI usage partition
``pk = ACCT#<account_id>#AIUSAGE``:

=============================================  =========================================================================
sk                                             item
=============================================  =========================================================================
CTR#D#<YYYY-MM-DD>#<scope>#<owner>             daily counter (scope: account | feature | provider | project)
CTR#M#<YYYY-MM>#<scope>#<owner>                monthly counter
RES#<run_id>#<attempt:02d>                     reservation of one provider call (active -> settled | released)
USE#<run_id>#<attempt:02d>                     usage record of one settled call (tokens, cost, kind, simulated)
GUARD#<counter sk>#<threshold>                 "threshold already notified" guard
REFUSED#<request_id>                           v0.5.2 refusal record (unchanged)
=============================================  =========================================================================

Counter fields: ``committed_usd`` (open reservations + settled spend; limits are checked against it),
``reserved_usd``, ``spent_calculated_usd``, ``spent_estimated_usd``, ``calls_reserved``, ``calls_settled``,
``calls_released``, ``input_tokens``, ``output_tokens``, ``limit_usd`` (the limit at the last reservation).

* **Reservation** is one DynamoDB transaction: a conditional ``ADD`` per counter (``committed_usd <= limit - amount``)
  plus a conditional put of the reservation (``attribute_not_exists``). Concurrent runs can never commit more than a
  limit; a retried reservation of the same call is recognised (the reservation already exists) and never counted
  twice.
* **Settlement/release** is one transaction conditioned on the reservation being ``active`` (plus the usage record
  put), so a duplicate settlement (worker retry, SQS redelivery) is a no-op.
* Paid providers require a daily **and** a monthly account limit; a per-request maximum (USD and tokens) always
  applies. Days and months are UTC.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from botocore.exceptions import ClientError

from ai_api.config import usage_partition
from ai_engine import pricing, store
from ai_engine.errors import budget_exhausted, budget_required, too_expensive
from ai_engine.settings import get_budget, money, plain
from ai_engine.types import Usage
from shared import db
from shared.logs import get_logger, log
from shared.timeutil import iso, now

logger = get_logger("ai_engine.budgets")
COUNTER_TTL_DAYS = 400
USAGE_TTL_DAYS = 400
SCOPES = ("account", "feature", "provider", "project")
SCOPE_LIMIT_KEYS = {"feature": "feature_limits", "provider": "provider_limits", "project": "project_limits"}
ZERO = Decimal(0)


def periods(at=None) -> dict[str, str]:
    at = at or now()
    return {"D": at.strftime("%Y-%m-%d"), "M": at.strftime("%Y-%m")}


def counter_sk(period_kind: str, period: str, scope: str, owner: str) -> str:
    return f"CTR#{period_kind}#{period}#{scope}#{owner}"


def reservation_sk(run_id: str, attempt: int) -> str:
    return f"RES#{run_id}#{int(attempt):02d}"


def usage_sk(run_id: str, attempt: int) -> str:
    return f"USE#{run_id}#{int(attempt):02d}"


def _label(scope: str, owner: str, period_kind: str) -> str:
    period = "daily" if period_kind == "D" else "monthly"
    if scope == "account":
        return f"account {period} AI budget"
    return f"{scope} '{owner}' {period} AI budget"


def counter_specs(account_id: str, budget: dict[str, Any], *, feature: str, provider: str, project_id: str | None):
    """Counters a call touches, with the applicable limit (None = count only)."""
    owners = {"account": account_id, "feature": feature, "provider": provider, "project": project_id}
    at = periods()
    specs = []
    for scope in SCOPES:
        owner = owners[scope]
        if not owner:
            continue
        scoped = budget if scope == "account" else ((budget.get(SCOPE_LIMIT_KEYS[scope]) or {}).get(owner) or {})
        for kind, field in (("D", "daily_limit_usd"), ("M", "monthly_limit_usd")):
            specs.append(
                {
                    "sk": counter_sk(kind, at[kind], scope, owner),
                    "scope": scope,
                    "owner": owner,
                    "period_kind": kind,
                    "period": at[kind],
                    "limit": money(scoped.get(field)),
                }
            )
    return specs


def _counter_update(account_id: str, spec: dict[str, Any], adds: dict[str, Any], *, check: Decimal | None):
    names = {"#scope": "scope", "#period": "period"}
    values: dict[str, Any] = {
        ":a": account_id,
        ":scope": spec["scope"],
        ":o": spec["owner"],
        ":pk": spec["period_kind"],
        ":p": spec["period"],
        ":ttl": int(now().timestamp()) + COUNTER_TTL_DAYS * 86400,
    }
    expression = (
        "SET account_id = :a, #scope = :scope, owner_id = :o, period_kind = :pk, #period = :p, "
        "expires_at = if_not_exists(expires_at, :ttl)"
    )
    if spec.get("limit") is not None:
        names["#lim"] = "limit_usd"
        values[":lim"] = spec["limit"]
        expression += ", #lim = :lim"
    parts = []
    for idx, (field, amount) in enumerate(adds.items()):
        names[f"#f{idx}"] = field
        values[f":v{idx}"] = amount
        parts.append(f"#f{idx} :v{idx}")
    expression += " ADD " + ", ".join(parts)
    condition = None
    if check is not None:
        values[":headroom"] = check
        condition = (
            "committed_usd <= :headroom"
            if check < 0
            else "attribute_not_exists(committed_usd) OR committed_usd <= :headroom"
        )
    return store.update(
        {"pk": usage_partition(account_id), "sk": spec["sk"]},
        expression,
        names=names,
        values=values,
        condition=condition,
    )


def check_request(
    account_id: str, *, paid: bool, estimated_input_tokens: int, max_output_tokens: int, amount: Decimal
) -> dict[str, Any]:
    """Static checks before reserving (no writes). Returns the budget settings."""
    budget = get_budget(account_id)
    if paid and (money(budget.get("daily_limit_usd")) is None or money(budget.get("monthly_limit_usd")) is None):
        raise budget_required()
    max_tokens = int(budget.get("per_request_max_tokens") or 0)
    if max_tokens and estimated_input_tokens + max_output_tokens > max_tokens:
        raise too_expensive(
            f"This request needs up to {estimated_input_tokens + max_output_tokens} tokens; the per-request maximum is "
            f"{max_tokens}. Reduce the context or raise the limit in AI budgets."
        )
    per_request = money(budget.get("per_request_max_usd"))
    if paid and per_request is not None and amount > per_request:
        raise too_expensive(
            f"The conservative estimate (${amount}) exceeds the per-request maximum (${per_request}). "
            "Estimates are upper bounds; raise the limit or use a cheaper route."
        )
    return budget


def reserve(
    account_id: str,
    *,
    run_id: str,
    attempt: int,
    feature: str,
    provider: str,
    model: str,
    project_id: str | None,
    amount: Decimal,
    simulated: bool,
    estimated_input_tokens: int,
    max_output_tokens: int,
) -> dict[str, Any]:
    """Atomically reserve ``amount`` against every applicable limit. Idempotent per (run, attempt)."""
    budget = check_request(
        account_id,
        paid=not simulated,
        estimated_input_tokens=estimated_input_tokens,
        max_output_tokens=max_output_tokens,
        amount=amount,
    )
    specs = counter_specs(account_id, budget, feature=feature, provider=provider, project_id=project_id)
    items = [
        _counter_update(
            account_id,
            spec,
            {"committed_usd": amount, "reserved_usd": amount, "calls_reserved": 1},
            check=(spec["limit"] - amount) if spec["limit"] is not None else None,
        )
        for spec in specs
    ]
    reservation = {
        "pk": usage_partition(account_id),
        "sk": reservation_sk(run_id, attempt),
        "item_type": "ai_reservation",
        "account_id": account_id,
        "run_id": run_id,
        "attempt": int(attempt),
        "feature": feature,
        "provider": provider,
        "model": model,
        "project_id": project_id,
        "simulated": simulated,
        "amount_usd": amount,
        "counters": [s["sk"] for s in specs],
        "status": "active",
        "reserved_at": iso(now()),
        "expires_at": int(now().timestamp()) + COUNTER_TTL_DAYS * 86400,
    }
    items.append(store.put(reservation))
    try:
        store.transact(items)
    except ClientError as exc:
        if not store.is_cancelled(exc):
            raise
        codes = store.cancellation_codes(exc)
        if len(codes) == len(items) and codes[-1] == "ConditionalCheckFailed":
            existing = store.get(usage_partition(account_id), reservation["sk"])
            if existing:  # the same call was already reserved (retry): never count it twice
                return existing
        failed = [specs[i] for i, code in enumerate(codes[: len(specs)]) if code == "ConditionalCheckFailed"]
        spec = failed[0] if failed else next((s for s in specs if s["limit"] is not None), specs[0])
        notify_exhausted(account_id, spec, feature=feature, project_id=project_id)
        raise budget_exhausted(
            f"The {_label(spec['scope'], spec['owner'], spec['period_kind'])} does not have room for this request "
            f"(estimated ${amount}). No AI provider was called."
        ) from exc
    log(logger, logging.INFO, "ai budget reserved", run_id=run_id, attempt=attempt, amount_usd=str(amount))
    return reservation


def _finish(
    account_id: str,
    res: dict[str, Any],
    *,
    outcome: str,
    final: Decimal,
    kind: str,
    usage: Usage | None,
    extra: dict[str, Any],
) -> bool:
    amount = money(res.get("amount_usd")) or ZERO
    adds: dict[str, Any] = {"committed_usd": final - amount, "reserved_usd": -amount}
    if outcome == "released":
        adds["calls_released"] = 1
    else:
        adds["calls_settled"] = 1
        adds["spent_estimated_usd" if kind == "estimated" else "spent_calculated_usd"] = final
        if usage is not None:
            adds["input_tokens"] = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
            adds["output_tokens"] = usage.output_tokens
    at = iso(now())
    items = [
        store.update(
            {"pk": usage_partition(account_id), "sk": res["sk"]},
            "SET #st = :st, final_usd = :f, cost_kind = :k, settled_at = :at",
            names={"#st": "status"},
            values={":st": outcome, ":f": final, ":k": kind, ":at": at, ":active": "active"},
            condition="#st = :active",
        )
    ]
    for sk in res.get("counters") or []:
        names, values, parts = {}, {}, []
        for idx, (field, val) in enumerate(adds.items()):
            names[f"#f{idx}"] = field
            values[f":v{idx}"] = val
            parts.append(f"#f{idx} :v{idx}")
        items.append(
            store.update(
                {"pk": usage_partition(account_id), "sk": sk}, "ADD " + ", ".join(parts), names=names, values=values
            )
        )
    if outcome == "settled":
        record = {
            "pk": usage_partition(account_id),
            "sk": usage_sk(res["run_id"], int(res["attempt"])),
            "item_type": "ai_usage",
            "event": "ai.usage",
            "account_id": account_id,
            "run_id": res["run_id"],
            "attempt": int(res["attempt"]),
            "feature": res.get("feature"),
            "provider": res.get("provider"),
            "model": res.get("model"),
            "project_id": res.get("project_id"),
            "simulated": bool(res.get("simulated")),
            "cost_usd": final,
            "reserved_usd": amount,
            "cost_kind": kind,
            "cost_label": pricing.COST_KIND_LABELS.get(kind, kind),
            "usage": usage.public() if usage else {"reported": False},
            "recorded_at": at,
            "day": at[:10],
            "expires_at": int(now().timestamp()) + USAGE_TTL_DAYS * 86400,
            **{k: v for k, v in extra.items() if v is not None},
        }
        items.append(store.put(record))
    try:
        store.transact(items)
    except ClientError as exc:
        if store.is_cancelled(exc):
            return False  # settled/released concurrently: counted exactly once
        raise
    check_thresholds(
        account_id, list(res.get("counters") or []), feature=res.get("feature"), project_id=res.get("project_id")
    )
    return True


def settle(
    account_id: str,
    res: dict[str, Any],
    *,
    price: dict[str, Any] | None,
    usage: Usage | None,
    latency_ms: int | None = None,
    outcome_detail: str | None = None,
) -> dict[str, Any] | None:
    """Settle a reservation with the actual usage (or the reservation when no usage was reported)."""
    if res.get("simulated"):
        final, kind = ZERO, "simulated"
    elif usage is not None and usage.reported:
        final, kind = pricing.usage_cost(price, usage), "calculated"
    else:
        final, kind = money(res.get("amount_usd")) or ZERO, "estimated"
    extra = {**pricing.price_source(price), "latency_ms": latency_ms, "detail": outcome_detail}
    done = _finish(account_id, res, outcome="settled", final=final, kind=kind, usage=usage, extra=extra)
    if not done:
        return None
    if not res.get("simulated") and final > (money(res.get("amount_usd")) or ZERO):
        log(logger, logging.WARNING, "ai cost exceeded reservation", run_id=res.get("run_id"), overshoot=str(final))
    return {"cost_usd": final, "cost_kind": kind}


def release(account_id: str, res: dict[str, Any], reason: str) -> bool:
    """Release a reservation whose call was never billed (refused before sending, auth/validation errors)."""
    return _finish(
        account_id, res, outcome="released", final=ZERO, kind="released", usage=None, extra={"detail": reason}
    )


def get_reservation(account_id: str, run_id: str, attempt: int) -> dict[str, Any] | None:
    return store.get(usage_partition(account_id), reservation_sk(run_id, attempt))


def active_reservations(account_id: str, run_id: str) -> list[dict[str, Any]]:
    from boto3.dynamodb.conditions import Key

    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(usage_partition(account_id)) & Key("sk").begins_with(f"RES#{run_id}#"),
        ConsistentRead=True,
        Limit=50,
    )
    return [r for r in resp.get("Items", []) if r.get("status") == "active" and r.get("account_id") == account_id]


# ---------------------------------------------------------------- notifications


def _guard(account_id: str, sk: str, threshold: int, expires_at: int) -> bool:
    try:
        db.platform_table().put_item(
            Item={
                "pk": usage_partition(account_id),
                "sk": f"GUARD#{sk}#{threshold}",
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


def _notify(account_id: str, *, exhausted: bool, label: str, body: str, project_id: str | None, dedupe: str) -> None:
    from notifications.store import notify

    notify(
        account_id,
        "budget.exhausted" if exhausted else "budget.warning",
        "critical" if exhausted else "warning",
        f"AI budget exhausted: {label}" if exhausted else f"AI budget warning: {label}",
        body=body,
        project_id=project_id,
        link="/ai/usage",
        dedupe_key=f"ai#{dedupe}",
    )


def notify_exhausted(account_id: str, spec: dict[str, Any], *, feature: str | None, project_id: str | None) -> None:
    """A reservation was refused for lack of room: one ``budget.exhausted`` notification per bucket. Never raises."""
    try:
        expires = int(now().timestamp()) + COUNTER_TTL_DAYS * 86400
        if _guard(account_id, spec["sk"], 100, expires):
            label = _label(spec["scope"], spec["owner"], spec["period_kind"])
            _notify(
                account_id,
                exhausted=True,
                label=label,
                body=f"An AI request was refused because the {label} is used up. AI amounts are estimates.",
                project_id=project_id if spec["scope"] != "project" else spec["owner"],
                dedupe=f"{spec['sk']}#100",
            )
    except Exception as exc:
        log(logger, logging.WARNING, "ai budget notification failed", error=type(exc).__name__)


def check_thresholds(account_id: str, counter_sks: list[str], *, feature: str | None, project_id: str | None) -> None:
    """Warning / exhaustion notifications once per threshold per bucket. Never raises."""
    try:
        thresholds = get_budget(account_id).get("warning_thresholds") or [50, 80, 100]
        for sk in counter_sks:
            item = store.get(usage_partition(account_id), sk) or {}
            limit = money(item.get("limit_usd"))
            if limit is None:
                continue
            committed = money(item.get("committed_usd")) or ZERO
            if limit == 0 and committed == 0:
                continue
            percent = float(committed / limit * 100) if limit > 0 else 100.0
            for threshold in sorted(int(t) for t in thresholds):
                if percent < threshold:
                    continue
                expires = int(item.get("expires_at") or 0) or int(now().timestamp()) + COUNTER_TTL_DAYS * 86400
                if not _guard(account_id, sk, threshold, expires):
                    continue
                label = _label(item.get("scope", "account"), item.get("owner_id", ""), item.get("period_kind", "D"))
                _notify(
                    account_id,
                    exhausted=threshold >= 100,
                    label=label if threshold >= 100 else f"{label} at {threshold}%",
                    body=f"${committed} committed of ${limit} (estimated; includes open reservations).",
                    project_id=project_id,
                    dedupe=f"{sk}#{threshold}",
                )
    except Exception as exc:
        log(logger, logging.WARNING, "ai budget thresholds not checked", error=type(exc).__name__)


# ---------------------------------------------------------------- reporting


def _bucket(item: dict[str, Any] | None, limit: Any) -> dict[str, Any]:
    item = item or {}
    committed = money(item.get("committed_usd")) or ZERO
    lim = money(limit)
    return {
        "limit_usd": plain(lim),
        "committed_usd": plain(committed),
        "reserved_usd": plain(money(item.get("reserved_usd")) or ZERO),
        "spent_calculated_usd": plain(money(item.get("spent_calculated_usd")) or ZERO),
        "spent_estimated_usd": plain(money(item.get("spent_estimated_usd")) or ZERO),
        "remaining_usd": plain(max(ZERO, lim - committed)) if lim is not None else None,
        "calls": {
            "reserved": int(item.get("calls_reserved") or 0),
            "settled": int(item.get("calls_settled") or 0),
            "released": int(item.get("calls_released") or 0),
        },
        "tokens": {"input": int(item.get("input_tokens") or 0), "output": int(item.get("output_tokens") or 0)},
    }


def status(account_id: str) -> dict[str, Any]:
    budget = get_budget(account_id)
    at = periods()

    def view(scope: str, owner: str, limits: dict[str, Any]) -> dict[str, Any]:
        day = store.get(usage_partition(account_id), counter_sk("D", at["D"], scope, owner))
        month = store.get(usage_partition(account_id), counter_sk("M", at["M"], scope, owner))
        return {
            "scope": scope,
            "owner": owner if scope != "account" else None,
            "day": {"period": at["D"], **_bucket(day, limits.get("daily_limit_usd"))},
            "month": {"period": at["M"], **_bucket(month, limits.get("monthly_limit_usd"))},
        }

    scoped = []
    for scope, key in SCOPE_LIMIT_KEYS.items():
        for owner, limits in sorted((budget.get(key) or {}).items())[:50]:
            scoped.append(view(scope, owner, limits))
    return {
        "limits": plain({k: budget.get(k) for k in budget if k not in ("pk", "sk", "account_id")}),
        "account": view("account", account_id, budget),
        "scoped": scoped,
        "cost_note": "All AI amounts are estimates: provider-reported token counts x the configured price table "
        "(source and date on each price). Providers do not report money per request.",
        "periods": "UTC day and month",
    }
