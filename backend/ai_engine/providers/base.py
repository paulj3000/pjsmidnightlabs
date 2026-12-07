"""Provider adapter interface and shared HTTP helpers.

Every adapter implements:

* ``generate(request, credential) -> GenerateResponse`` — structured output when ``request.output_schema`` is set
  (provider-native JSON schema mode where supported), plain text otherwise. Tools are never sent.
* ``capabilities(model_entry) -> Capabilities`` — honest flags; ``verified`` is True only for adapters exercised
  against the real service contract (Bedrock, OpenAI) and False for adapters built from documentation only.
* ``estimate_tokens(text) -> int`` — conservative local estimate used for budget reservations (never billing).
* ``health_check(credential) -> dict`` — a free, read-only call (model listing) that proves the credential and
  endpoint work; it never generates tokens.

Adapters never log request or response bodies, API keys or endpoints with credentials.
"""

from __future__ import annotations

import json
import math
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ai_engine import http
from ai_engine.errors import ProviderError
from ai_engine.types import Capabilities, GenerateRequest, GenerateResponse, Usage

CHARS_PER_TOKEN_ESTIMATE = 3  # deliberately conservative (real tokenizers average ~4 characters per token)
RETRYABLE_STATUS = frozenset({408, 409, 425, 500, 502, 503, 504, 529})
DEFAULT_TIMEOUT = 120.0


@dataclass
class ProviderCredential:
    """Credential + non-secret connection options. ``repr`` never shows the key."""

    api_key: str | None = None
    options: dict[str, Any] = field(default_factory=dict)

    def __repr__(self) -> str:
        return f"ProviderCredential(api_key={'***' if self.api_key else None}, options={sorted(self.options)})"


class Provider(ABC):
    name: str = ""
    verified: bool = False
    simulated: bool = False
    notes: str = ""

    @abstractmethod
    def generate(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse: ...

    def generate_structured(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        if request.output_schema is None:
            raise ValueError("generate_structured needs an output schema")
        return self.generate(request, credential)

    def generate_text(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        request.output_schema = None
        return self.generate(request, credential)

    def estimate_tokens(self, text: str) -> int:
        return max(1, math.ceil(len(text or "") / CHARS_PER_TOKEN_ESTIMATE))

    def capabilities(self, model_entry: dict[str, Any] | None = None) -> Capabilities:
        caps = (model_entry or {}).get("capabilities") or {}
        return Capabilities(
            provider=self.name,
            structured_output=bool(caps.get("structured_output", True)),
            tools=bool(caps.get("tools", False)),
            streaming=bool(caps.get("streaming", False)),
            reasoning=bool(caps.get("reasoning", False)),
            image_input=bool(caps.get("image_input", False)),
            context_window=(model_entry or {}).get("context_window"),
            max_output_tokens=(model_entry or {}).get("max_output_tokens"),
            verified=self.verified,
            simulated=self.simulated,
            notes=self.notes,
        )

    def health_check(self, credential: ProviderCredential) -> dict[str, Any]:
        return {"ok": False, "detail": "No health check is implemented for this provider."}


# ---------------------------------------------------------------- HTTP helpers for the HTTP-based adapters


def post_json(
    provider: str,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    timeout: float,
    allow_local: bool = False,
) -> tuple[dict[str, Any], int]:
    """POST JSON and return ``(decoded body, latency_ms)``. Maps HTTP failures to ``ProviderError``."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = http.HttpRequest(
        "POST", url, {**headers, "Content-Type": "application/json"}, body, timeout=timeout, allow_local=allow_local
    )
    return _exchange(provider, req)


def get_json(
    provider: str, url: str, headers: dict[str, str], *, timeout: float = 15.0, allow_local: bool = False
) -> tuple[dict[str, Any], int]:
    return _exchange(provider, http.HttpRequest("GET", url, headers, None, timeout=timeout, allow_local=allow_local))


def _exchange(provider: str, req: http.HttpRequest) -> tuple[dict[str, Any], int]:
    started = time.monotonic()
    try:
        resp = http.send(req)
    except http.UnsafeEndpoint as exc:
        raise ProviderError(str(exc), provider=provider, kind="invalid_request") from exc
    except TimeoutError as exc:
        raise ProviderError(
            "The provider did not answer in time.", provider=provider, kind="timeout", retryable=True
        ) from exc
    except OSError as exc:  # includes urllib.error.URLError
        raise ProviderError(
            "The provider could not be reached.", provider=provider, kind="unavailable", retryable=True
        ) from exc
    latency = int((time.monotonic() - started) * 1000)
    try:
        data = json.loads(resp.body.decode("utf-8")) if resp.body else {}
    except (UnicodeDecodeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {"_": data}
    if resp.status >= 400:
        raise http_error(provider, resp.status, data, resp.headers)
    return data, latency


def _retry_after(headers: dict[str, str]) -> float | None:
    raw = (headers or {}).get("retry-after")
    try:
        return max(0.0, float(raw)) if raw is not None else None
    except ValueError:
        return None


QUOTA_CODES = frozenset(
    {
        "insufficient_quota",
        "credit_balance_exhausted",
        "organization_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "api_key_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
        "billing_error",
    }
)


def http_error(provider: str, status: int, data: dict[str, Any], headers: dict[str, str]) -> ProviderError:
    """Classify an HTTP error without echoing provider text that could contain request content."""
    err = data.get("error") if isinstance(data.get("error"), dict) else {}
    code = str(err.get("code") or err.get("type") or err.get("status") or "")[:64]
    retry_after = _retry_after(headers)
    if status in (401, 403):
        return ProviderError(
            f"The provider rejected the credentials ({status}).", provider=provider, kind="auth", http_status=status
        )
    if status == 402 or code in QUOTA_CODES:
        return ProviderError(
            "The provider account has no remaining quota or hit a spend limit.",
            provider=provider,
            kind="quota",
            http_status=status,
        )
    if status == 429:
        # Anthropic's spend-cap 429 has no retry-after; quota-like 429s are never retried.
        retryable = retry_after is not None or provider not in ("anthropic",)
        return ProviderError(
            "The provider rate-limited the request.",
            provider=provider,
            kind="rate_limited",
            retryable=retryable,
            http_status=status,
            retry_after=retry_after,
        )
    if status == 404:
        return ProviderError(
            "The model or endpoint was not found.", provider=provider, kind="not_found", http_status=status
        )
    if status in (400, 413, 422):
        return ProviderError(
            f"The provider refused the request as invalid ({code or status}).",
            provider=provider,
            kind="invalid_request",
            http_status=status,
        )
    should_retry = (headers or {}).get("x-should-retry")
    retryable = status in RETRYABLE_STATUS and should_retry != "false"
    return ProviderError(
        f"The provider failed ({status}).",
        provider=provider,
        kind="unavailable" if retryable else "error",
        retryable=retryable,
        http_status=status,
        retry_after=retry_after,
    )


def as_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def response(
    provider: str,
    *,
    text: str,
    usage: Usage,
    stop_reason: str,
    model: str,
    latency_ms: int,
    structured: bool,
    tool_call: bool = False,
    raw_id: str | None = None,
) -> GenerateResponse:
    return GenerateResponse(
        text=text,
        usage=usage,
        stop_reason=stop_reason,
        model=model,
        provider=provider,
        latency_ms=latency_ms,
        simulated=provider == "simulated",  # the label cannot be lost between provider and run record
        structured=structured,
        tool_call_attempted=tool_call,
        raw_id=(str(raw_id)[:128] if raw_id else None),
    )
