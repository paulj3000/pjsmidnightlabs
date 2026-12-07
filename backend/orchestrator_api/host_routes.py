"""Host lifecycle routes of the Orchestrator API (hosts workstream): register, config, heartbeat,
worktrees, credentials/rotate, unregister. ``ROUTES`` maps "METHOD /path" to fn(event, ctx|None).

Authentication and replay checks are done by ``handler`` before a route runs; routes only read
the (size-capped) body and act on ``ctx.host_id`` within ``ctx.account_id``.
"""

from __future__ import annotations

from execution import settings as exec_settings
from hosts import credentials, enrollment, health, worktrees
from hosts import hosts as host_mod
from shared.responses import ok

from . import auth

PREFIX = "/v1/orchestrator"


def register_route(event, ctx):
    # Enrollment-token authentication (the token is consumed only on success).
    return ok(enrollment.register(auth.bearer(event), auth.json_body(event)), status=201)


def config_route(event, ctx: auth.HostContext):
    host = host_mod.get_host(ctx.account_id, ctx.host_id)
    return ok(host_mod.host_config(host, exec_settings.get_settings(ctx.account_id)))


def heartbeat_route(event, ctx: auth.HostContext):
    return ok(health.record_heartbeat(ctx.account_id, ctx.host_id, auth.json_body(event)))


def worktrees_route(event, ctx: auth.HostContext):
    return ok(worktrees.record_worktrees(ctx.account_id, ctx.host_id, auth.json_body(event, 256 * 1024)))


def rotate_route(event, ctx: auth.HostContext):
    result = credentials.rotate(ctx.account_id, ctx.host_id, ctx.key_id)
    actor = f"host:{ctx.host_id}"
    details = {"previous_key_id": ctx.key_id, "key_id": result["key_id"], "grace_until": result["expires_previous_at"]}
    host_mod.audit_host(ctx.account_id, ctx.host_id, "host.credential_rotated", actor, details)
    from activity.service import record_audit

    record_audit(ctx.account_id, actor, "host.credential_rotated", "host", ctx.host_id, details)
    return ok({"credential": result["credential"], "expires_previous_at": result["expires_previous_at"]})


def unregister_route(event, ctx: auth.HostContext):
    host_mod.deregister(ctx.account_id, ctx.host_id, f"host:{ctx.host_id}", by_host=True)
    return ok({"status": "deregistered"})


ROUTES: dict = {
    f"POST {PREFIX}/register": register_route,
    f"GET {PREFIX}/config": config_route,
    f"POST {PREFIX}/heartbeat": heartbeat_route,
    f"POST {PREFIX}/worktrees": worktrees_route,
    f"POST {PREFIX}/credentials/rotate": rotate_route,
    f"POST {PREFIX}/unregister": unregister_route,
}
