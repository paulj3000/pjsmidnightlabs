"""Provider adapter registry."""

from __future__ import annotations

from pml_orchestrator.config import Config
from pml_orchestrator.providers.base import CommandContext, ProviderAdapter, ProviderStatus
from pml_orchestrator.providers.claude_code import ClaudeCodeAdapter
from pml_orchestrator.providers.codex import CodexAdapter
from pml_orchestrator.providers.copilot import CopilotAdapter
from pml_orchestrator.providers.custom import CustomAdapter
from pml_orchestrator.providers.simulated import SimulatedAdapter
from pml_orchestrator.safety import SafetyError

__all__ = ["CommandContext", "ProviderAdapter", "ProviderStatus", "adapter_for_job", "all_adapters"]

_BUILTIN = {
    "claude_code": ClaudeCodeAdapter,
    "codex": CodexAdapter,
    "copilot_cli": CopilotAdapter,
    "simulated": SimulatedAdapter,
}


def all_adapters(config: Config) -> list[ProviderAdapter]:
    adapters: list[ProviderAdapter] = [cls(config.provider(name)) for name, cls in _BUILTIN.items()]
    for custom in config.custom_adapters.values():
        adapter = CustomAdapter(custom)
        adapters.append(adapter)
    return adapters


def provider_statuses(config: Config) -> list[ProviderStatus]:
    statuses = [cls(config.provider(name)).detect() for name, cls in _BUILTIN.items()]
    if config.custom_adapters:
        found = [CustomAdapter(c).detect() for c in config.custom_adapters.values()]
        statuses.append(
            ProviderStatus(
                provider="custom",
                available=any(s.available for s in found),
                enabled=True,
                detail=f"{len(found)} local adapter(s)",
            )
        )
    return statuses


def adapter_for_job(config: Config, provider: str, agent_profile_id: str | None) -> ProviderAdapter:
    if provider == "custom":
        agent = config.agents.get(agent_profile_id or "")
        name = agent.custom_adapter if agent else None
        if not name or name not in config.custom_adapters:
            raise SafetyError("no local custom adapter is configured for this agent profile")
        return CustomAdapter(config.custom_adapters[name])
    cls = _BUILTIN.get(provider)
    if cls is None:
        raise SafetyError("unknown provider")
    return cls(config.provider(provider))
