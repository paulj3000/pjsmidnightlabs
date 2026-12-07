"""Consistent JSON responses for API Gateway HTTP API (payload format 2.0)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from .errors import ApiError

BASE_HEADERS = {
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}


def _default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def json_response(status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> dict:
    merged = dict(BASE_HEADERS)
    if headers:
        merged.update(headers)
    return {
        "statusCode": status,
        "headers": merged,
        "body": json.dumps(body, default=_default, separators=(",", ":")),
    }


def ok(data: Any, status: int = 200, pagination: dict[str, Any] | None = None) -> dict:
    body: dict[str, Any] = {"success": True, "data": data}
    if pagination is not None:
        body["pagination"] = pagination
    return json_response(status, body)


def error(err: ApiError, request_id: str | None = None) -> dict:
    payload: dict[str, Any] = {"code": err.code, "message": err.message}
    if err.details:
        payload["details"] = err.details
    body: dict[str, Any] = {"success": False, "error": payload}
    if request_id:
        body["request_id"] = request_id
    return json_response(err.status, body, err.headers)
