"""GitHub Copilot CLI adapter — UNVERIFIED, disabled by default.

The official documentation (docs.github.com) could not be read from the verification environment, so the
adapter stays unverified: it runs only when the owner sets ``enabled = true``, ``acknowledged_unverified = true``
*and* provides an explicit local ``argv`` template (placeholders ``{prompt_file}``, ``{worktree}``, ``{model}``
only). Options that approve tools, paths or URLs wholesale (``--allow-all``, ``--allow-all-tools``,
``--allow-all-paths``, ``--allow-all-urls``, ``--yolo``) are refused, in the local configuration and again when
the command is built. Authentication status is always reported as unknown (no non-interactive status command
could be verified). Usage and cost are not parsed.
"""

from __future__ import annotations

from typing import Any

from pml_orchestrator.config import COPILOT_FORBIDDEN_ARGS
from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import CommandContext, ProviderAdapter, _short, json_event
from pml_orchestrator.providers.templating import render_argv
from pml_orchestrator.safety import SafetyError


class CopilotAdapter(ProviderAdapter):
    name = "copilot_cli"
    default_binary = None
    supported_params = frozenset({"model"})
    supports_unattended = False
    verified = False
    usage_reporting = "none"
    cost_enforcement = "unknown"

    def binary_path(self) -> str | None:
        return super().binary_path() if self.config.binary else (self.config.argv[0] if self.config.argv else None)

    def execution_available(self, installed: bool) -> bool:
        return bool(installed and self.config.enabled and self.config.acknowledged_unverified and self.config.argv)

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        if not (self.config.enabled and self.config.acknowledged_unverified and self.config.argv):
            raise SafetyError(
                "copilot_cli is unverified: enable it locally with acknowledged_unverified = true and an argv template"
            )
        argv = render_argv(
            self.config.argv,
            {"prompt_file": ctx.prompt_path, "worktree": ctx.worktree, "model": params.get("model")},
        )
        for arg in argv:
            if any(arg.lower().startswith(f) for f in COPILOT_FORBIDDEN_ARGS):
                raise SafetyError("command contains a permission-bypass option, which is never allowed")
        return CommandSpec(argv=argv, prompt_via=self.config.prompt_via)

    def parse_event(self, line: str) -> dict[str, Any] | None:
        # The JSONL schema is not verified: only an explicit "warning"/"error" in the event type is classified.
        if not line.strip():
            return None
        event = json_event(line)
        etype = str(event.get("type", "")).lower() if event else ""
        if "error" in etype:
            return {"kind": "error", "message": _short(etype, 80)}
        if "warning" in etype:
            return {"kind": "warning", "message": _short(etype, 80)}
        return {"kind": "progress"}
