"""Aggregates the Task Manager's dashboard routes (merged into ``dashboard.handler.ROUTES``).

Each module exports a ``ROUTES`` dict of ``"METHOD /path": fn(ctx)``. Every route
here must also be registered in ``amplify/pml/resources.ts`` (enforced by
``tests/test_qa_routes.py``-style checks in ``tests/test_work_routes.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import (
    branches,
    corrective,
    dependencies,
    milestones,
    overview,
    requirements,
    settings,
    task_github,
    tasks,
    views,
    wip,
)

WORK_ROUTES: dict[str, Callable[[Any], dict]] = {}
for _module in (
    settings,
    tasks,
    dependencies,
    views,
    requirements,
    milestones,
    overview,
    corrective,
    task_github,
    branches,
    wip,
):
    for _key, _fn in _module.ROUTES.items():
        if _key in WORK_ROUTES:
            raise RuntimeError(f"duplicate work route {_key}")
        WORK_ROUTES[_key] = _fn
