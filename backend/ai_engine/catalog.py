"""Platform model catalog: providers, models, capabilities, route-class defaults and estimated prices.

Loaded from ``catalog.json`` (platform defaults with source URL and read date for every model and price). Accounts
override or extend it through their routing configuration (``ai_engine.routing``); nothing in engine logic names a
model identifier.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).with_name("catalog.json")
PROVIDERS = ("bedrock", "openai", "anthropic", "gemini", "azure_openai", "openai_compatible", "simulated")
PAID_PROVIDERS = frozenset(PROVIDERS) - {"simulated"}
KEY_PROVIDERS = ("openai", "anthropic", "gemini", "azure_openai", "openai_compatible")  # need a stored credential
ROUTE_CLASSES = ("fast", "balanced", "deep", "structured", "long_context")
CAPABILITY_FLAGS = ("structured_output", "streaming", "tools", "reasoning", "image_input")


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    with CATALOG_PATH.open(encoding="utf-8") as fh:
        data = json.load(fh)
    return data


def version() -> str:
    return str(load().get("version"))


def provider_info(provider: str) -> dict[str, Any]:
    return dict(load()["providers"].get(provider) or {})


def default_model(provider: str, route_class: str) -> str | None:
    return (provider_info(provider).get("defaults") or {}).get(route_class)


def models(provider: str | None = None) -> list[dict[str, Any]]:
    return [dict(m) for m in load()["models"] if provider is None or m["provider"] == provider]


def model(provider: str, model_id: str) -> dict[str, Any] | None:
    for entry in load()["models"]:
        if entry["provider"] == provider and entry["model_id"] == model_id:
            return dict(entry)
    return None


def price(provider: str, model_id: str) -> dict[str, Any] | None:
    for entry in load()["prices"]:
        if entry["provider"] == provider and entry["model_id"] == model_id:
            return dict(entry)
    return None
