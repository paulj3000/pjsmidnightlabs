"""GitHub Copilot CLI adapter — UNVERIFIED.

The official documentation could not be verified when this adapter was written, so it is disabled unless the
owner sets ``acknowledged_unverified = true`` *and* provides an explicit local ``argv`` template (placeholders
``{prompt_file}``, ``{worktree}``, ``{model}`` only). Permission-bypass options such as ``--allow-all-tools``
are refused even in a local template.
"""

from __future__ import annotations

from typing import Any

from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import CommandContext, ProviderAdapter
from pml_orchestrator.providers.templating import render_argv
from pml_orchestrator.safety import SafetyError


class CopilotAdapter(ProviderAdapter):
    name = "copilot_cli"
    default_binary = None
    supported_params = frozenset({"model"})
    supports_unattended = False
    verified = False

    def binary_path(self) -> str | None:
        return super().binary_path() if self.config.binary else (self.config.argv[0] if self.config.argv else None)

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        if not (self.config.enabled and self.config.acknowledged_unverified and self.config.argv):
            raise SafetyError(
                "copilot_cli is unverified: enable it locally with acknowledged_unverified = true and an argv template"
            )
        argv = render_argv(
            self.config.argv,
            {"prompt_file": ctx.prompt_path, "worktree": ctx.worktree, "model": params.get("model")},
        )
        return CommandSpec(argv=argv, prompt_via=self.config.prompt_via)
