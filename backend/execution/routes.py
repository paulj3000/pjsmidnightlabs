"""Aggregates the v0.5 dashboard routes (merged into ``dashboard.handler.ROUTES``).

The host-facing API (``/v1/orchestrator/*``) is not here: it is served by
``orchestrator_api.handler`` on its own Lambda with host-credential authentication.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hosts import enrollment, health, hosts
from rules import api as rules_api

from . import budgets, command_center, dispatch, jobs, logs, profiles, prompts, settings

V5_ROUTES: dict[str, Callable[[Any], dict]] = {}
for _module in (
    settings,
    profiles,
    prompts,
    jobs,
    dispatch,
    logs,
    command_center,
    enrollment,
    hosts,
    health,
    rules_api,
    budgets,
):
    for _key, _fn in _module.ROUTES.items():
        if _key in V5_ROUTES:
            raise RuntimeError(f"duplicate v0.5 route {_key}")
        V5_ROUTES[_key] = _fn
