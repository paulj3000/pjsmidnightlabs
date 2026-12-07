"""Typed API errors that map to safe HTTP responses."""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers or {}


def bad_request(message: str, code: str = "invalid_request", details=None) -> ApiError:
    return ApiError(400, code, message, details)


def validation_error(details: list[dict[str, Any]]) -> ApiError:
    return ApiError(422, "validation_error", "The request failed validation.", details)


def not_found(message: str = "Resource not found.") -> ApiError:
    return ApiError(404, "not_found", message)


def unauthorized(message: str = "Authentication required.", code: str = "unauthorized") -> ApiError:
    return ApiError(401, code, message)


def forbidden(message: str = "Access denied.", code: str = "forbidden") -> ApiError:
    return ApiError(403, code, message)


def conflict(message: str, code: str = "conflict") -> ApiError:
    return ApiError(409, code, message)


def too_many(message: str, code: str = "rate_limited", retry_after: int = 60) -> ApiError:
    return ApiError(429, code, message, headers={"Retry-After": str(retry_after)})


def unavailable(message: str = "The service is temporarily unavailable. Retry later.") -> ApiError:
    return ApiError(503, "service_unavailable", message, headers={"Retry-After": "5"})
