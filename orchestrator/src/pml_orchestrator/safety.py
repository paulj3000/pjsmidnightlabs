"""Fixed safety rules shared by every module. Mirrors backend/execution/common.py where they overlap."""

from __future__ import annotations

import os
import re

PROVIDERS = ("claude_code", "codex", "copilot_cli", "opencode", "custom", "simulated")
COMMAND_TEMPLATES: dict[str, tuple[str, ...]] = {
    "claude_code": ("claude_code_print",),
    "codex": ("codex_exec",),
    "copilot_cli": ("copilot_prompt",),
    "opencode": ("opencode_run",),
    "custom": ("custom_local",),
    "simulated": ("simulated_success", "simulated_failure", "simulated_slow", "simulated_crash"),
}
OPERATION_MODES = ("monitoring", "managed", "hybrid")
HOST_OUTCOMES = ("completed", "failed", "timed_out", "cancelled", "interrupted")
ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# Never forwarded to agent processes, whatever an allowlist says.
ENV_DENYLIST = frozenset(
    {
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "PML_HOST_CREDENTIAL",
        "PML_API_KEY",
        "PML_ENROLLMENT_TOKEN",
    }
)
# Base variables every agent process gets (if set in the service environment).
BASE_ENV = ("PATH", "HOME", "LANG")
MAX_EVENTS_PER_REQUEST = 200
MAX_EVENT_MESSAGE = 8000

# Permission-bypass options of the supported CLIs. They are never generated, and any argv containing one
# (including locally configured custom/copilot templates) is refused.
FORBIDDEN_ARG_FRAGMENTS = (
    "--dangerously-skip-permissions",
    "bypasspermissions",
    "--dangerously-bypass-approvals-and-sandbox",
    "danger-full-access",
    "--yolo",
    "--allow-all-tools",
    "--allow-all-paths",
)
# Whole-token permission-bypass options (``--flag`` or ``--flag=value``); matched exactly because shorter
# fragments would also hit unrelated options. ``--auto`` is OpenCode's "approve everything not denied".
FORBIDDEN_ARGS_EXACT = ("--auto",)
JOB_ID_RE = re.compile(r"^job_[0-9a-z]{26}$")
AGENT_PROFILE_ID_RE = re.compile(r"^agp_[0-9a-z]{26}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,99}$")
TOOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}(?:\([^(),\n\r]{0,200}\))?$")
BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)(?!.*@\{)[A-Za-z0-9._/-]{1,200}(?<![./])(?<!\.lock)$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


class SafetyError(Exception):
    """A request violates a local safety rule. The message is safe to report (no secrets, no paths)."""


def effective_uid() -> int:
    return os.geteuid() if hasattr(os, "geteuid") else -1


def refuse_root_execution() -> None:
    """Agent execution never runs as root/administrator (spec §23). There is no override."""
    if effective_uid() == 0:
        raise SafetyError("refusing to execute jobs as root; run the Orchestrator as an unprivileged user")


def check_argv_safe(argv: list[str]) -> None:
    if not argv or not all(isinstance(a, str) for a in argv):
        raise SafetyError("command must be a non-empty list of strings")
    for arg in argv:
        low = arg.lower()
        if "\x00" in arg:
            raise SafetyError("command contains a NUL byte")
        for fragment in FORBIDDEN_ARG_FRAGMENTS:
            if fragment in low:
                raise SafetyError("command contains a permission-bypass option, which is never allowed")
        for flag in FORBIDDEN_ARGS_EXACT:
            if low == flag or low.startswith(flag + "="):
                raise SafetyError("command contains a permission-bypass option, which is never allowed")
