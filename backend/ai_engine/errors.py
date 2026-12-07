"""Typed AI Engine errors. ``AiEngineError`` is an ``ApiError`` so API routes return it in the standard envelope."""

from __future__ import annotations

from typing import Any

from shared.errors import ApiError


class AiEngineError(ApiError):
    """An AI Engine failure with a stable ``code``. ``retryable`` is advisory for callers (never retried blindly)."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status, code, message, details, headers)
        self.retryable = retryable


def ai_disabled(message: str | None = None) -> AiEngineError:
    return AiEngineError(
        409,
        "ai_disabled",
        message
        or "AI is disabled. An owner must enable AI in AI settings (and the platform must allow AI) before AI runs.",
    )


def feature_unknown(name: str) -> AiEngineError:
    return AiEngineError(404, "ai_feature_unknown", f"Unknown AI feature '{str(name)[:80]}'.")


def input_invalid(details: list[dict[str, Any]]) -> AiEngineError:
    return AiEngineError(422, "ai_input_invalid", "The AI request input failed validation.", details=details[:20])


def no_route(message: str) -> AiEngineError:
    return AiEngineError(409, "ai_no_route", message)


def budget_required(message: str | None = None) -> AiEngineError:
    return AiEngineError(
        409,
        "ai_budget_required",
        message or "Set a daily and a monthly AI budget before using a paid AI provider.",
    )


def budget_exhausted(message: str) -> AiEngineError:
    return AiEngineError(409, "ai_budget_exhausted", message)


def too_expensive(message: str) -> AiEngineError:
    return AiEngineError(409, "ai_request_too_expensive", message)


def price_unknown(message: str) -> AiEngineError:
    return AiEngineError(409, "ai_price_unknown", message)


def concurrency_limit(limit: int) -> AiEngineError:
    return AiEngineError(
        429,
        "ai_concurrency_limit",
        f"This account already has {limit} AI runs queued or running. Wait for one to finish.",
        retryable=True,
        headers={"Retry-After": "30"},
    )


def output_invalid(message: str, details: list[dict[str, Any]] | None = None) -> AiEngineError:
    return AiEngineError(502, "ai_output_invalid", message, details=(details or [])[:20])


def context_unavailable(message: str) -> AiEngineError:
    return AiEngineError(409, "ai_context_unavailable", message)


def credentials_missing(provider: str) -> AiEngineError:
    return AiEngineError(409, "ai_credentials_missing", f"No credentials are configured for provider '{provider}'.")


class ProviderError(AiEngineError):
    """A provider call failed. ``retryable`` marks transient failures (throttling, 5xx) that may be retried with
    backoff; ``billed`` is True when the provider may have charged for the call (usage reported or unknown)."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        kind: str = "error",
        retryable: bool = False,
        http_status: int | None = None,
        billed: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(502, "ai_provider_error", message, retryable=retryable)
        self.provider = provider
        self.kind = kind  # auth | rate_limited | quota | unavailable | invalid_request | not_found | timeout | error
        self.http_status = http_status
        self.billed = billed
        self.retry_after = retry_after
