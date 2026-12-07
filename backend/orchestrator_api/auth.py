"""Host-credential authentication for the Orchestrator API (owned by the hosts workstream).

Interface (stable; the jobs workstream codes against it)::

    @dataclass(frozen=True)
    class HostContext:
        account_id: str
        host_id: str
        key_id: str

    authenticate_host(event, *, allow_disabled: bool = False) -> HostContext
        Validates ``Authorization: Bearer pmlh_<key_id>_<secret>`` (HOSTKEY# lookup, hash compare,
        status/grace), host enabled. Raises shared.errors.ApiError 401/403. Never logs the header.
        Reporting API keys (``pml_live_…``), enrollment tokens and Cognito JWTs are rejected.

    check_request(event, ctx, *, idempotent: bool = False) -> str
        Validates X-PML-Timestamp (±CLOCK_SKEW_SECONDS) and X-PML-Request-Id (UUID); unless
        ``idempotent``, records HOSTREQ#<host>#<id> conditionally (TTL 1 day) and raises
        409 duplicate_request on replay. Returns the request id. Calling it again for the same
        event (e.g. handler and route) is a no-op that returns the same id.

    json_body(event, max_bytes=DEFAULT_MAX_BODY_BYTES) -> Any
        The parsed JSON body (``{}`` when empty); 413 when larger than ``max_bytes``.
"""

from __future__ import annotations

import base64
import binascii
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from botocore.exceptions import ClientError

from execution.common import CLOCK_SKEW_SECONDS
from execution.keys import HOST, host_request_pk, orch_partition
from hosts import credentials
from qa import common as qc
from shared import db
from shared.errors import ApiError, bad_request, conflict, forbidden, unauthorized
from shared.timeutil import iso, now, parse_iso
from shared.validation import parse_json_body

DEFAULT_MAX_BODY_BYTES = 64 * 1024
REQUEST_TTL_SECONDS = 86400
_CHECKED = "_pml_checked_request_id"  # marker on the event: request id already recorded


@dataclass(frozen=True)
class HostContext:
    account_id: str
    host_id: str
    key_id: str


def header(event: dict[str, Any], name: str) -> str | None:
    lower = name.lower()
    for key, value in (event.get("headers") or {}).items():
        if isinstance(key, str) and key.lower() == lower:
            return value if isinstance(value, str) else None
    return None


def bearer(event: dict[str, Any]) -> str | None:
    """The bearer token of the Authorization header (never logged or echoed)."""
    raw = header(event, "authorization")
    if not raw or len(raw) > 4096:
        return None
    scheme, _, token = raw.strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _reject_foreign(token: str) -> None:
    if token.startswith("pml_live_"):
        raise unauthorized(
            "Reporting API keys cannot be used with the Orchestrator API. Use the host credential.",
            "reporting_key_rejected",
        )
    if token.startswith(credentials.ENROLL_PREFIX):
        raise unauthorized("Enrollment tokens can only be used to register a host.", "invalid_host_credential")


def authenticate_host(event: dict[str, Any], *, allow_disabled: bool = False) -> HostContext:
    token = bearer(event)
    if not token:
        raise unauthorized("Missing host credential.", "missing_host_credential")
    _reject_foreign(token)
    key_id = credentials.parse_host_key(token)
    if key_id is None:
        raise unauthorized("Invalid host credential.", "invalid_host_credential")
    lookup = credentials.get_lookup(key_id)
    if not lookup or not credentials.verify(token, lookup.get("key_hash")):
        raise unauthorized("Invalid host credential.", "invalid_host_credential")
    problem = credentials.lookup_is_valid(lookup)
    if problem:
        raise unauthorized(
            "This host credential was revoked." if problem.endswith("revoked") else "This host credential expired.",
            problem,
        )
    account_id, host_id = lookup.get("account_id"), lookup.get("host_id")
    if not account_id or not host_id:
        raise unauthorized("Invalid host credential.", "invalid_host_credential")
    host = qc.get_item(orch_partition(account_id), f"{HOST}{host_id}", consistent=True)
    if not host or host.get("account_id") != account_id or host.get("deregistered_at"):
        raise unauthorized("This host is no longer registered.", "host_deregistered")
    if not allow_disabled and not host.get("enabled", True):
        raise forbidden("This host is disabled.", "host_disabled")
    return HostContext(account_id=account_id, host_id=host_id, key_id=key_id)


def check_timestamp(event: dict[str, Any]) -> None:
    raw = header(event, "x-pml-timestamp")
    if not raw:
        raise bad_request("X-PML-Timestamp is required.", "missing_timestamp")
    try:
        sent = parse_iso(raw[:64])
    except ValueError as exc:
        raise bad_request("X-PML-Timestamp must be an ISO-8601 timestamp.", "invalid_timestamp") from exc
    if abs((now() - sent).total_seconds()) > CLOCK_SKEW_SECONDS:
        raise unauthorized(
            "The request timestamp is outside the allowed window. Check the host clock.", "stale_request"
        )


def request_id(event: dict[str, Any]) -> str:
    raw = header(event, "x-pml-request-id")
    if not raw:
        raise bad_request("X-PML-Request-Id is required.", "missing_request_id")
    try:
        return str(uuid.UUID(raw.strip()[:64]))
    except ValueError as exc:
        raise bad_request("X-PML-Request-Id must be a UUID.", "invalid_request_id") from exc


def check_request(event: dict[str, Any], ctx: HostContext, *, idempotent: bool = False) -> str:
    rid = request_id(event)
    check_timestamp(event)
    if event.get(_CHECKED) == rid:
        return rid
    if not idempotent:
        at = now()
        try:
            db.platform_table().put_item(
                Item={
                    "pk": host_request_pk(ctx.host_id, rid),
                    "sk": "SEEN",
                    "account_id": ctx.account_id,
                    "seen_at": iso(at),
                    "expires_at": int((at + timedelta(seconds=REQUEST_TTL_SECONDS)).timestamp()),
                },
                ConditionExpression="attribute_not_exists(pk)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise conflict("This request was already processed.", "duplicate_request") from exc
            raise
    event[_CHECKED] = rid
    return rid


def json_body(event: dict[str, Any], max_bytes: int = DEFAULT_MAX_BODY_BYTES) -> Any:
    body = event.get("body")
    if body is None or body == "":
        return {}
    if event.get("isBase64Encoded"):
        if len(body) > (max_bytes * 4) // 3 + 8:
            raise ApiError(413, "payload_too_large", "Request body is too large.")
        try:
            body = base64.b64decode(body, validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
            raise bad_request("Request body must be UTF-8 JSON.", "invalid_json") from exc
    if not isinstance(body, str) or len(body.encode("utf-8")) > max_bytes:
        raise ApiError(413, "payload_too_large", "Request body is too large.")
    return parse_json_body(body)
