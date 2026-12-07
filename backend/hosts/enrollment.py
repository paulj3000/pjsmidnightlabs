"""Secure host enrollment: short-lived, single-use enrollment tokens and host registration.

Token format ``pmle_<token_id>_<secret>``; only its hash is stored, in the global
``ENROLLKEY#<token_id>`` lookup (TTL). ``ENROLL#<token_id>`` in the account partition holds the
non-secret metadata shown in the dashboard. Registration consumes the token with a conditional
write inside the same transaction that creates the host and its first credential, so a token can
never register two hosts, even under concurrent requests.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from execution import settings as exec_settings
from execution.common import ENROLLMENT_TTL_DEFAULT, ENROLLMENT_TTL_MAX, check_id, new_id
from execution.keys import ENROLL, HOST, LOOKUP_SK, enroll_lookup, orch_partition
from qa import common as qc
from qa.common import Issues
from shared.errors import ApiError, conflict, not_found, unauthorized
from shared.responses import ok
from shared.timeutil import iso, now, parse_iso

from . import credentials
from . import hosts as host_mod
from .facts import validate_registration

ENROLLMENT_TTL_MIN = 300
MAX_ACTIVE_TOKENS = 50
MAX_TOKEN_PROJECTS = 50
LOOKUP_RETENTION_SECONDS = 7 * 86400  # used/expired lookups disappear a week after expiry
INSTALL_COMMAND = "pml-orchestrator register --token-stdin"


def install_command() -> str:
    """How to register: the token is read from stdin, never passed on the command line or in a URL."""
    return INSTALL_COMMAND


# ---------------------------------------------------------------- dashboard: tokens


def _validate_token_request(account_id: str, payload: Any) -> dict[str, Any]:
    payload = qc.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in {"name", "ttl_seconds", "project_ids"}:
            issues.add(str(key)[:64], "unknown field")
    out: dict[str, Any] = {"name": qc.text(payload, "name", 100, issues)}
    ttl = qc.integer(payload, "ttl_seconds", issues, minimum=ENROLLMENT_TTL_MIN, maximum=ENROLLMENT_TTL_MAX)
    out["ttl_seconds"] = ttl or ENROLLMENT_TTL_DEFAULT
    project_ids = payload.get("project_ids")
    out["project_ids"] = []
    if project_ids is not None:
        if not isinstance(project_ids, list) or len(project_ids) > MAX_TOKEN_PROJECTS:
            issues.add("project_ids", f"must be a list of at most {MAX_TOKEN_PROJECTS} project ids")
        else:
            for idx, project_id in enumerate(project_ids):
                try:
                    qc.require_project(account_id, project_id)
                except ApiError:
                    issues.add(f"project_ids[{idx}]", "project not found")
                    break
                if project_id not in out["project_ids"]:
                    out["project_ids"].append(project_id)
    issues.raise_if_any()
    return out


def _public_token(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "token_id": item["token_id"],
        "name": item.get("name"),
        "expires_at": item.get("expires_at_iso"),
        "used_at": item.get("used_at"),
        "revoked_at": item.get("revoked_at"),
        "host_id": item.get("host_id"),
        "project_ids": list(item.get("project_ids") or []),
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
    }


def _active(item: dict[str, Any], at) -> bool:
    if item.get("used_at") or item.get("revoked_at"):
        return False
    try:
        return parse_iso(str(item.get("expires_at_iso"))) > at
    except ValueError:
        return False


def _token_items(account_id: str) -> list[dict[str, Any]]:
    items = qc.load_all(orch_partition(account_id), ENROLL, maximum=500)
    return [i for i in items if i.get("account_id") == account_id]


def create_token(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    request = _validate_token_request(account_id, payload)
    at = now()
    if sum(1 for i in _token_items(account_id) if _active(i, at)) >= MAX_ACTIVE_TOKENS:
        raise conflict(f"At most {MAX_ACTIVE_TOKENS} enrollment tokens can be active.", "too_many_tokens")
    token_id = new_id("enrollment")
    secret = credentials.generate_enrollment_token(token_id)
    expires = at.timestamp() + request["ttl_seconds"]
    expires_iso = iso(at.fromtimestamp(expires, at.tzinfo))
    ttl = int(expires) + LOOKUP_RETENTION_SECONDS
    common = {
        "account_id": account_id,
        "token_id": token_id,
        "expires_at_iso": expires_iso,
        "expires_at": ttl,
        "project_ids": request["project_ids"],
        "created_at": iso(at),
        "created_by": actor[:200],
    }
    if request["name"]:
        common["name"] = request["name"]
    lookup = {"pk": enroll_lookup(token_id), "sk": LOOKUP_SK, "token_hash": secret.key_hash, **common}
    meta = {"pk": orch_partition(account_id), "sk": f"{ENROLL}{token_id}", **common}
    qc.transact(credentials.put_ops([lookup, meta]))
    record_audit(
        account_id,
        actor,
        "host.enrollment_token_created",
        "enrollment_token",
        token_id,
        {"expires_at": expires_iso, "project_ids": request["project_ids"]},
    )
    return {**_public_token(meta), "token": secret.plaintext, "install_command": install_command()}


def list_tokens(account_id: str) -> list[dict[str, Any]]:
    at = now()
    items = [_public_token(i) for i in _token_items(account_id) if _active(i, at)]
    items.sort(key=lambda t: t["created_at"] or "", reverse=True)
    return items


def revoke_token(account_id: str, token_id: str, actor: str) -> dict[str, Any]:
    check_id("enrollment", token_id, "Enrollment token")
    meta = qc.get_item(orch_partition(account_id), f"{ENROLL}{token_id}", consistent=True)
    if not meta or meta.get("account_id") != account_id:
        raise not_found("Enrollment token not found.")
    at = iso(now())
    try:
        qc.transact(
            [
                {
                    "Update": {
                        "TableName": qc.table_name(),
                        "Key": qc.values({"pk": enroll_lookup(token_id), "sk": LOOKUP_SK}),
                        "UpdateExpression": "SET revoked_at = :at",
                        "ConditionExpression": "account_id = :a AND attribute_not_exists(used_at)",
                        "ExpressionAttributeValues": qc.values({":at": at, ":a": account_id}),
                    }
                },
                {
                    "Update": {
                        "TableName": qc.table_name(),
                        "Key": qc.values({"pk": orch_partition(account_id), "sk": f"{ENROLL}{token_id}"}),
                        "UpdateExpression": "SET revoked_at = :at",
                        "ExpressionAttributeValues": qc.values({":at": at}),
                    }
                },
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise conflict("This enrollment token was already used.", "enrollment_token_used") from exc
        raise
    record_audit(account_id, actor, "host.enrollment_token_revoked", "enrollment_token", token_id)
    return {"deleted": True, "token_id": token_id}


# ---------------------------------------------------------------- host registration


def _token_lookup(token: str | None) -> tuple[str, dict[str, Any]]:
    """Authenticate an enrollment token (no state change). Raises 401 for any problem."""
    if token and token.startswith("pml_live_"):
        raise unauthorized("Reporting API keys cannot be used to register a host.", "reporting_key_rejected")
    token_id = credentials.parse_enrollment_token(token)
    if token_id is None:
        raise unauthorized("Invalid enrollment token.", "invalid_enrollment_token")
    lookup = load_lookup(token_id)
    if not lookup or not credentials.verify(token or "", lookup.get("token_hash")):
        raise unauthorized("Invalid enrollment token.", "invalid_enrollment_token")
    if lookup.get("revoked_at"):
        raise unauthorized("This enrollment token was revoked.", "enrollment_token_revoked")
    if lookup.get("used_at"):
        raise unauthorized("This enrollment token was already used.", "enrollment_token_used")
    try:
        expired = parse_iso(str(lookup.get("expires_at_iso"))) <= now()
    except ValueError:
        expired = True
    if expired:
        raise unauthorized("This enrollment token expired. Create a new one.", "enrollment_token_expired")
    return token_id, lookup


def load_lookup(token_id: str) -> dict[str, Any] | None:
    """Strongly consistent read of the token lookup (separate so tests can simulate a race)."""
    return qc.get_item(enroll_lookup(token_id), LOOKUP_SK, consistent=True)


def register(token: str | None, payload: Any) -> dict[str, Any]:
    token_id, lookup = _token_lookup(token)
    facts = validate_registration(payload)
    account_id = lookup["account_id"]
    if host_mod.host_count(account_id) >= host_mod.MAX_HOSTS:
        raise conflict(f"At most {host_mod.MAX_HOSTS} hosts can be registered.", "too_many_hosts")
    at = now()
    at_iso = iso(at)
    host_id = new_id("host")
    project_ids = list(lookup.get("project_ids") or [])
    reported_max = facts.pop("reported_max_concurrent", None)
    reported_tags = facts.pop("reported_tags", None)
    host = {
        "pk": orch_partition(account_id),
        "sk": f"{HOST}{host_id}",
        "account_id": account_id,
        "host_id": host_id,
        **facts,
        "display_name": facts.get("display_name") or facts.get("hostname"),
        "operation_mode": facts.get("operation_mode", "monitoring"),
        "local_execution_enabled": bool(facts.get("local_execution_enabled", False)),
        "max_concurrent": int(reported_max or 1),
        "reported_max_concurrent": reported_max,
        "tags": reported_tags or [],
        "enabled": True,
        "execution_enabled": False,  # owner requirement: OFF until a user explicitly enables it
        "maintenance": False,
        "supported_project_ids": project_ids,
        "enrollment_project_ids": project_ids,
        "enrollment_token_id": token_id,
        "registered_at": at_iso,
        "running_jobs": 0,
        "version": 1,
        "created_at": at_iso,
        "updated_at": at_iso,
    }
    key = credentials.generate_host_key()
    ops = [
        {
            "Update": {
                "TableName": qc.table_name(),
                "Key": qc.values({"pk": enroll_lookup(token_id), "sk": LOOKUP_SK}),
                "UpdateExpression": "SET used_at = :at, host_id = :h",
                "ConditionExpression": "attribute_exists(pk) AND attribute_not_exists(used_at) "
                "AND attribute_not_exists(revoked_at) AND expires_at_iso > :at",
                "ExpressionAttributeValues": qc.values({":at": at_iso, ":h": host_id}),
            }
        },
        {
            "Update": {
                "TableName": qc.table_name(),
                "Key": qc.values({"pk": orch_partition(account_id), "sk": f"{ENROLL}{token_id}"}),
                "UpdateExpression": "SET used_at = :at, host_id = :h",
                "ExpressionAttributeValues": qc.values({":at": at_iso, ":h": host_id}),
            }
        },
        *credentials.put_ops([host, *credentials.credential_items(account_id, host_id, key, f"enrollment:{token_id}")]),
    ]
    try:
        qc.transact(ops)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise unauthorized("This enrollment token was already used.", "enrollment_token_used") from exc
        raise
    actor = f"host:{host_id}"
    details = {"token_id": token_id, "hostname": facts.get("hostname"), "version": facts.get("orchestrator_version")}
    host_mod.audit_host(account_id, host_id, "host.enrolled", actor, details)
    record_audit(account_id, actor, "host.enrolled", "host", host_id, details)
    record_activity(
        account_id,
        type="host.registered",
        title=f"Host {host['display_name']} registered",
        severity="info",
        actor=actor,
        project_ids=project_ids,
        details={"host_id": host_id, "orchestrator_version": facts.get("orchestrator_version")},
    )
    config = host_mod.host_config(host, exec_settings.get_settings(account_id))
    return {"host_id": host_id, "credential": key.plaintext, "config": config}


# ---------------------------------------------------------------- routes


def create_token_route(ctx):
    ctx.require_active()
    return ok(create_token(ctx.account_id, ctx.json_body(), ctx.actor), status=201)


def list_tokens_route(ctx):
    return ok({"items": list_tokens(ctx.account_id)})


def revoke_token_route(ctx):
    return ok(revoke_token(ctx.account_id, ctx.path("tokenId"), ctx.actor))


ROUTES: dict = {
    "POST /v1/hosts/enrollment-tokens": create_token_route,
    "GET /v1/hosts/enrollment-tokens": list_tokens_route,
    "DELETE /v1/hosts/enrollment-tokens/{tokenId}": revoke_token_route,
}
