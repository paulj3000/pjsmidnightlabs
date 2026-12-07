"""Aggregates the QA Manager's dashboard routes (merged into ``dashboard.handler.ROUTES``).

Each QA module exports a ``ROUTES`` dict of ``"METHOD /path": fn(ctx)``. Every
route in this table must also be registered in ``amplify/pml/resources.ts``
(enforced by ``tests/test_qa_routes.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import automated, cases, defects, evidence, overview, plans, readiness, regression, runs, settings

QA_ROUTES: dict[str, Callable[[Any], dict]] = {}
for _module in (settings, plans, cases, runs, defects, evidence, automated, regression, readiness, overview):
    for _key, _fn in _module.ROUTES.items():
        if _key in QA_ROUTES:
            raise RuntimeError(f"duplicate QA route {_key}")
        QA_ROUTES[_key] = _fn
