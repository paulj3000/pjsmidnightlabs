"""Agent status model (v0.2).

Two independent signals are kept apart on purpose:

* **Reported status** – what the agent says it is doing (``working``,
  ``blocked`` …). Free text is accepted for backwards compatibility; it is
  normalised to one of :data:`AGENT_STATUSES` (``unknown`` when unrecognised)
  and the original text is preserved.
* **Connectivity** – what the platform *observes*: when the agent was last
  heard from (heartbeat or any report) compared with configurable thresholds.

The status shown on dashboards (:func:`effective_status`) prefers the
observation when the agent has gone silent: an agent that reported
``working`` but stopped sending heartbeats is shown as ``offline``.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .timeutil import now, parse_iso

AGENT_STATUSES = (
    "unknown",
    "online",
    "offline",
    "idle",
    "assigned",
    "working",
    "testing",
    "reviewing",
    "blocked",
    "completed",
    "failed",
)
ACTIVE_STATUSES = frozenset({"assigned", "working", "testing", "reviewing"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "offline"})
CONNECTIVITY = ("online", "late", "offline", "unknown")

DEFAULT_HEARTBEAT_WARNING_MINUTES = 5
DEFAULT_HEARTBEAT_OFFLINE_MINUTES = 15

_SYNONYMS = {
    "working": {
        "working",
        "work",
        "running",
        "run",
        "in_progress",
        "inprogress",
        "busy",
        "active",
        "started",
        "start",
        "coding",
        "implementing",
        "developing",
        "building",
        "processing",
    },
    "completed": {
        "completed",
        "complete",
        "done",
        "success",
        "succeeded",
        "successful",
        "finished",
        "released",
        "passed",
        "merged",
        "ok",
    },
    "failed": {"failed", "fail", "failure", "error", "errored", "crashed", "aborted"},
    "blocked": {"blocked", "stuck", "waiting", "needs_input", "needs_help", "on_hold", "paused"},
    "idle": {"idle", "ready", "available", "waiting_for_work", "standby"},
    "assigned": {"assigned", "queued", "claimed", "pending", "scheduled"},
    "testing": {"testing", "test", "qa", "verifying", "validating"},
    "reviewing": {"reviewing", "review", "in_review", "code_review", "awaiting_review"},
    "offline": {"offline", "stopped", "shutdown", "shut_down", "disconnected", "terminated"},
    "online": {"online", "connected", "alive", "up", "heartbeat"},
    "unknown": {"unknown"},
}
_LOOKUP = {alias: canonical for canonical, aliases in _SYNONYMS.items() for alias in aliases}


def normalize_status(raw: str | None) -> str | None:
    """Map free-text status to a canonical status; None when nothing was reported."""
    if raw is None:
        return None
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if not key:
        return None
    return _LOOKUP.get(key, "unknown")


def last_seen(agent: dict) -> str | None:
    values = [v for v in (agent.get("last_heartbeat_at"), agent.get("last_reported_at")) if v]
    return max(values) if values else None


def connectivity(
    seen: str | None,
    warning_minutes: int = DEFAULT_HEARTBEAT_WARNING_MINUTES,
    offline_minutes: int = DEFAULT_HEARTBEAT_OFFLINE_MINUTES,
    at: datetime | None = None,
) -> str:
    if not seen:
        return "unknown"
    try:
        when = parse_iso(seen)
    except ValueError:
        return "unknown"
    age = (at or now()) - when
    if age <= timedelta(minutes=warning_minutes):
        return "online"
    if age <= timedelta(minutes=offline_minutes):
        return "late"
    return "offline"


def effective_status(reported: str | None, observed: str) -> str:
    if observed == "offline" and reported not in TERMINAL_STATUSES:
        return "offline"
    if reported and reported != "unknown":
        return reported
    if observed in ("online", "late"):
        return "online"
    return reported or "unknown"
