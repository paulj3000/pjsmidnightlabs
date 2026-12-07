"""Optional structured report context (SDK 2.1, server v0.5.1).

    from pjsmidnightlabs import Reporter, ReportContext

    reporter.report(
        "Builder",
        "Opened pull request",
        status="reviewing",
        context=ReportContext(job_id="job_…", attempt=1, repository="org/web", branch="feature/x",
                              provider="claude", duration_seconds=81.5,
                              provider_costs={"cost_usd": 0.42, "input_tokens": 1200}),
    )

Everything is optional. Identifiers are labels shown on the dashboard; they never grant permissions.
Costs are the values your provider reported (they are shown as provider-reported, not as billing).
The context travels in an additive ``context`` object; when an older server does not know that object the
SDK resends the report once without it (overlapping fields such as the repository or project id are then
sent in the older top-level form), so reporting keeps working.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

#: Keys of the wire ``context`` object (see ``ReportContext``).
STRUCTURED_CONTEXT_FIELDS = frozenset(
    {
        "host_id",
        "agent_id",
        "project_id",
        "task_id",
        "job_id",
        "attempt",
        "session_id",
        "repository",
        "branch",
        "commit_sha",
        "pull_request",
        "provider",
        "model",
        "duration_seconds",
        "resource_usage",
        "provider_costs",
    }
)
RESOURCE_USAGE_FIELDS = frozenset(
    {"cpu_seconds", "max_memory_bytes", "process_count", "output_bytes", "disk_written_bytes"}
)
PROVIDER_COST_FIELDS = frozenset(
    {"cost_usd", "input_tokens", "output_tokens", "total_tokens", "cache_read_tokens", "cache_write_tokens"}
)
_STRINGS = ("host_id", "agent_id", "project_id", "task_id", "job_id", "session_id", "repository", "branch")
_STRINGS += ("commit_sha", "provider", "model")


@dataclass(frozen=True)
class ReportContext:
    """Where and how a piece of agent work ran. Every field is optional."""

    host_id: str | None = None
    agent_id: str | None = None
    project_id: str | None = None
    task_id: str | None = None
    job_id: str | None = None
    attempt: int | None = None
    session_id: str | None = None
    repository: str | None = None
    branch: str | None = None
    commit_sha: str | None = None
    pull_request: int | None = None
    provider: str | None = None
    model: str | None = None
    duration_seconds: float | None = None
    resource_usage: dict[str, Any] | None = None
    provider_costs: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """The wire form: only the fields that are set."""
        return {f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None}


def check_structured_context(ctx: dict[str, Any]) -> str | None:
    """Light local checks (the server validates formats). Returns an error text or None."""
    unknown = sorted(str(k) for k in set(ctx) - STRUCTURED_CONTEXT_FIELDS)
    if unknown:
        return f"unknown context fields: {', '.join(unknown)}"
    for key in _STRINGS:
        value = ctx.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 255):
            return f"context.{key} must be a non-empty string"
    for key in ("attempt", "pull_request"):
        value = ctx.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
            return f"context.{key} must be a positive integer"
    duration = ctx.get("duration_seconds")
    if duration is not None and (isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration < 0):
        return "context.duration_seconds must be a non-negative number"
    for key, allowed in (("resource_usage", RESOURCE_USAGE_FIELDS), ("provider_costs", PROVIDER_COST_FIELDS)):
        value = ctx.get(key)
        if value is None:
            continue
        if not isinstance(value, dict):
            return f"context.{key} must be a dict"
        extra = sorted(str(k) for k in set(value) - allowed)
        if extra:
            return f"unknown context.{key} fields: {', '.join(extra)}"
        for name, number in value.items():
            if number is not None and (isinstance(number, bool) or not isinstance(number, (int, float)) or number < 0):
                return f"context.{key}.{name} must be a non-negative number"
    return None


def downgrade_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the payload for a server that predates the ``context`` object.

    The ``context`` object is removed; overlapping fields are moved to the older top-level form when the
    caller did not already send them there (``project_id``, ``session_id``, ``git``, ``ai``).
    """
    out = dict(payload)
    ctx = out.pop("context", None)
    if not isinstance(ctx, dict):
        return out
    for key in ("project_id", "session_id"):
        if ctx.get(key) is not None and key not in out:
            out[key] = ctx[key]
    git = {k: ctx[k] for k in ("repository", "branch", "commit_sha", "pull_request") if ctx.get(k) is not None}
    if git and "git" not in out:
        out["git"] = git
    ai = {k: ctx[k] for k in ("provider", "model") if ctx.get(k) is not None}
    if ai and "ai" not in out:
        out["ai"] = ai
    return out


def is_unknown_context_rejection(status_code: int | None, error: str | None, details: Any) -> bool:
    """True when an (older) server rejected the report only because it does not know ``context``."""
    if status_code != 422 or error != "validation_error" or not isinstance(details, list) or not details:
        return False
    for item in details:
        if not isinstance(item, dict):
            return False
        names = str(item.get("field") or "").split(",")
        if "context" not in names or not str(item.get("issue") or "").startswith("unknown field"):
            return False
    return True


__all__ = ["STRUCTURED_CONTEXT_FIELDS", "ReportContext", "downgrade_payload", "is_unknown_context_rejection"]
