"""Shared enums, ids, defaults and the job lifecycle of the Remote Orchestrator.

Security defaults (owner requirement): remote execution, automatic dispatch, host execution
and project execution are all OFF until an account explicitly enables them.
"""

from __future__ import annotations

import re
from typing import Any

from shared.errors import not_found
from shared.ids import ulid

# ---------------------------------------------------------------- defaults

DEFAULT_SETTINGS: dict[str, Any] = {
    "remote_execution_enabled": False,
    "automatic_dispatch_enabled": False,
    "emergency_stop": False,  # account kill switch: no claims, cancel requested on all leased jobs
    "require_approval": True,
    "reapprove_on_prompt_change": True,
    "heartbeat_interval_seconds": 60,
    "delayed_after_seconds": 180,
    "offline_after_seconds": 600,
    "lease_seconds": 300,
    "max_attempts": 3,
    "cpu_warning_percent": 90,
    "memory_warning_percent": 90,
    "disk_warning_percent": 90,
    "log_retention_days": 30,
}
DEFAULT_PROJECT_POLICY: dict[str, Any] = {
    "execution_enabled": False,
    "kill_switch": False,
    "automatic_dispatch_enabled": False,
    "allowed_repositories": [],  # "owner/repo"; empty = none allowed
    "allowed_providers": [],
    "require_approval": True,
}
ENABLE_CONFIRMATION = "ENABLE REMOTE EXECUTION"

# ---------------------------------------------------------------- hosts

HOST_STATUSES = ("online", "delayed", "offline", "busy", "maintenance", "disabled", "unknown")
OPERATING_SYSTEMS = ("linux", "wsl", "windows", "macos")
ARCHITECTURES = ("x86_64", "arm64", "other")
ENROLLMENT_TTL_DEFAULT = 3600
ENROLLMENT_TTL_MAX = 86400
CREDENTIAL_ROTATION_GRACE_SECONDS = 900
HEARTBEAT_SAMPLE_SECONDS = 300
CLOCK_SKEW_SECONDS = 300
OPERATION_MODES = ("monitoring", "managed", "hybrid")

# ---------------------------------------------------------------- agents / providers

AGENT_ROLES = (
    "software_developer",
    "backend_developer",
    "frontend_developer",
    "full_stack_developer",
    "game_developer",
    "infrastructure_engineer",
    "database_engineer",
    "qa_engineer",
    "security_engineer",
    "code_reviewer",
    "integration_engineer",
    "documentation_engineer",
    "release_engineer",
    "project_coordinator",
    "general_purpose",
)
# Provider ids. ``simulated`` exists for tests and demonstrations and is clearly labelled as such.
PROVIDERS = ("claude_code", "codex", "copilot_cli", "opencode", "custom", "simulated")
UNVERIFIED_PROVIDERS = frozenset({"copilot_cli"})  # official docs not verified; requires explicit opt-in
# Fixed command templates the Orchestrator knows. The website can choose a template and
# validated parameters; it can never send a command string.
COMMAND_TEMPLATES = {
    "claude_code": ("claude_code_print",),
    "codex": ("codex_exec",),
    "copilot_cli": ("copilot_prompt",),
    "opencode": ("opencode_run",),
    "custom": ("custom_local",),  # resolved to a command defined only in the host's local config
    "simulated": ("simulated_success", "simulated_failure", "simulated_slow", "simulated_crash"),
}
BRANCH_STRATEGIES = ("task_branch", "existing_branch", "no_branch")

# The coding agent *runtime* (the program the host runs) is kept separate from the *AI model provider* (whose
# model it calls) and the model. ``provider`` (above) is the stored runtime id and stays the source of truth for
# compatibility; ``runtime`` is its public name. OpenCode can call many model providers.
RUNTIMES = ("claude_code", "codex", "copilot", "opencode", "custom", "simulated")
PROVIDER_RUNTIME = {
    "claude_code": "claude_code",
    "codex": "codex",
    "copilot_cli": "copilot",
    "opencode": "opencode",
    "custom": "custom",
    "simulated": "simulated",
}
RUNTIME_PROVIDER = {runtime: provider for provider, runtime in PROVIDER_RUNTIME.items()}
MODEL_PROVIDERS = ("anthropic", "openai", "google", "bedrock", "openrouter", "ollama", "other")
# Default model provider when a profile does not say (existing profiles keep working unchanged).
RUNTIME_DEFAULT_MODEL_PROVIDER = {"claude_code": "anthropic", "codex": "openai"}
# OpenCode model ids are "<opencode provider id>/<model>"; the prefix decides the model provider.
OPENCODE_MODEL_PROVIDERS = {
    "anthropic": "anthropic",
    "openai": "openai",
    "google": "google",
    "google-vertex": "google",
    "amazon-bedrock": "bedrock",
    "openrouter": "openrouter",
    "ollama": "ollama",
}


def runtime_for(provider: Any) -> str | None:
    return PROVIDER_RUNTIME.get(provider) if isinstance(provider, str) else None


def derived_model_provider(provider: Any, model: Any) -> str | None:
    """Model provider implied by the runtime and model (``None`` when it cannot be known)."""
    if provider == "opencode":
        if isinstance(model, str) and "/" in model:
            return OPENCODE_MODEL_PROVIDERS.get(model.split("/", 1)[0], "other")
        return None
    return RUNTIME_DEFAULT_MODEL_PROVIDER.get(provider) if isinstance(provider, str) else None


ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# Variables never forwarded to agent processes, whatever an allowlist says.
ENV_DENYLIST = frozenset({"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "PML_HOST_CREDENTIAL"})

# ---------------------------------------------------------------- jobs

JOB_STATUSES = (
    "draft",
    "awaiting_approval",
    "queued",
    "scheduled",
    "claimed",
    "starting",
    "running",
    "cancelling",
    "cancelled",
    "completed",
    "failed",
    "timed_out",
    "interrupted",
    "recovery_required",
    "expired",
)
LEASED_STATUSES = frozenset({"claimed", "starting", "running", "cancelling"})
TERMINAL_STATUSES = frozenset({"cancelled", "completed", "failed", "timed_out", "expired"})
# Before "running" the agent has not been started, so no side effects are possible.
PRE_EXECUTION_STATUSES = frozenset({"claimed", "starting"})
RETRYABLE_STATUSES = frozenset({"failed", "timed_out", "interrupted", "expired"})
HOST_OUTCOMES = ("completed", "failed", "timed_out", "cancelled", "interrupted")
PRIORITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "backlog": 4}

# User/maintenance transitions (host transitions are validated by lease + fence in the orchestrator API).
JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"awaiting_approval", "queued", "cancelled"}),
    "awaiting_approval": frozenset({"queued", "scheduled", "draft", "cancelled", "expired"}),
    "queued": frozenset({"claimed", "scheduled", "cancelled", "expired", "awaiting_approval"}),
    "scheduled": frozenset({"queued", "claimed", "cancelled", "expired", "awaiting_approval"}),
    "claimed": frozenset({"starting", "running", "cancelling", "queued", "interrupted"}),
    "starting": frozenset({"running", "cancelling", "failed", "queued", "interrupted"}),
    "running": frozenset({"completed", "failed", "timed_out", "cancelling", "interrupted", "recovery_required"}),
    "cancelling": frozenset({"cancelled", "completed", "failed", "recovery_required"}),
    "interrupted": frozenset({"queued", "recovery_required", "cancelled"}),
    "recovery_required": frozenset({"queued", "failed", "completed", "cancelled"}),  # via reconcile only
    "failed": frozenset({"queued"}),  # retry
    "timed_out": frozenset({"queued"}),
    "expired": frozenset({"queued"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
}
# v0.5.1 cost enforcement contract (docs/orchestrator/budgets.md). ``limits.cost_enforcement`` in the job
# assignment and the optional completion ``usage.cost_kind`` use COST_KINDS; a lease renewal answered with
# ``cancel: true`` carries one of CANCEL_REASONS.
COST_KINDS = ("provider_reported", "estimated", "subscription", "unknown")
CANCEL_REASONS = ("budget_exhausted", "time_limit", "emergency_stop", "execution_stopped", "cancel_requested")
DEFAULT_MAX_OFFLINE_SECONDS = 300
MAX_OFFLINE_SECONDS = 3600
RECONCILE_RESOLUTIONS = ("mark_failed", "retry", "mark_completed_manually", "cancel")
LOG_STREAMS = ("stdout", "stderr", "event")
LOG_LEVELS = ("debug", "info", "warning", "error")
MAX_EVENTS_PER_REQUEST = 200
MAX_EVENT_MESSAGE = 8000
MAX_LOG_BYTES_PER_ATTEMPT = 5 * 1024 * 1024

PROMPT_KINDS = (
    "feature",
    "bug_fix",
    "defect_correction",
    "code_review",
    "test_development",
    "security_audit",
    "infrastructure",
    "documentation",
    "integration",
    "release_preparation",
)
PROMPT_VARIABLES = (
    "project_name",
    "task_key",
    "task_title",
    "task_description",
    "acceptance_criteria",
    "repository",
    "base_branch",
    "target_branch",
    "defects",
    "test_cases",
    "agent_role",
    "constraints",
)

# ---------------------------------------------------------------- ids

ID_PREFIXES = {
    "host": "hst",
    "enrollment": "enr",
    "agent_profile": "agp",
    "execution_profile": "exp",
    "job": "job",
    "approval": "jap",
    "prompt": "ptm",
    "rule": "rul",
    "rule_execution": "rux",
    "recommendation": "rec",
    "worktree": "wtr",
    "artifact": "art",
}
_ID_RES = {kind: re.compile(rf"^{prefix}_[0-9a-z]{{26}}$") for kind, prefix in ID_PREFIXES.items()}


def new_id(kind: str) -> str:
    return f"{ID_PREFIXES[kind]}_{ulid().lower()}"


def is_id(kind: str, value: Any) -> bool:
    return isinstance(value, str) and bool(_ID_RES[kind].match(value))


def check_id(kind: str, value: Any, label: str | None = None) -> str:
    if not is_id(kind, value):
        raise not_found(f"{label or kind.replace('_', ' ').capitalize()} not found.")
    return value
