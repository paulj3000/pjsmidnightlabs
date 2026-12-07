"""Provider adapters. ``get_provider(name)`` is the only way the engine obtains one; feature modules never do."""

from __future__ import annotations

from ai_engine.providers.anthropic import AnthropicProvider
from ai_engine.providers.azure_openai import AzureOpenAIProvider
from ai_engine.providers.base import Provider, ProviderCredential
from ai_engine.providers.bedrock import BedrockProvider
from ai_engine.providers.gemini import GeminiProvider
from ai_engine.providers.openai import OpenAIProvider
from ai_engine.providers.openai_compatible import OpenAICompatibleProvider
from ai_engine.providers.simulated import SimulatedProvider

_PROVIDERS: dict[str, Provider] = {
    p.name: p
    for p in (
        BedrockProvider(),
        OpenAIProvider(),
        AnthropicProvider(),
        GeminiProvider(),
        AzureOpenAIProvider(),
        OpenAICompatibleProvider(),
        SimulatedProvider(),
    )
}


def get_provider(name: str) -> Provider:
    try:
        return _PROVIDERS[name]
    except KeyError as exc:
        raise ValueError(f"unknown provider {name!r}") from exc


def all_providers() -> dict[str, Provider]:
    return dict(_PROVIDERS)


__all__ = ["Provider", "ProviderCredential", "all_providers", "get_provider"]
