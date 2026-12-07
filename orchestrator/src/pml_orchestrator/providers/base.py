"""Provider adapter interface.

An adapter turns a fixed command template plus validated parameters into an argv list. It never accepts a
command string, never adds permission-bypass options, and refuses parameters it does not know.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pml_orchestrator.config import ProviderConfig
from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.redact import redact_text
from pml_orchestrator.safety import COMMAND_TEMPLATES, MODEL_RE, SafetyError, check_argv_safe

PARAMETER_KEYS = frozenset(
    {"model", "max_turns", "sandbox", "allowed_tools", "agent", "shell_commands", "web_fetch", "web_search", "edit"}
)
# The server accepts a provider version only as a short token (``[A-Za-z0-9][A-Za-z0-9._:-]{0,127}``).
_VERSION_TOKEN_RE = re.compile(r"\d+(?:\.\d+)+(?:-[0-9A-Za-z.]+)?")


def fact_version(raw: str | None) -> str | None:
    """The version token of a ``--version`` line (``"2.1.0 (Claude Code)"`` → ``"2.1.0"``), else ``None``."""
    if not raw:
        return None
    match = _VERSION_TOKEN_RE.search(raw)
    return match.group(0)[:64] if match else None


AUTH_STATES = ("authenticated", "unauthenticated", "unknown")
COST_ENFORCEMENT_KINDS = ("provider_reported", "estimated", "subscription", "unknown")
USAGE_REPORTING_KINDS = ("tokens_and_cost", "tokens", "none", "unknown")
CANCELLATION_KINDS = ("process_group", "none")
ISOLATION_KINDS = ("provider_sandbox", "none")
EVENT_KINDS = ("progress", "warning", "error", "completion", "usage")
PROBE_TIMEOUT_SECONDS = 15
AUTH_CACHE_SECONDS = 3600
_MAX_EVENT_TEXT = 300
# (provider, binary path) -> (monotonic time, AuthResult). Auth checks start a process; heartbeats reuse results.
_AUTH_CACHE: dict[tuple[str, str], tuple[float, AuthResult]] = {}


def version_tuple(raw: str | None) -> tuple[int, ...] | None:
    """``"2.1.41 (Claude Code)"`` → ``(2, 1, 41)``; ``None`` when no dotted version is present."""
    token = fact_version(raw)
    if not token:
        return None
    return tuple(int(p) for p in token.split("-", 1)[0].split("."))


@dataclass
class AuthResult:
    """Result of an official, non-interactive authentication status command. Never holds command output."""

    status: str = "unknown"  # one of AUTH_STATES
    billing: str | None = None  # "subscription" | "api" | None (unknown) — coarse, never an identity
    detail: str = "not checked"


@dataclass
class ProbeResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass
class ProviderStatus:
    provider: str
    available: bool
    version: str | None = None
    authenticated: bool | None = None  # None = unknown (no documented non-interactive check, or not checked)
    enabled: bool = False
    verified: bool = True
    detail: str | None = None
    auth_status: str = "unknown"
    auth_detail: str | None = None
    capabilities: dict[str, Any] = field(default_factory=dict)
    # Whether the status is sent to the website. Runtimes added after v0.5 (OpenCode) are reported only once the
    # owner enabled them locally, so an Orchestrator upgrade never breaks heartbeats to an older server.
    reportable: bool = True

    def to_fact(self) -> dict[str, Any]:
        fact: dict[str, Any] = {
            "provider": self.provider,
            "available": self.available,
            "version": fact_version(self.version),
            "authenticated": self.authenticated,
        }
        if self.capabilities:
            fact["capabilities"] = dict(self.capabilities)
        return fact


@dataclass
class CommandContext:
    worktree: str
    prompt_path: str
    # From the job assignment's ``limits.max_cost_usd`` (optional). Adapters whose CLI enforces a spending cap
    # itself pass it on (Claude Code: ``--max-budget-usd``); others ignore it.
    max_cost_usd: float | None = None
    # Private per-job directory (0700, outside the worktree, removed after the job) for adapters that need
    # their own HOME/config (OpenCode lockdown). ``None`` for dry runs: nothing may be written then.
    job_dir: str | None = None
    # From ``limits.max_tokens`` (optional).
    max_tokens: int | None = None
    # The runner's generic minimal environment (base names + job ∩ local allowlist). Adapters that build their
    # own environment (OpenCode) take allowlisted names from here; never logged.
    base_env: dict[str, str] | None = field(default=None, repr=False)


def _short(text: Any, limit: int = _MAX_EVENT_TEXT) -> str:
    return redact_text(str(text))[:limit]


def json_event(line: str) -> dict[str, Any] | None:
    """A JSON object line, else ``None`` (plain text, partial lines and non-object JSON are not events)."""
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class ProviderAdapter:
    name = "base"
    default_binary: str | None = None
    supported_params: frozenset[str] = frozenset()
    supports_unattended = True
    verified = True
    # Capability metadata (reported to the server, shown on the host page). Values come from the provider's
    # documentation as recorded in docs/orchestrator/provider-cli-verification.md — not from real runs.
    usage_reporting = "unknown"
    live_usage = False  # usage is reported while the job runs (not only at the end)
    cost_enforcement = "unknown"
    cancellation = "process_group"  # the Orchestrator stops the agent's whole process group
    resource_isolation = "none"  # provider-native sandbox; host-level isolation is reported separately
    # Completion ``usage.cost_kind`` when the website did not send ``limits.cost_enforcement`` (None: the runner
    # decides from what was reported).
    reported_cost_kind: str | None = None
    # An error event in the output fails the run even when the CLI exits 0 (parse_output's ``provider_error``).
    error_event_fails_run = False

    def __init__(self, config: ProviderConfig | None = None) -> None:
        self.config = config or ProviderConfig(name=self.name)
        self.usage: dict[str, Any] = {}
        self.usage_callback: Callable[[dict[str, Any]], None] | None = None

    @property
    def templates(self) -> tuple[str, ...]:
        return COMMAND_TEMPLATES.get(self.name, ())

    # ------------------------------------------------------------------ detection

    def binary_path(self) -> str | None:
        binary = self.config.binary or self.default_binary
        if not binary:
            return None
        if os.path.isabs(binary):
            return binary if os.path.isfile(binary) and os.access(binary, os.X_OK) else None
        return shutil.which(binary)

    def probe(self, args: list[str]) -> ProbeResult | None:
        """Run ``<binary> <args>`` for a diagnostic (version / auth status only — never a prompt or a job).

        stdin is closed (no interactive prompt can wait for input), no shell, minimal environment, short timeout.
        """
        path = self.binary_path()
        if not path:
            return None
        argv = [path, *args]
        check_argv_safe(argv)
        try:
            out = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=PROBE_TIMEOUT_SECONDS,
                shell=False,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/"), "LANG": "C"},
                check=False,
            )
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        return ProbeResult(out.returncode, out.stdout or "", out.stderr or "")

    def version(self) -> str | None:
        res = self.probe(["--version"])
        if res is None:
            return None
        line = (res.stdout or res.stderr or "").strip().splitlines()
        return redact_text(line[0])[:100] if line else None

    def check_auth(self, version: str | None) -> AuthResult:
        """Provider-specific official auth status command. The default: no documented check → unknown."""
        return AuthResult(detail="no documented non-interactive authentication check")

    def auth_status(self, version: str | None = None, *, fresh: bool = False) -> AuthResult:
        path = self.binary_path()
        if not path:
            return AuthResult(detail="program not found")
        key = (self.name, path)
        cached = _AUTH_CACHE.get(key)
        if cached and not fresh and time.monotonic() - cached[0] < AUTH_CACHE_SECONDS:
            return cached[1]
        result = self.check_auth(version)
        _AUTH_CACHE[key] = (time.monotonic(), result)
        return result

    def execution_available(self, installed: bool) -> bool:
        return bool(installed and self.config.enabled and self.supports_unattended)

    def capabilities(self, *, installed: bool, version: str | None, auth: AuthResult) -> dict[str, Any]:
        cost = self.cost_enforcement
        if auth.billing == "subscription":
            cost = "subscription"
        return {
            "installed": installed,
            "enabled": self.config.enabled,
            "verified": self.verified,
            "version": fact_version(version),
            "auth_status": auth.status,
            "execution_available": self.execution_available(installed),
            "cost_enforcement": cost,
            "usage_reporting": self.usage_reporting,
            "live_usage": self.live_usage,
            "cancellation": self.cancellation,
            "resource_isolation": self.resource_isolation,
        }

    def detect(self, *, check_auth: bool | None = None, fresh_auth: bool = False) -> ProviderStatus:
        """Availability, version and (only when asked, or enabled locally) authentication status.

        ``check_auth=None`` follows the local ``check_auth`` setting. Only ``--version`` and documented auth status
        commands are run; a prompt or a job is never started here.
        """
        path = self.binary_path()
        status = ProviderStatus(
            provider=self.name,
            available=bool(path) and self.config.enabled,
            enabled=self.config.enabled,
            verified=self.verified,
        )
        auth = AuthResult()
        if not self.config.enabled:
            status.detail = "disabled in local configuration"
        elif not path:
            status.detail = "program not found"
        else:
            status.version = self.version()
            want_auth = self.config.check_auth if check_auth is None else check_auth
            if want_auth:
                auth = self.auth_status(status.version, fresh=fresh_auth)
        status.auth_status = auth.status
        status.auth_detail = auth.detail
        status.authenticated = {"authenticated": True, "unauthenticated": False}.get(auth.status)
        status.capabilities = self.capabilities(installed=bool(path), version=status.version, auth=auth)
        return status

    # ------------------------------------------------------------------ live events

    def parse_event(self, line: str) -> dict[str, Any] | None:
        """Classify one stdout line: ``{kind: progress|warning|error|completion|usage, message?, usage?}``.

        ``usage`` (when present) is the cumulative provider-reported usage so far, in the lease-renewal
        ``usage.provider_reported`` shape. The adapter instance keeps state for one job; ``usage_callback`` (if
        set) is called whenever the cumulative usage changes. Never raises; ``None`` for blank lines.
        """
        return {"kind": "progress"} if line.strip() else None

    def _set_usage(self, usage: dict[str, Any]) -> dict[str, Any]:
        usage = {k: v for k, v in usage.items() if isinstance(v, int | float) and not isinstance(v, bool)}
        if usage != self.usage:
            self.usage = usage
            if self.usage_callback is not None:
                with contextlib.suppress(Exception):
                    self.usage_callback(dict(usage))
        return dict(self.usage)

    # ------------------------------------------------------------------ commands

    def validate_params(self, template: str, params: dict[str, Any] | None) -> dict[str, Any]:
        if template not in self.templates:
            raise SafetyError(f"command template '{template}' is not supported by provider {self.name}")
        params = params or {}
        if not isinstance(params, dict):
            raise SafetyError("parameters must be an object")
        unknown = set(params) - PARAMETER_KEYS
        if unknown:
            raise SafetyError("unknown parameters are not accepted")
        clean: dict[str, Any] = {}
        for key, value in params.items():
            if value is None:
                continue
            if key not in self.supported_params:
                raise SafetyError(f"parameter '{key}' is not supported by provider {self.name}")
            clean[key] = value
        if "model" in clean:
            clean["model"] = self.check_model(clean["model"])
        if "max_turns" in clean:
            mt = clean["max_turns"]
            if isinstance(mt, bool) or not isinstance(mt, int) or not 1 <= mt <= self.config.max_turns_limit:
                raise SafetyError(f"max_turns must be an integer between 1 and {self.config.max_turns_limit}")
        return clean

    def check_model(self, model: Any, allowed: list[str] | None = None) -> str:
        allowed = self.config.allowed_models if allowed is None else allowed
        if not isinstance(model, str) or not MODEL_RE.match(model):
            raise SafetyError("invalid model name")
        if model not in allowed:
            raise SafetyError("model is not in the locally allowed models for this provider")
        return model

    def build_command(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        spec = self._build(template, self.validate_params(template, params), ctx)
        check_argv_safe(spec.argv)
        return spec

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        raise NotImplementedError

    def require_binary(self) -> str:
        if not self.config.enabled:
            raise SafetyError(f"provider {self.name} is disabled in the local configuration")
        path = self.binary_path()
        if not path:
            raise SafetyError(f"provider {self.name} is not installed on this host")
        return path

    # ------------------------------------------------------------------ results

    def parse_output(self, stdout_tail: list[str]) -> dict[str, Any]:
        """Best-effort structured result: ``{summary?, usage?}``. Never raises."""
        return {}


def parse_stream_json_result(lines: list[str]) -> dict[str, Any]:
    """Parse the final ``{"type": "result", ...}`` event of a stream-json transcript."""
    for line in reversed(lines):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "result":
            continue
        out: dict[str, Any] = {}
        if isinstance(event.get("result"), str):
            out["summary"] = event["result"][:4000]
        reported: dict[str, Any] = {}
        usage = event.get("usage")
        if isinstance(usage, dict):
            for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                if isinstance(usage.get(key), int):
                    reported[key] = usage[key]
        if isinstance(event.get("total_cost_usd"), int | float):
            reported["cost_usd"] = float(event["total_cost_usd"])
        if isinstance(event.get("num_turns"), int):
            reported["num_turns"] = event["num_turns"]
        if reported:
            out["usage"] = {"provider_reported": reported}
        if event.get("is_error") is True:
            out["provider_error"] = True
        return out
    return {}
