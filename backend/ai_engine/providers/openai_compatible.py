"""OpenAI-compatible adapter (OpenRouter, Ollama's ``/v1``, other gateways): Chat Completions at
``<base_url>/chat/completions`` with ``response_format: json_schema``.

Options (non-secret, stored in AI settings): ``base_url`` (https; SSRF-checked), ``auth_style``
(``bearer`` | ``api-key`` | ``none``), ``json_schema`` (bool, default true; false uses ``json_object`` and relies on
server-side validation), ``local`` (bool; only honoured in local development, e.g. ``http://localhost:11434/v1``).

NOT VERIFIED against any real service: mapping follows the Ollama OpenAI-compatibility documentation and the OpenAI
Chat Completions contract; unit-tested with recorded responses only."""

from __future__ import annotations

from typing import Any

from ai_engine import http
from ai_engine.errors import ProviderError
from ai_engine.providers.base import Provider, ProviderCredential, as_int, get_json, post_json, response
from ai_engine.types import GenerateRequest, GenerateResponse, Usage

FINISH = {"stop": "complete", "length": "length", "content_filter": "content_filter", "tool_calls": "tool_call"}
AUTH_STYLES = ("bearer", "api-key", "none")


class OpenAICompatibleProvider(Provider):
    name = "openai_compatible"
    verified = False
    notes = "Generic Chat Completions adapter; not verified against a real endpoint. Behaviour depends on the gateway."

    def _base(self, credential: ProviderCredential) -> tuple[str, bool]:
        local = bool(credential.options.get("local"))
        try:
            base = http.check_url(str(credential.options.get("base_url") or ""), allow_local=local)
        except http.UnsafeEndpoint as exc:
            raise ProviderError(str(exc), provider=self.name, kind="invalid_request") from exc
        return base.rstrip("/"), local

    def _headers(self, credential: ProviderCredential) -> dict[str, str]:
        style = credential.options.get("auth_style") or "bearer"
        if style == "none":
            return {}
        if not credential.api_key:
            raise ProviderError("No API key is configured.", provider=self.name, kind="auth")
        if style == "api-key":
            return {"api-key": credential.api_key}
        return {"Authorization": f"Bearer {credential.api_key}"}

    def payload(self, request: GenerateRequest, credential: ProviderCredential) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": "system", "content": request.system}]
            + [{"role": m.role, "content": m.text} for m in request.messages],
            "max_tokens": int(request.max_output_tokens),
            "stream": False,
        }
        if request.output_schema is not None:
            if credential.options.get("json_schema", True):
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": request.schema_name, "schema": request.output_schema, "strict": True},
                }
            else:
                body["response_format"] = {"type": "json_object"}
        return body

    def generate(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        base, local = self._base(credential)
        data, latency = post_json(
            self.name,
            f"{base}/chat/completions",
            self._headers(credential),
            self.payload(request, credential),
            timeout=request.timeout_seconds,
            allow_local=local,
        )
        choices = data.get("choices") or []
        first = choices[0] if choices and isinstance(choices[0], dict) else {}
        message = first.get("message") or {}
        tool_call = bool(message.get("tool_calls") or message.get("function_call"))
        raw = data.get("usage")
        if isinstance(raw, dict):
            cached = as_int((raw.get("prompt_tokens_details") or {}).get("cached_tokens"))
            usage = Usage(
                input_tokens=max(0, as_int(raw.get("prompt_tokens")) - cached),
                output_tokens=as_int(raw.get("completion_tokens")),
                cache_read_tokens=cached,
            )
        else:
            usage = Usage(reported=False)
        content = message.get("content")
        return response(
            self.name,
            text=content if isinstance(content, str) else "",
            usage=usage,
            stop_reason="tool_call" if tool_call else FINISH.get(str(first.get("finish_reason")), "error"),
            model=str(data.get("model") or request.model),
            latency_ms=latency,
            structured=request.output_schema is not None and bool(credential.options.get("json_schema", True)),
            tool_call=tool_call,
            raw_id=data.get("id"),
        )

    def health_check(self, credential: ProviderCredential) -> dict[str, Any]:
        base, local = self._base(credential)
        data, latency = get_json(self.name, f"{base}/models", self._headers(credential), allow_local=local)
        count = len(data.get("data") or []) if isinstance(data.get("data"), list) else 0
        return {"ok": True, "detail": f"Listed {count} models.", "latency_ms": latency}
