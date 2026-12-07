"""Validation for the simple reporting protocol.

A report contains ``agent``, ``message``, an optional top-level ``status``
string and an optional ``data`` object of arbitrary key/value JSON.
Everything else is managed by the server.
"""

from __future__ import annotations

import json
import math
import unicodedata
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .errors import ApiError, bad_request, validation_error

ALLOWED_FIELDS = {"agent", "message", "status", "data"}
MAX_STATUS_LENGTH = 64


@dataclass(frozen=True)
class ReportInput:
    agent: str
    message: str
    data: dict[str, Any] | None
    status: str | None = None


def _reject_constant(value: str) -> Any:
    raise ValueError(f"Unsupported JSON constant: {value}")


def parse_json_body(body: str) -> Any:
    try:
        return json.loads(body, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise bad_request("Request body must be valid JSON.", "invalid_json") from exc


def json_depth(value: Any, limit: int) -> int:
    """Return the nesting depth of ``value`` (scalars are 0, ``{}`` is 1).

    Stops descending once ``limit`` is exceeded to bound work on hostile input.
    """
    stack: list[tuple[Any, int]] = [(value, 0)]
    deepest = 0
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict | list):
            depth += 1
            deepest = max(deepest, depth)
            if depth > limit:
                return depth
            children = node.values() if isinstance(node, dict) else node
            stack.extend((child, depth) for child in children)
        elif isinstance(node, float) and not math.isfinite(node):
            raise ValueError("non-finite number")
    return deepest


def _has_disallowed_control(text: str, allow_newlines: bool) -> bool:
    for ch in text:
        if unicodedata.category(ch) == "Cc":
            if allow_newlines and ch in "\n\r\t":
                continue
            return True
    return False


def validate_report(payload: Any, settings: Settings) -> ReportInput:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])

    issues: list[dict[str, str]] = []
    unknown = sorted(set(payload) - ALLOWED_FIELDS)
    if unknown:
        issues.append(
            {
                "field": ",".join(unknown)[:200],
                "issue": "unknown field; place custom values inside 'data'",
            }
        )

    agent = payload.get("agent")
    if not isinstance(agent, str) or not agent.strip():
        issues.append({"field": "agent", "issue": "required non-empty string"})
    else:
        agent = unicodedata.normalize("NFC", agent.strip())
        if len(agent) > settings.max_agent_name_length:
            issues.append({"field": "agent", "issue": f"must be at most {settings.max_agent_name_length} characters"})
        elif _has_disallowed_control(agent, allow_newlines=False):
            issues.append({"field": "agent", "issue": "must not contain control characters"})

    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        issues.append({"field": "message", "issue": "required non-empty string"})
    else:
        if len(message) > settings.max_message_length:
            issues.append({"field": "message", "issue": f"must be at most {settings.max_message_length} characters"})
        elif _has_disallowed_control(message, allow_newlines=True):
            issues.append({"field": "message", "issue": "must not contain control characters"})

    status = payload.get("status")
    if status is not None:
        if not isinstance(status, str) or not status.strip():
            issues.append({"field": "status", "issue": "must be a non-empty string when provided"})
        else:
            status = status.strip()
            if len(status) > MAX_STATUS_LENGTH:
                issues.append({"field": "status", "issue": f"must be at most {MAX_STATUS_LENGTH} characters"})
            elif _has_disallowed_control(status, allow_newlines=False):
                issues.append({"field": "status", "issue": "must not contain control characters"})

    data = payload.get("data")
    if data is not None:
        if not isinstance(data, dict):
            issues.append({"field": "data", "issue": "must be a JSON object of key/value pairs"})
        else:
            try:
                depth = json_depth(data, settings.max_data_depth)
            except ValueError:
                issues.append({"field": "data", "issue": "numbers must be finite"})
            else:
                if depth > settings.max_data_depth:
                    issues.append(
                        {"field": "data", "issue": f"nesting depth must be at most {settings.max_data_depth}"}
                    )

    if issues:
        raise validation_error(issues)
    return ReportInput(agent=agent, message=message, data=data or None, status=status)


def extract_scalar(data: dict[str, Any] | None, key: str, max_length: int = 256) -> str | None:
    """Pull a well-known optional field (e.g. ``project``/``status``) for indexing and display."""
    if not data:
        return None
    value = data.get(key)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | int | float):
        text = str(value).strip()
        return text[:max_length] if text else None
    return None


def ensure_size(body: bytes, settings: Settings) -> None:
    if len(body) > settings.max_request_bytes:
        raise ApiError(
            413,
            "payload_too_large",
            f"Request body must be at most {settings.max_request_bytes} bytes.",
        )
