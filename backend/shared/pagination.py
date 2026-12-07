"""Opaque pagination cursors.

Cursors never contain an account identifier. They carry only the position
within the caller's own data (e.g. a message ULID or an offset); the server
rebuilds the DynamoDB ``ExclusiveStartKey`` from the authenticated account,
so a manipulated cursor can never reach another tenant's partition.
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from .errors import bad_request
from .ids import is_ulid

MAX_CURSOR_LENGTH = 512


def encode_cursor(kind: str, position: Any) -> str:
    raw = json.dumps({"v": 1, "t": kind, "p": position}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None, kind: str) -> Any:
    if cursor is None or cursor == "":
        return None
    if len(cursor) > MAX_CURSOR_LENGTH:
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise bad_request("Invalid pagination cursor.", "invalid_cursor") from exc
    if not isinstance(data, dict) or data.get("v") != 1 or data.get("t") != kind:
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    return data.get("p")


def decode_message_cursor(cursor: str | None) -> str | None:
    position = decode_cursor(cursor, "msg")
    if position is None:
        return None
    if not is_ulid(position):
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    return position


def decode_offset_cursor(cursor: str | None, maximum: int) -> int:
    position = decode_cursor(cursor, "off")
    if position is None:
        return 0
    if not isinstance(position, int) or isinstance(position, bool) or position < 0 or position > maximum:
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    return position


def parse_limit(raw: str | None, default: int = 25, maximum: int = 100) -> int:
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise bad_request("limit must be an integer.", "invalid_limit") from exc
    if value < 1 or value > maximum:
        raise bad_request(f"limit must be between 1 and {maximum}.", "invalid_limit")
    return value
