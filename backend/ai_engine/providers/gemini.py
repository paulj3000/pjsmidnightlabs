"""Google Gemini adapter: ``generateContent`` (v1beta) with ``responseMimeType: application/json`` and
``responseJsonSchema``; auth header ``x-goog-api-key``. Grounding/search tools are never enabled. Thinking tokens are
billed as output (``candidatesTokenCount + thoughtsTokenCount``).

NOT VERIFIED against the real service: mapping follows the official API reference; unit-tested with recorded
responses only. Use a paid-tier key (free-tier prompts may be used by Google; see docs/ai/providers.md)."""

from __future__ import annotations

import re
from typing import Any

from ai_engine.errors import ProviderError
from ai_engine.providers.base import Provider, ProviderCredential, as_int, get_json, post_json, response
from ai_engine.types import GenerateRequest, GenerateResponse, Usage

BASE = "https://generativelanguage.googleapis.com/v1beta"
MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{0,80}$")
FILTERED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}


class GeminiProvider(Provider):
    name = "gemini"
    verified = False
    notes = "Implemented from the official generateContent reference; not verified against the real service."

    def _headers(self, credential: ProviderCredential) -> dict[str, str]:
        if not credential.api_key:
            raise ProviderError("No API key is configured.", provider=self.name, kind="auth")
        return {"x-goog-api-key": credential.api_key}

    def payload(self, request: GenerateRequest) -> dict[str, Any]:
        config: dict[str, Any] = {"maxOutputTokens": int(request.max_output_tokens)}
        if request.output_schema is not None:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = request.output_schema
        return {
            "systemInstruction": {"parts": [{"text": request.system}]},
            "contents": [
                {"role": "user" if m.role == "user" else "model", "parts": [{"text": m.text}]} for m in request.messages
            ],
            "generationConfig": config,
        }

    def generate(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        if not MODEL_RE.match(request.model or ""):
            raise ProviderError("Invalid Gemini model name.", provider=self.name, kind="invalid_request")
        data, latency = post_json(
            self.name,
            f"{BASE}/models/{request.model}:generateContent",
            self._headers(credential),
            self.payload(request),
            timeout=request.timeout_seconds,
        )
        texts, tool_call, stop = [], False, "error"
        candidates = data.get("candidates") or []
        if candidates and isinstance(candidates[0], dict):
            first = candidates[0]
            for part in (first.get("content") or {}).get("parts") or []:
                if not isinstance(part, dict):
                    continue
                if "functionCall" in part:
                    tool_call = True
                elif isinstance(part.get("text"), str) and not part.get("thought"):
                    texts.append(part["text"])
            reason = str(first.get("finishReason") or "")
            stop = {"STOP": "complete", "MAX_TOKENS": "length"}.get(
                reason, "content_filter" if reason in FILTERED else "error"
            )
        elif (data.get("promptFeedback") or {}).get("blockReason"):
            stop = "content_filter"
        meta = data.get("usageMetadata")
        if isinstance(meta, dict):
            cached = as_int(meta.get("cachedContentTokenCount"))
            thoughts = as_int(meta.get("thoughtsTokenCount"))
            usage = Usage(
                input_tokens=max(0, as_int(meta.get("promptTokenCount")) - cached),
                output_tokens=as_int(meta.get("candidatesTokenCount")) + thoughts,
                cache_read_tokens=cached,
                reasoning_tokens=thoughts,
            )
        else:
            usage = Usage(reported=False)
        return response(
            self.name,
            text="".join(texts),
            usage=usage,
            stop_reason="tool_call" if tool_call else stop,
            model=str(data.get("modelVersion") or request.model),
            latency_ms=latency,
            structured=request.output_schema is not None,
            tool_call=tool_call,
            raw_id=data.get("responseId"),
        )

    def health_check(self, credential: ProviderCredential) -> dict[str, Any]:
        data, latency = get_json(self.name, f"{BASE}/models?pageSize=20", self._headers(credential))
        count = len(data.get("models") or []) if isinstance(data.get("models"), list) else 0
        return {"ok": True, "detail": f"Listed {count} models.", "latency_ms": latency}
