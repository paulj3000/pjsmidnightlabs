"""Server-side redaction of agent output (applied again even when the host already redacted).

Removes bearer tokens, ``Authorization`` values, platform/host/enrollment credentials, GitHub tokens,
AWS access keys and secrets, JWTs, private key blocks and ``password=``-style assignments.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"
_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.DOTALL),
    re.compile(r"(?i)\b(authorization|proxy-authorization)\s*[:=]\s*[^\r\n]+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{8,}"),
    re.compile(r"\bpml[hle]?_(?:live_|test_)?[0-9A-Za-z]+_[0-9A-Za-z_\-]{8,}"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\baws_?(?:secret_?access_?key|session_?token)\s*[:=]\s*\S+"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]*"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|token)\s*[:=]\s*\S+"),
)


def redact_text(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def redact_value(value: Any, depth: int = 0) -> Any:
    """Redact every string inside a small JSON value (keys that look sensitive lose their value)."""
    if depth > 6:
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        out = {}
        for key, val in value.items():
            lowered = str(key).lower()
            if any(word in lowered for word in ("authorization", "password", "secret", "token", "credential")):
                out[key] = REDACTED
            else:
                out[key] = redact_value(val, depth + 1)
        return out
    if isinstance(value, list):
        return [redact_value(v, depth + 1) for v in value]
    return value
