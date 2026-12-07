"""Redaction of secrets in agent output, log lines and error messages.

Applied before anything leaves the process (events, local logs, error reports). The server re-applies its
own redaction; this is defence in depth, not a guarantee that arbitrary secrets are recognised.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # PEM private key blocks (RSA, EC, OPENSSH, PGP, ...), including unterminated blocks at the end of a chunk.
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
            re.S,
        ),
        "[REDACTED PRIVATE KEY]",
    ),
    # Authorization / Proxy-Authorization header values (any scheme).
    (re.compile(r"(?i)\b((?:proxy-)?authorization\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\r\n,;]+)"), r"\1" + REDACTED),
    # Bearer / Basic / Token credentials anywhere.
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + REDACTED),
    # Pjs Midnight Labs keys: reporting keys, host credentials, enrollment tokens.
    (re.compile(r"\bpml(?:_live|_test|h|e)_[A-Za-z0-9_-]{8,}"), REDACTED),
    # AWS access key ids and secret keys in key=value form.
    (re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA|ANPA|AGPA)[A-Z0-9]{16}\b"), REDACTED),
    (
        re.compile(
            r"(?i)\b(aws_secret_access_key|aws_session_token|secret_access_key)(\s*[:=]\s*)[\"']?[A-Za-z0-9/+=]{16,}[\"']?"
        ),
        r"\1\2" + REDACTED,
    ),
    # GitHub tokens (classic, fine-grained, app, OAuth, refresh).
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), REDACTED),
    # Common provider API keys (sk-..., sk-ant-...).
    (re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}"), REDACTED),
    # Generic "password=..." / "secret: ..." / "api_key=..." assignments.
    (
        re.compile(
            r"(?i)\b([A-Za-z0-9_]*(?:password|passwd|secret|api[_-]?key|access[_-]?token)[A-Za-z0-9_]*)(\s*[:=]\s*)[\"']?[^\s\"',;]{6,}[\"']?"
        ),
        r"\1\2" + REDACTED,
    ),
)


def redact_text(text: str) -> str:
    if not text:
        return text
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(value: Any, depth: int = 0) -> Any:
    """Recursively redact strings inside JSON-like values."""
    if depth > 8:
        return "[TRUNCATED]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v, depth + 1) for v in value]
    return value


def mask(secret: str | None) -> str:
    """Display form of a credential: prefix only, never the secret part."""
    if not secret:
        return "(none)"
    head = secret.split("_", 2)
    return f"{head[0]}_{head[1][:4]}…" if len(head) >= 2 and head[1] else "****"
