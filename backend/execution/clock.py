"""Clock of the execution workstream (one seam so tests can move time deterministically).

Modules import ``now``/``now_iso``/``after`` by name; tests shift time by setting ``OFFSET``.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from shared.timeutil import iso
from shared.timeutil import now as _now

OFFSET = timedelta()


def now() -> datetime:
    return _now() + OFFSET


def now_iso() -> str:
    return iso(now())


def after(seconds: float) -> str:
    return iso(now() + timedelta(seconds=seconds))
