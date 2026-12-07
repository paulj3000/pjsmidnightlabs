"""Host-credential authentication for the Orchestrator API (owned by the hosts workstream).

Interface (stable; the jobs workstream codes against it)::

    @dataclass(frozen=True)
    class HostContext:
        account_id: str
        host_id: str
        key_id: str

    authenticate_host(event) -> HostContext
        Validates ``Authorization: Bearer pmlh_<key_id>_<secret>`` (HOSTKEY# lookup, hash compare,
        status/grace), host enabled. Raises shared.errors.ApiError 401/403. Never logs the header.

    check_request(event, ctx, *, idempotent: bool = False) -> str
        Validates X-PML-Timestamp (±CLOCK_SKEW_SECONDS) and X-PML-Request-Id (UUID); unless
        ``idempotent``, records HOSTREQ#<host>#<id> conditionally (TTL 1 day) and raises
        409 duplicate_request on replay. Returns the request id.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HostContext:
    account_id: str
    host_id: str
    key_id: str


def authenticate_host(event) -> HostContext:  # pragma: no cover - implemented by the hosts workstream
    raise NotImplementedError


def check_request(event, ctx: HostContext, *, idempotent: bool = False) -> str:  # pragma: no cover
    raise NotImplementedError
