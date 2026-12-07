"""OpenAI adapter: Responses API (``POST /v1/responses``) over HTTPS with ``store: false`` and strict JSON-schema
structured output. Fully supported provider (request/response contract per the official API reference and SDK;
exercised here with recorded responses only — see docs/ai/providers.md for what was verified)."""

from __future__ import annotations

from typing import Any

from ai_engine.errors import ProviderError
from ai_engine.providers.base import Provider, ProviderCredential, as_int, get_json, post_json, response
from ai_engine.types import GenerateRequest, GenerateResponse, Usage

OPENAI_BASE = "https://api.openai.com/v1"
INCOMPLETE = {"max_output_tokens": "length", "content_filter": "content_filter"}


def responses_payload(request: GenerateRequest) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": request.model,
        "instructions": request.system,
        "input": [
            {"role": m.role, "content": [{"type": "input_text" if m.role == "user" else "output_text", "text": m.text}]}
            for m in request.messages
        ],
        "max_output_tokens": int(request.max_output_tokens),
        "store": False,  # never keep prompts/responses at the provider beyond abuse monitoring
    }
    if request.output_schema is not None:
        payload["text"] = {
            "format": {
                "type": "json_schema",
                "name": request.schema_name,
                "schema": request.output_schema,
                "strict": True,
            }
        }
    return payload


def parse_responses(provider: str, data: dict[str, Any], latency: int, request: GenerateRequest) -> GenerateResponse:
    texts: list[str] = []
    tool_call = False
    refusal = False
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind in ("function_call", "custom_tool_call", "web_search_call", "file_search_call"):
            tool_call = True
        if kind == "message":
            for part in item.get("content") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "output_text":
                    texts.append(str(part.get("text") or ""))
                elif part.get("type") == "refusal":
                    refusal = True
    status = data.get("status")
    if status == "failed":
        raise ProviderError("The provider reported the response as failed.", provider=provider, billed=True)
    stop = "complete"
    if status == "incomplete":
        stop = INCOMPLETE.get(str((data.get("incomplete_details") or {}).get("reason")), "error")
    if refusal:
        stop = "refusal"
    if tool_call:
        stop = "tool_call"
    raw_usage = data.get("usage")
    if isinstance(raw_usage, dict):
        cached = as_int((raw_usage.get("input_tokens_details") or {}).get("cached_tokens"))
        usage = Usage(
            input_tokens=max(0, as_int(raw_usage.get("input_tokens")) - cached),  # OpenAI counts cached inside input
            output_tokens=as_int(raw_usage.get("output_tokens")),
            cache_read_tokens=cached,
            reasoning_tokens=as_int((raw_usage.get("output_tokens_details") or {}).get("reasoning_tokens")),
        )
    else:
        usage = Usage(reported=False)
    return response(
        provider,
        text="".join(texts),
        usage=usage,
        stop_reason=stop,
        model=str(data.get("model") or request.model),
        latency_ms=latency,
        structured=request.output_schema is not None,
        tool_call=tool_call,
        raw_id=data.get("id"),
    )


class OpenAIProvider(Provider):
    name = "openai"
    verified = True
    notes = "Responses API with store=false and strict json_schema output."

    def _headers(self, credential: ProviderCredential) -> dict[str, str]:
        if not credential.api_key:
            raise ProviderError("No API key is configured.", provider=self.name, kind="auth")
        headers = {"Authorization": f"Bearer {credential.api_key}"}
        org = credential.options.get("organization")
        project = credential.options.get("project")
        if org:
            headers["OpenAI-Organization"] = str(org)
        if project:
            headers["OpenAI-Project"] = str(project)
        return headers

    def base_url(self, credential: ProviderCredential) -> str:
        return OPENAI_BASE

    def generate(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        data, latency = post_json(
            self.name,
            f"{self.base_url(credential)}/responses",
            self._headers(credential),
            responses_payload(request),
            timeout=request.timeout_seconds,
        )
        return parse_responses(self.name, data, latency, request)

    def health_check(self, credential: ProviderCredential) -> dict[str, Any]:
        data, latency = get_json(self.name, f"{self.base_url(credential)}/models", self._headers(credential))
        count = len(data.get("data") or []) if isinstance(data.get("data"), list) else 0
        return {"ok": True, "detail": f"Listed {count} models.", "latency_ms": latency}
