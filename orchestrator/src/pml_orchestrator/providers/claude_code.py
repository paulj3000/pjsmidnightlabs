"""Claude Code adapter: ``claude -p`` (print mode) with stream-json output.

Never adds ``--dangerously-skip-permissions`` or ``--permission-mode bypassPermissions``. The permission mode
``acceptEdits`` is added only when the owner's local configuration explicitly sets it; otherwise the flag is
omitted. ``--allowedTools`` is limited to tools listed in the local configuration.
"""

from __future__ import annotations

from typing import Any

from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import CommandContext, ProviderAdapter, parse_stream_json_result
from pml_orchestrator.safety import TOOL_RE, SafetyError


class ClaudeCodeAdapter(ProviderAdapter):
    name = "claude_code"
    default_binary = "claude"
    supported_params = frozenset({"model", "max_turns", "allowed_tools"})

    def validate_params(self, template: str, params: dict[str, Any] | None) -> dict[str, Any]:
        clean = super().validate_params(template, params)
        tools = clean.get("allowed_tools")
        if tools is not None:
            if not isinstance(tools, list) or len(tools) > 50 or not all(isinstance(t, str) for t in tools):
                raise SafetyError("allowed_tools must be a list of tool names")
            for tool in tools:
                if not TOOL_RE.match(tool):
                    raise SafetyError("invalid tool name in allowed_tools")
                if tool not in self.config.allowed_tools:
                    raise SafetyError("allowed_tools contains a tool that is not allowed in the local configuration")
        return clean

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        argv = [self.require_binary(), "-p", "--output-format", "stream-json", "--verbose"]
        if "max_turns" in params:
            argv += ["--max-turns", str(params["max_turns"])]
        if "model" in params:
            argv += ["--model", params["model"]]
        if params.get("allowed_tools"):
            argv += ["--allowedTools", ",".join(params["allowed_tools"])]
        if self.config.permission_mode == "acceptEdits":
            argv += ["--permission-mode", "acceptEdits"]
        return CommandSpec(argv=argv, prompt_via="stdin")

    def parse_output(self, stdout_tail: list[str]) -> dict[str, Any]:
        return parse_stream_json_result(stdout_tail)
