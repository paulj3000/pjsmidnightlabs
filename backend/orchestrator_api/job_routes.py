"""Job routes of the Orchestrator API (jobs workstream): claim, lease, events, complete.
``ROUTES`` maps "METHOD /path" to fn(event, ctx: auth.HostContext) -> response dict."""

from __future__ import annotations

ROUTES: dict = {}
