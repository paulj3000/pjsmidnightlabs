"""Identifier generation.

Message identifiers are ULIDs: 48-bit millisecond timestamp + 80 bits of
randomness, Crockford base32 encoded. They sort lexicographically in time
order, which lets DynamoDB sort keys double as chronological ordering and
lets date-range queries be expressed as key ranges.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime

from .timeutil import epoch_ms, now

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
AGENT_ID_RE = re.compile(r"^agt_[0-9a-f]{32}$")
ACCOUNT_ID_RE = re.compile(r"^acct_[0-9a-f]{32}$")
KEY_ID_RE = re.compile(r"^[0-9a-z]{20}$")
MAX_ULID_TIME = (1 << 48) - 1


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def ulid(at: datetime | None = None, randomness: bytes | None = None) -> str:
    ts = epoch_ms(at or now())
    if ts < 0 or ts > MAX_ULID_TIME:
        raise ValueError("timestamp outside ULID range")
    rand = randomness if randomness is not None else secrets.token_bytes(10)
    if len(rand) < 10:
        raise ValueError("ULID randomness must be at least 10 bytes")
    return _encode(ts, 10) + _encode(int.from_bytes(rand[:10], "big"), 16)


def deterministic_ulid(at: datetime, seed: str) -> str:
    """A ULID whose random component is derived from ``seed`` (used for idempotent imports)."""
    return ulid(at, hashlib.sha256(seed.encode("utf-8")).digest())


def ulid_time_bound(at: datetime, upper: bool) -> str:
    ts = max(0, min(MAX_ULID_TIME, epoch_ms(at)))
    return _encode(ts, 10) + ("Z" * 16 if upper else "0" * 16)


def ulid_timestamp_ms(value: str) -> int:
    result = 0
    for ch in value[:10]:
        result = result * 32 + CROCKFORD.index(ch)
    return result


def is_ulid(value: object) -> bool:
    return isinstance(value, str) and bool(ULID_RE.match(value))


def agent_id_for(agent_name: str) -> str:
    """Agents are identified by name within an account; the ID is a stable hash of the name."""
    digest = hashlib.sha256(agent_name.encode("utf-8")).hexdigest()[:32]
    return f"agt_{digest}"


def new_account_id() -> str:
    return f"acct_{secrets.token_hex(16)}"
