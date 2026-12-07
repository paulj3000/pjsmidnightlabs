"""Scheduled entry point (EventBridge, every minute) for the host offline evaluator.

:func:`hosts.health.evaluate_hosts` takes an optional ``at`` datetime, so it cannot be the Lambda handler
directly (EventBridge would pass its event as ``at``). This wrapper ignores the event and returns the counts.
"""

from __future__ import annotations

from typing import Any

from . import health


def handler(event: Any = None, context: Any = None) -> dict[str, int]:
    return health.evaluate_hosts()
