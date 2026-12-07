"""Structured JSON logging with credential redaction.

Never log raw API keys, JWTs, or complete request headers. ``redact`` scrubs
known-sensitive keys and any substring that looks like a PML API key or JWT.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from typing import Any

SENSITIVE_KEYS = {
    "authorization",
    "x-api-key",
    "api_key",
    "apikey",
    "key_hash",
    "secret",
    "password",
    "token",
    "access_token",
    "id_token",
    "refresh_token",
    "cookie",
    "headers",
    "multivalueheaders",
}
API_KEY_PATTERN = re.compile(r"pml_(?:live|test)_[0-9a-z]+_[0-9A-Za-z]+")
# v0.5 host credentials (pmlh_…) and enrollment tokens (pmle_…).
HOST_CREDENTIAL_PATTERN = re.compile(r"pml[he]_[0-9a-z_]+_[0-9A-Za-z]+")
JWT_PATTERN = re.compile(r"eyJ[0-9A-Za-z_-]{5,}\.[0-9A-Za-z_-]{5,}\.[0-9A-Za-z_-]*")
REDACTED = "[REDACTED]"


def redact(value: Any, depth: int = 0) -> Any:
    if depth > 12:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in SENSITIVE_KEYS:
                out[k] = REDACTED
            else:
                out[k] = redact(v, depth + 1)
        return out
    if isinstance(value, list | tuple):
        return [redact(v, depth + 1) for v in value]
    if isinstance(value, str):
        return HOST_CREDENTIAL_PATTERN.sub(REDACTED, JWT_PATTERN.sub(REDACTED, API_KEY_PATTERN.sub(REDACTED, value)))
    return value


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(redact(fields))
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(f"pml.{name}")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
        logger.setLevel(logging.INFO)
    return logger


def log(logger: logging.Logger, level: int, message: str, **fields: Any) -> None:
    logger.log(level, message, extra={"fields": fields})
