"""Simulated provider: deterministic, schema-valid outputs with no network. CI/local by default, or when an owner
explicitly selects it. Every result is labelled simulated by the engine (run record, usage record, API response).

The engine passes ``request.simulation = {"output": <dict from the feature's fixture>, "seed": str}``. Failure modes
for tests and demonstrations are set with ``ai_engine.testing.simulate(mode)``.
"""

from __future__ import annotations

import hashlib
import json
import threading
from typing import Any

from ai_engine.errors import ProviderError
from ai_engine.providers.base import Provider, ProviderCredential, response
from ai_engine.types import GenerateRequest, GenerateResponse, Usage

MODEL = "simulated-structured-v1"
MODES = ("normal", "invalid_once", "invalid_always", "provider_error", "rate_limited", "tool_call", "no_usage")
_state = threading.local()
_lock = threading.Lock()
_global: dict[str, Any] = {"mode": "normal", "calls": 0}


def set_mode(mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"unknown simulation mode {mode!r}")
    with _lock:
        _global["mode"] = mode
        _global["calls"] = 0


def calls() -> int:
    return int(_global["calls"])


class SimulatedProvider(Provider):
    name = "simulated"
    verified = True  # it does exactly what it says: synthetic output
    simulated = True
    notes = "Synthetic, deterministic output for local development, tests and demonstrations. Not a real model."

    def generate(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        with _lock:
            _global["calls"] += 1
            call_no = _global["calls"]
            mode = _global["mode"]
        if mode == "provider_error":
            raise ProviderError("Simulated provider failure.", provider=self.name, kind="unavailable", retryable=False)
        if mode == "rate_limited":
            raise ProviderError(
                "Simulated rate limit.", provider=self.name, kind="rate_limited", retryable=True, retry_after=0
            )
        sim = request.simulation or {}
        if request.output_schema is not None:
            output = sim.get("output", {})
            if mode == "invalid_always" or (mode == "invalid_once" and call_no == 1):
                text = json.dumps({"unexpected": True})
            else:
                text = json.dumps(output, sort_keys=True)
        else:
            text = str(sim.get("text") or "Simulated text response.")
        prompt_chars = len(request.system) + sum(len(m.text) for m in request.messages)
        usage = (
            Usage(reported=False)
            if mode == "no_usage"
            else Usage(input_tokens=max(1, prompt_chars // 4), output_tokens=max(1, len(text) // 4))
        )
        digest = hashlib.sha256(f"{sim.get('seed', '')}|{call_no}".encode()).hexdigest()[:16]
        return response(
            self.name,
            text=text,
            usage=usage,
            stop_reason="tool_call" if mode == "tool_call" else "complete",
            model=request.model or MODEL,
            latency_ms=1,
            structured=request.output_schema is not None,
            tool_call=mode == "tool_call",
            raw_id=f"sim_{digest}",
        )

    def health_check(self, credential: ProviderCredential) -> dict[str, Any]:
        return {"ok": True, "detail": "Simulated provider (no network).", "latency_ms": 0}
