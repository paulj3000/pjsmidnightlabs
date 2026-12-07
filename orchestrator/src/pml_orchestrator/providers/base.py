"""Provider adapter interface.

An adapter turns a fixed command template plus validated parameters into an argv list. It never accepts a
command string, never adds permission-bypass options, and refuses parameters it does not know.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from pml_orchestrator.config import ProviderConfig
from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.redact import redact_text
from pml_orchestrator.safety import COMMAND_TEMPLATES, MODEL_RE, SafetyError, check_argv_safe

PARAMETER_KEYS = frozenset({"model", "max_turns", "sandbox", "allowed_tools"})
# The server accepts a provider version only as a short token (``[A-Za-z0-9][A-Za-z0-9._:-]{0,127}``).
_VERSION_TOKEN_RE = re.compile(r"\d+(?:\.\d+)+(?:-[0-9A-Za-z.]+)?")


def fact_version(raw: str | None) -> str | None:
    """The version token of a ``--version`` line (``"2.1.0 (Claude Code)"`` → ``"2.1.0"``), else ``None``."""
    if not raw:
        return None
    match = _VERSION_TOKEN_RE.search(raw)
    return match.group(0)[:64] if match else None


@dataclass
class ProviderStatus:
    provider: str
    available: bool
    version: str | None = None
    authenticated: bool | None = None  # None = unknown (no documented non-interactive check)
    enabled: bool = False
    verified: bool = True
    detail: str | None = None

    def to_fact(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "available": self.available,
            "version": fact_version(self.version),
            "authenticated": self.authenticated,
        }


@dataclass
class CommandContext:
    worktree: str
    prompt_path: str


class ProviderAdapter:
    name = "base"
    default_binary: str | None = None
    supported_params: frozenset[str] = frozenset()
    supports_unattended = True
    verified = True

    def __init__(self, config: ProviderConfig | None = None) -> None:
        self.config = config or ProviderConfig(name=self.name)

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

    def version(self) -> str | None:
        path = self.binary_path()
        if not path:
            return None
        try:
            out = subprocess.run(
                [path, "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                shell=False,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/"), "LANG": "C"},
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        line = (out.stdout or out.stderr or "").strip().splitlines()
        return redact_text(line[0])[:100] if line else None

    def auth_status(self) -> bool | None:
        return None

    def detect(self) -> ProviderStatus:
        path = self.binary_path()
        status = ProviderStatus(
            provider=self.name,
            available=bool(path) and self.config.enabled,
            enabled=self.config.enabled,
            verified=self.verified,
        )
        if not self.config.enabled:
            status.detail = "disabled in local configuration"
        elif not path:
            status.detail = "program not found"
        else:
            status.version = self.version()
            status.authenticated = self.auth_status()
        return status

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
