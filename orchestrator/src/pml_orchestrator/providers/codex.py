"""OpenAI Codex CLI adapter: ``codex exec - --json --sandbox workspace-write -C <worktree>``.

The prompt is read from stdin (``-``). ``danger-full-access`` and the approvals/sandbox bypass flag are never
used; only the sandboxes listed in the local configuration (``workspace-write`` by default) are accepted.
"""

from __future__ import annotations

import json
from typing import Any

from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import CommandContext, ProviderAdapter
from pml_orchestrator.safety import SafetyError


class CodexAdapter(ProviderAdapter):
    name = "codex"
    default_binary = "codex"
    supported_params = frozenset({"model", "sandbox"})

    def validate_params(self, template: str, params: dict[str, Any] | None) -> dict[str, Any]:
        clean = super().validate_params(template, params)
        sandbox = clean.get("sandbox", "workspace-write")
        if sandbox not in ("read-only", "workspace-write") or sandbox not in self.config.allowed_sandboxes:
            raise SafetyError("sandbox mode is not allowed by the local configuration")
        clean["sandbox"] = sandbox
        return clean

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        argv = [self.require_binary(), "exec", "-", "--json", "--sandbox", params["sandbox"], "-C", ctx.worktree]
        if "model" in params:
            argv += ["--model", params["model"]]
        return CommandSpec(argv=argv, prompt_via="stdin")

    def parse_output(self, stdout_tail: list[str]) -> dict[str, Any]:
        summary: str | None = None
        reported: dict[str, Any] = {}
        for line in stdout_tail:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            item = event.get("item")
            if (
                event.get("type") == "item.completed"
                and isinstance(item, dict)
                and item.get("type") == "agent_message"
                and isinstance(item.get("text"), str)
            ):
                summary = item["text"][:4000]
            usage = event.get("usage")
            if event.get("type") == "turn.completed" and isinstance(usage, dict):
                for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
                    if isinstance(usage.get(key), int):
                        reported[key] = reported.get(key, 0) + usage[key]
        out: dict[str, Any] = {}
        if summary:
            out["summary"] = summary
        if reported:
            out["usage"] = {"provider_reported": reported}
        return out
