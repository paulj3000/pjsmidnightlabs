"""Custom local adapters: fixed argv templates defined ONLY in the host's local configuration.

The website can select the ``custom_local`` template for an agent profile; which program runs is decided by
``[agents.<agent_profile_id>].custom_adapter`` locally. Placeholders are limited to ``{prompt_file}``,
``{worktree}`` and ``{model}``. A job can never supply a command, an argv, or an adapter definition.
"""

from __future__ import annotations

import os
from typing import Any

from pml_orchestrator.config import CustomAdapterConfig, ProviderConfig
from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import CommandContext, ProviderAdapter
from pml_orchestrator.providers.templating import render_argv
from pml_orchestrator.safety import SafetyError


class CustomAdapter(ProviderAdapter):
    name = "custom"
    supported_params = frozenset({"model"})
    usage_reporting = "none"

    def __init__(self, adapter: CustomAdapterConfig | None, config: ProviderConfig | None = None) -> None:
        super().__init__(config or ProviderConfig(name="custom", enabled=adapter is not None))
        self.adapter = adapter

    def binary_path(self) -> str | None:
        if not self.adapter or not self.adapter.argv:
            return None
        program = self.adapter.argv[0]
        return program if os.path.isfile(program) and os.access(program, os.X_OK) else None

    def check_model(self, model: Any, allowed: list[str] | None = None) -> str:
        return super().check_model(model, self.adapter.allowed_models if self.adapter else [])

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        if self.adapter is None:
            raise SafetyError("no local custom adapter is configured for this agent profile")
        if not self.binary_path():
            raise SafetyError(f"custom adapter '{self.adapter.name}' program is not installed")
        argv = render_argv(
            self.adapter.argv,
            {"prompt_file": ctx.prompt_path, "worktree": ctx.worktree, "model": params.get("model")},
        )
        return CommandSpec(argv=argv, prompt_via=self.adapter.prompt_via)
