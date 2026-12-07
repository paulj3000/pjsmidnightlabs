"""Host lifecycle routes of the Orchestrator API (hosts workstream): register, config, heartbeat,
worktrees, credentials/rotate, unregister. ``ROUTES`` maps "METHOD /path" to fn(event, ctx|None)."""

from __future__ import annotations

ROUTES: dict = {}
