"""Anthropic adapter: Messages API (``POST https://api.anthropic.com/v1/messages``) with ``output_config.format``
JSON-schema output. The ``anthropic-version`` header is owner-configurable (default ``2026-10-21``, which rejects
``temperature``/``top_p``/``top_k`` — the adapter never sends sampling parameters).

NOT VERIFIED against the real service: mapping follows the official API reference and SDK types; unit-tested with
recorded responses only."""

from __future__ import annotations

import re
from typing import Any

from ai_engine.errors import ProviderError
from ai_engine.providers.base import Provider, ProviderCredential, as_int, get_json, post_json, response
from ai_engine.types import GenerateRequest, GenerateResponse, Usage

BASE = "https://api.anthropic.com/v1"
DEFAULT_VERSION = "2026-10-21"
VERSION_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STOP = {
    "end_turn": "complete",
    "stop_sequence": "complete",
    "max_tokens": "length",
    "tool_use": "tool_call",
    "refusal": "refusal",
    "model_context_window_exceeded": "context_overflow",
    "pause_turn": "error",
}


class AnthropicProvider(Provider):
    name = "anthropic"
    verified = False
    notes = "Implemented from the official Messages API documentation; not verified against the real service."

    def _headers(self, credential: ProviderCredential) -> dict[str, str]:
        if not credential.api_key:
            raise ProviderError("No API key is configured.", provider=self.name, kind="auth")
        version = str(credential.options.get("api_version") or DEFAULT_VERSION)
        if not VERSION_RE.match(version):
            version = DEFAULT_VERSION
        return {"x-api-key": credential.api_key, "anthropic-version": version}

    def payload(self, request: GenerateRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": request.model,
            "max_tokens": int(request.max_output_tokens),
            "system": request.system,
            "messages": [{"role": m.role, "content": [{"type": "text", "text": m.text}]} for m in request.messages],
        }
        if request.output_schema is not None:
            body["output_config"] = {"format": {"type": "json_schema", "schema": request.output_schema}}
        return body

    def generate(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        data, latency = post_json(
            self.name,
            f"{BASE}/messages",
            self._headers(credential),
            self.payload(request),
            timeout=request.timeout_seconds,
        )
        texts, tool_call = [], False
        for block in data.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                texts.append(str(block.get("text") or ""))
            elif isinstance(block, dict) and block.get("type") in ("tool_use", "server_tool_use"):
                tool_call = True
        raw = data.get("usage")
        usage = (
            Usage(
                input_tokens=as_int(raw.get("input_tokens")),
                output_tokens=as_int(raw.get("output_tokens")),
                cache_read_tokens=as_int(raw.get("cache_read_input_tokens")),
                cache_write_tokens=as_int(raw.get("cache_creation_input_tokens")),
            )
            if isinstance(raw, dict)
            else Usage(reported=False)
        )
        return response(
            self.name,
            text="".join(texts),
            usage=usage,
            stop_reason="tool_call" if tool_call else STOP.get(str(data.get("stop_reason")), "error"),
            model=str(data.get("model") or request.model),
            latency_ms=latency,
            structured=request.output_schema is not None,
            tool_call=tool_call,
            raw_id=data.get("id"),
        )

    def health_check(self, credential: ProviderCredential) -> dict[str, Any]:
        data, latency = get_json(self.name, f"{BASE}/models?limit=20", self._headers(credential))
        count = len(data.get("data") or []) if isinstance(data.get("data"), list) else 0
        return {"ok": True, "detail": f"Listed {count} models.", "latency_ms": latency}
