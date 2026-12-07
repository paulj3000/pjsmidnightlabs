"""Test and local-development helpers (no network, no credentials). Not used by deployed code paths."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from ai_engine.providers import simulated as sim_provider
from ai_engine.settings import BUDGET_SK, ROUTES_SK, SETTINGS_SK, partition
from shared import db
from shared.timeutil import now_iso


def enable_simulated(
    account_id: str,
    *,
    daily_limit_usd: Any = 10,
    monthly_limit_usd: Any = 100,
    max_concurrent_runs: int = 3,
    mode: str = "advisory",
    extra_settings: dict[str, Any] | None = None,
) -> None:
    """AI on for the account, simulated provider allowed and default, budgets set. Requires PML_AI_ENABLED=true for
    runs to be accepted (the platform flag is checked separately)."""
    from decimal import Decimal

    table = db.platform_table()
    table.put_item(
        Item={
            "pk": partition(account_id),
            "sk": SETTINGS_SK,
            "account_id": account_id,
            "enabled": True,
            "mode": mode,
            "allowed_providers": ["simulated"],
            "default_provider": "simulated",
            "fallback_providers": [],
            "data_handling": {},
            "provider_options": {},
            "prompt_retention_days": 30,
            "run_retention_days": 90,
            "max_concurrent_runs": max_concurrent_runs,
            "scheduled_enabled": False,
            "version": 1,
            "updated_at": now_iso(),
            "updated_by": "test",
            **(extra_settings or {}),
        }
    )
    table.put_item(
        Item={
            "pk": partition(account_id),
            "sk": BUDGET_SK,
            "account_id": account_id,
            "daily_limit_usd": Decimal(str(daily_limit_usd)) if daily_limit_usd is not None else None,
            "monthly_limit_usd": Decimal(str(monthly_limit_usd)) if monthly_limit_usd is not None else None,
            "per_request_max_usd": Decimal("1"),
            "per_request_max_tokens": 200000,
            "warning_thresholds": [50, 80, 100],
            "feature_limits": {},
            "provider_limits": {},
            "project_limits": {},
            "version": 1,
        }
    )
    table.delete_item(Key={"pk": partition(account_id), "sk": ROUTES_SK})


@contextmanager
def simulate(mode: str):
    """Failure injection for the simulated provider: ``invalid_once``, ``invalid_always``, ``provider_error``,
    ``rate_limited``, ``tool_call``, ``no_usage``."""
    sim_provider.set_mode(mode)
    try:
        yield
    finally:
        sim_provider.set_mode("normal")
