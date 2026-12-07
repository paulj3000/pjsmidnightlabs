"""Simulated provider for automated tests and local demonstrations (no AI, no credentials, deterministic).

Templates: ``simulated_success`` (optionally writes and commits a file in the worktree when the local
configuration sets ``write_commit = true``), ``simulated_failure`` (exit 1), ``simulated_slow`` (runs for
``slow_seconds``), ``simulated_crash`` (the process kills itself with SIGKILL mid-run).
"""

from __future__ import annotations

import os
import sys
from typing import Any

from pml_orchestrator import __version__
from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers import simulated_agent
from pml_orchestrator.providers.base import CommandContext, ProviderAdapter, parse_stream_json_result


class SimulatedAdapter(ProviderAdapter):
    name = "simulated"
    supported_params = frozenset({"model", "max_turns"})
    # The simulated agent prints stream-json shaped like Claude Code's (cost always 0.0, clearly simulated).
    usage_reporting = "tokens_and_cost"
    cost_enforcement = "provider_reported"

    def __init__(self, config: Any = None) -> None:
        super().__init__(config)
        from pml_orchestrator.providers.claude_code import ClaudeCodeAdapter

        self._parser = ClaudeCodeAdapter()

    def parse_event(self, line: str) -> dict[str, Any] | None:
        event = self._parser.parse_event(line)
        if event and "usage" in event:
            event["usage"] = self._set_usage(event["usage"])
        return event

    def binary_path(self) -> str | None:
        return sys.executable

    def version(self) -> str | None:
        return f"simulated {__version__}"

    def check_model(self, model: Any, allowed: list[str] | None = None) -> str:
        return super().check_model(model, ["simulated"])

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        self.require_binary()
        script = os.path.abspath(simulated_agent.__file__)
        argv = [sys.executable, "-I", script, "--template", template, "--slow-seconds", str(self.config.slow_seconds)]
        if self.config.write_commit:
            argv.append("--write-commit")
        return CommandSpec(argv=argv, prompt_via="stdin")

    def parse_output(self, stdout_tail: list[str]) -> dict[str, Any]:
        return parse_stream_json_result(stdout_tail)
