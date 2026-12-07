"""Shared AI Engine (v0.6). Public interface for feature modules: see docs/architecture/ai-engine-contract.md.

Exports are resolved lazily so that importing a submodule (for example a provider adapter) never imports the whole
engine.
"""

from __future__ import annotations

import importlib
from typing import Any

CONTRACT_VERSION = "1"

_EXPORTS = {
    "FeatureSpec": "ai_engine.features",
    "ContextNeed": "ai_engine.features",
    "ContextItem": "ai_engine.features",
    "ContextRequest": "ai_engine.features",
    "PromptTemplate": "ai_engine.features",
    "RunOutcome": "ai_engine.features",
    "SimulationInput": "ai_engine.features",
    "register_feature": "ai_engine.features",
    "get_feature": "ai_engine.features",
    "list_features": "ai_engine.features",
    "enqueue_run": "ai_engine.runs",
    "get_run": "ai_engine.runs",
    "list_runs": "ai_engine.runs",
    "execute_run": "ai_engine.engine",
    "run_feature_sync": "ai_engine.engine",
    "AiEngineError": "ai_engine.errors",
    "get_settings": "ai_engine.settings",
}

__all__ = ["CONTRACT_VERSION", *_EXPORTS]


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(module), name)
