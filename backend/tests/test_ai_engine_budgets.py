"""v0.6 AI budgets: atomic reservation (DynamoDB transactions with conditional ADDs), exactly-once settlement or
release, hard stop when exhausted, notifications. Concurrency is exercised with threads against moto, whose backend
is serialised with a lock (moto itself is not thread-safe; DynamoDB serialises conditional writes per item)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from accounts.service import find_account_id_for_user
from ai_api.config import usage_partition
from ai_engine import budgets, catalog
from ai_engine.errors import AiEngineError
from ai_engine.testing import enable_simulated
from ai_engine.types import Usage
from backend_helpers import dash
from shared import db

PROVIDER = "openai"


def account(sub="user-a"):
    dash("GET /v1/account", sub)
    return find_account_id_for_user(sub)


@pytest.fixture
def acct(aws, monkeypatch):
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    a = account()
    enable_simulated(a, daily_limit_usd="1.00", monthly_limit_usd="5.00")
    return a


@pytest.fixture
def serialized_moto(monkeypatch):
    from moto.dynamodb.models import DynamoDBBackend

    lock = threading.RLock()
    for name in (
        "transact_write_items",
        "update_item",
        "put_item",
        "get_item",
        "query",
        "delete_item",
        "batch_get_item",
        "scan",
    ):
        original = getattr(DynamoDBBackend, name)

        def locked(self, *args, __original=original, **kwargs):
            with lock:
                return __original(self, *args, **kwargs)

        monkeypatch.setattr(DynamoDBBackend, name, locked)


def reserve(acct, run="airun_1", attempt=1, amount="0.30", feature="engine.smoke_test", project=None, simulated=False):
    return budgets.reserve(
        acct,
        run_id=run,
        attempt=attempt,
        feature=feature,
        provider=PROVIDER,
        model=catalog.default_model(PROVIDER, "fast"),
        project_id=project,
        amount=Decimal(amount),
        simulated=simulated,
        estimated_input_tokens=1000,
        max_output_tokens=500,
    )


def account_day(acct):
    return budgets.status(acct)["account"]["day"]


def notifications(acct):
    items = db.platform_table().scan()["Items"]
    return [i for i in items if i.get("account_id") == acct and str(i.get("type", "")).startswith("budget.")]


def test_reserve_settle_release_accounting(acct):
    res = reserve(acct)
    day = account_day(acct)
    assert day["committed_usd"] == 0.3 and day["reserved_usd"] == 0.3 and day["calls"]["reserved"] == 1
    price = catalog.price(PROVIDER, catalog.default_model(PROVIDER, "fast"))
    out = budgets.settle(acct, res, price=price, usage=Usage(input_tokens=1000, output_tokens=100))
    assert out["cost_kind"] == "calculated" and Decimal(0) < out["cost_usd"] < Decimal("0.30")
    day = account_day(acct)
    assert day["reserved_usd"] == 0 and day["committed_usd"] == float(out["cost_usd"])
    assert day["tokens"] == {"input": 1000, "output": 100}
    # exactly once: a second settle/release of the same reservation changes nothing
    assert budgets.settle(acct, res, price=price, usage=Usage(input_tokens=10**6, output_tokens=10**6)) is None
    assert budgets.release(acct, res, "retry") is False
    assert account_day(acct)["committed_usd"] == float(out["cost_usd"])
    usage = [
        i
        for i in db.platform_table().scan()["Items"]
        if i["pk"] == usage_partition(acct) and str(i["sk"]).startswith("USE#")
    ]
    assert len(usage) == 1 and usage[0]["cost_kind"] == "calculated" and usage[0]["price_source"]
    res2 = reserve(acct, run="airun_2")
    assert budgets.release(acct, res2, "auth error") is True
    day = account_day(acct)
    assert day["committed_usd"] == float(out["cost_usd"]) and day["calls"]["released"] == 1


def test_missing_usage_settles_at_the_reservation_and_is_labelled_estimated(acct):
    res = reserve(acct, amount="0.20")
    out = budgets.settle(acct, res, price=None, usage=Usage(reported=False))
    assert out == {"cost_usd": Decimal("0.20"), "cost_kind": "estimated"}
    assert account_day(acct)["spent_estimated_usd"] == 0.2


def test_reservation_is_idempotent_per_attempt(acct):
    first = reserve(acct)
    again = reserve(acct)
    assert again["sk"] == first["sk"] and account_day(acct)["committed_usd"] == 0.3


def test_hard_stop_when_exhausted_and_notifications(acct):
    reserve(acct, run="airun_a", amount="0.60")
    with pytest.raises(AiEngineError) as exc:
        reserve(acct, run="airun_b", amount="0.50")
    assert exc.value.code == "ai_budget_exhausted" and "No AI provider was called" in exc.value.message
    assert account_day(acct)["committed_usd"] == 0.6  # the refused reservation left no trace
    types = [n["type"] for n in notifications(acct)]
    assert types.count("budget.exhausted") == 1
    with pytest.raises(AiEngineError):
        reserve(acct, run="airun_c", amount="0.50")
    assert [n["type"] for n in notifications(acct)].count("budget.exhausted") == 1  # deduplicated


def test_warning_thresholds_notify_once(acct):
    res = reserve(acct, amount="0.55")
    budgets.settle(acct, res, price=None, usage=Usage(reported=False))
    warnings = [n for n in notifications(acct) if n["type"] == "budget.warning"]
    assert len(warnings) == 1 and "50%" in warnings[0]["title"] and warnings[0]["link"] == "/ai/usage"
    res = reserve(acct, run="airun_2", amount="0.01")
    budgets.settle(acct, res, price=None, usage=Usage(reported=False))
    assert len([n for n in notifications(acct) if n["type"] == "budget.warning"]) == 1


def test_paid_calls_need_daily_and_monthly_limits_and_per_request_cap(aws, monkeypatch):
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    a = account("user-c")
    enable_simulated(a, daily_limit_usd=None, monthly_limit_usd=5)
    with pytest.raises(AiEngineError) as exc:
        reserve(a)
    assert exc.value.code == "ai_budget_required"
    reserve(a, simulated=True)  # simulated calls cost nothing and need no limits
    enable_simulated(a, daily_limit_usd=1, monthly_limit_usd=5)
    with pytest.raises(AiEngineError) as exc:
        reserve(a, run="airun_big", amount="1.50")  # per_request_max_usd = 1
    assert exc.value.code == "ai_request_too_expensive"


def test_feature_and_project_limits(acct):
    from ai_engine.settings import update_budget

    update_budget(
        acct,
        {"feature_limits": {"engine.project_brief": {"daily_limit_usd": "0.25"}}},
        "test",
    )
    reserve(acct, run="airun_1", amount="0.20", feature="engine.project_brief")
    with pytest.raises(AiEngineError) as exc:
        reserve(acct, run="airun_2", amount="0.10", feature="engine.project_brief")
    assert "engine.project_brief" in exc.value.message
    reserve(acct, run="airun_3", amount="0.10", feature="engine.smoke_test")  # other features unaffected


def test_concurrent_reservations_never_overspend(acct, serialized_moto):
    """20 threads race for a $1.00 daily limit with $0.15 each: at most 6 succeed, the counter never exceeds it."""

    def attempt(i):
        try:
            reserve(acct, run=f"airun_race{i:02d}", amount="0.15")
            return "ok"
        except AiEngineError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(20)))
    assert results.count("ok") == 6 and results.count("ai_budget_exhausted") == 14, results
    day = account_day(acct)
    assert day["committed_usd"] == pytest.approx(0.9) and day["calls"]["reserved"] == 6


def test_concurrent_settle_and_release_count_exactly_once(acct, serialized_moto):
    reservations = [reserve(acct, run=f"airun_s{i}", amount="0.10") for i in range(5)]

    def finish(args):
        res, how = args
        if how == "settle":
            return budgets.settle(acct, res, price=None, usage=Usage(reported=False)) is not None
        return budgets.release(acct, res, "dup")

    jobs = [(r, how) for r in reservations for how in ("settle", "release", "settle", "release")]
    with ThreadPoolExecutor(max_workers=8) as pool:
        done = list(pool.map(finish, jobs))
    assert done.count(True) == 5  # one winner per reservation
    day = account_day(acct)
    assert day["reserved_usd"] == 0
    assert day["calls"]["settled"] + day["calls"]["released"] == 5
    assert day["committed_usd"] == pytest.approx(0.1 * day["calls"]["settled"])
