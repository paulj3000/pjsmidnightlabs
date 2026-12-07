"""Execution safety checks shared by dispatch, dispatch-preview, claim and lease renewal.

Every function returns a list of human-readable reasons (empty = allowed). The claim path re-checks *all* of
them at claim time, whatever was true at dispatch time.
"""

from __future__ import annotations

from typing import Any

from .common import COMMAND_TEMPLATES, UNVERIFIED_PROVIDERS
from .jobstore import approval_matches, execution_hash, prompt_hash


def requires_approval(settings: dict[str, Any], policy: dict[str, Any], agent: dict[str, Any] | None) -> bool:
    if agent is not None and agent.get("approval_policy", "always") == "always":
        return True
    return bool(settings.get("require_approval", True)) or bool(policy.get("require_approval", True))


def account_reasons(settings: dict[str, Any]) -> list[str]:
    reasons = []
    if not settings.get("remote_execution_enabled"):
        reasons.append("Remote execution is disabled for the account.")
    if settings.get("emergency_stop"):
        reasons.append("The account emergency stop is active.")
    return reasons


def project_reasons(policy: dict[str, Any], job: dict[str, Any]) -> list[str]:
    reasons = []
    if not policy.get("execution_enabled"):
        reasons.append("Remote execution is disabled for the project.")
    if policy.get("kill_switch"):
        reasons.append("The project kill switch is active.")
    if job.get("provider") not in (policy.get("allowed_providers") or []):
        reasons.append(f"The provider {job.get('provider')} is not allowed by the project.")
    if job.get("repository") not in (policy.get("allowed_repositories") or []):
        reasons.append(f"The repository {job.get('repository')} is not in the project's allowed repositories.")
    return reasons


def agent_reasons(agent: dict[str, Any] | None, execution: dict[str, Any] | None, job: dict[str, Any]) -> list[str]:
    if agent is None:
        return ["The agent profile no longer exists."]
    reasons = []
    if not agent.get("enabled", True):
        reasons.append("The agent profile is disabled.")
    if agent.get("provider") != job.get("provider"):
        reasons.append("The agent profile's provider changed since the job was created.")
    project_ids = agent.get("project_ids") or []
    if project_ids and job.get("project_id") not in project_ids:
        reasons.append("The agent profile is not associated with this project.")
    repos = agent.get("repositories") or []
    if repos and job.get("repository") not in repos:
        reasons.append("The repository is not in the agent profile's repositories.")
    if execution is None:
        reasons.append("The agent profile has no execution profile.")
    else:
        if execution.get("provider") != job.get("provider"):
            reasons.append("The execution profile's provider does not match the job.")
        if execution.get("provider") in UNVERIFIED_PROVIDERS and not execution.get("acknowledge_unverified"):
            reasons.append("The execution profile uses an unverified provider without acknowledgement.")
    if job.get("command_template") not in COMMAND_TEMPLATES.get(str(job.get("provider")), ()):
        reasons.append("The job's command template is not valid for its provider.")
    return reasons


def approval_reasons(job: dict[str, Any], needs_approval: bool) -> list[str]:
    reasons = []
    if prompt_hash(job) != job.get("prompt_hash") or execution_hash(job) != job.get("execution_hash"):
        reasons.append("The job's prompt hash does not match its content.")
    if needs_approval and not approval_matches(job):
        reasons.append("The job is not approved for its current prompt.")
    return reasons


def host_reasons(
    host: dict[str, Any] | None,
    job: dict[str, Any],
    agent: dict[str, Any] | None,
    *,
    status: str | None = None,
) -> list[str]:
    """Host-level safety (``status`` given = dispatch-time check that also refuses offline hosts)."""
    if host is None:
        return ["The host does not exist."]
    reasons = []
    if not host.get("enabled", True):
        reasons.append("The host is disabled.")
    if not host.get("execution_enabled"):
        reasons.append("Remote execution is disabled on the host.")
    if host.get("maintenance"):
        reasons.append("The host is in maintenance.")
    if not host.get("local_execution_enabled"):
        reasons.append("The host's local configuration does not enable execution.")
    if host.get("status") == "deregistered" or host.get("deregistered_at"):
        reasons.append("The host is deregistered.")
    supported = host.get("supported_project_ids") or []
    if supported and job.get("project_id") not in supported:
        reasons.append("The host does not support this project.")
    if agent is not None and agent.get("host_id") and agent.get("host_id") != host.get("host_id"):
        reasons.append("The agent profile is bound to another host.")
    providers = {
        p.get("provider"): p for p in (host.get("providers") or []) if isinstance(p, dict) and p.get("provider")
    }
    entry = providers.get(job.get("provider"))
    if not entry or not entry.get("available"):
        reasons.append(f"The provider {job.get('provider')} is not available on the host.")
    if status in ("offline", "unknown"):
        reasons.append("The host is offline." if status == "offline" else "The host has not sent a heartbeat yet.")
    return reasons
