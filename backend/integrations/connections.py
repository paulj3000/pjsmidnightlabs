"""Integration connections, container discovery, bindings, manual sync and sync runs (contract §10).

Credentials arrive exactly once (connect / rotate), are verified with the provider,
stored in Secrets Manager (``credentials.py``) and never written to DynamoDB, queued,
logged or returned. Every connection is in the caller's account partition; a
connection id from another account is simply not found.
"""

from __future__ import annotations

import contextlib
import logging
import re
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from qa.common import (
    Issues,
    body_object,
    check_expected,
    choice,
    expected_version,
    require_project,
    text,
    versioned_update,
)
from shared.errors import ApiError, bad_request, conflict, not_found
from shared.logs import get_logger, log
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso
from work.common import TASK_PRIORITIES, TASK_STATUSES, TASK_TYPES, USER_ONLY_TARGETS

from . import credentials, store
from .common import DEFAULT_FIELD_OWNERSHIP, EXTERNAL_ID_RE, OWNERS, STATUS_SYNC_POLICIES, SYNC_FIELDS, new_id
from .keys import BIND, CONN, SYNC, integ_partition
from .providers import registry
from .providers.base import CAP_WEBHOOKS, WRITE_CAPABILITIES, CredentialsRevoked, ProviderError, RateLimited

logger = get_logger("integrations")
CREDENTIAL_RE = re.compile(r"^[A-Za-z0-9_\-]{16,512}$")
CONNECT_FIELDS = {"name", "api_key", "token", "app_secret"}
PATCH_FIELDS = {"name", "write_enabled", "write_permissions", "auto_sync", "expected_version"}
BINDING_FIELDS = {
    "container_id",
    "project_id",
    "list_status_map",
    "label_priority_map",
    "label_type_map",
    "field_ownership",
    "status_sync_policy",
    "allowed_move_lists",
    "completion_lists",
    "import_comments",
    "import_members",
    "expected_version",
}
MAX_MAP_ENTRIES = 200
# A synchronization can never verify, complete or archive a task: those statuses cannot be mapped.
IMPORTABLE_STATUSES = tuple(s for s in TASK_STATUSES if s not in USER_ONLY_TARGETS and s != "archived")


# ---------------------------------------------------------------- credentials


def _credentials(payload: dict[str, Any], issues: Issues, *, rotating: bool) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in ("api_key", "token", "app_secret"):
        value = payload.get(name)
        required = name == "token" or (name == "api_key" and not rotating)
        if value is None or value == "":
            if required:
                issues.add(name, "required")
            continue
        if not isinstance(value, str) or not CREDENTIAL_RE.match(value.strip()):
            issues.add(name, "has an invalid format")  # never echo the value
            continue
        out[name] = value.strip()
    return out


def _verify(account_id: str, creds: dict[str, str]) -> tuple[dict[str, Any], list[str], str | None]:
    """Verify credentials with the provider and discover capabilities (before anything is stored)."""
    adapter = registry.adapter_for("trello", account_id, creds)
    try:
        identity = adapter.verify_credentials()
        caps = adapter.discover_capabilities()
    except CredentialsRevoked as exc:
        raise bad_request("The provider rejected these credentials.", "invalid_credentials") from exc
    except RateLimited as exc:
        raise ApiError(
            503,
            "provider_rate_limited",
            "The provider's rate limit was reached. Try again shortly.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except ProviderError as exc:
        raise ApiError(502, "provider_error", "The provider could not verify the credentials.") from exc
    return identity, caps, getattr(adapter, "token_expires_at", None)


def connect_trello(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in CONNECT_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    name = text(payload, "name", 100, issues, required=True)
    creds = _credentials(payload, issues, rotating=False)
    issues.raise_if_any()
    existing = store.load_prefix(account_id, CONN, maximum=store.MAX_CONNECTIONS * 4)
    if len([c for c in existing if c.get("status") != "disconnected"]) >= store.MAX_CONNECTIONS:
        raise conflict("The maximum number of integrations has been reached.", "limit_reached")
    identity, caps, expires = _verify(account_id, creds)
    connection_id = new_id("connection")
    at = now_iso()
    item = {
        "pk": integ_partition(account_id),
        "sk": f"{CONN}{connection_id}",
        "account_id": account_id,
        "connection_id": connection_id,
        "provider": "trello",
        "name": name,
        "status": "active",
        "external_account": identity,
        "capabilities": caps,
        "write_enabled": False,  # external writes are disabled by default
        "write_permissions": [],
        "auto_sync": False,
        "token_expires_at": expires,
        "callback_url": store.callback_url(connection_id) if CAP_WEBHOOKS in caps else None,
        "created_at": at,
        "created_by": actor,
        "updated_at": at,
        "version": 1,
    }
    item = {k: v for k, v in item.items() if v is not None}
    credentials.create(account_id, connection_id, "trello", creds)
    try:
        store.table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
        store.set_lookup(item)
    except Exception:
        store.table().delete_item(Key={"pk": integ_partition(account_id), "sk": f"{CONN}{connection_id}"})
        credentials.schedule_delete(account_id, connection_id, force=True)
        raise
    record_audit(account_id, actor, "integration.connected", "integration", connection_id, {"provider": "trello"})
    record_activity(
        account_id,
        type="trello.connection.created",
        title=f"Trello connected: {name}",
        actor=actor,
        details={"connection_id": connection_id, "capabilities": caps},
    )
    log(logger, logging.INFO, "integration connected", provider="trello", connection_id=connection_id)
    return store.public_connection(item)


def rotate_credentials(account_id: str, connection_id: str, payload: Any, actor: str) -> dict[str, Any]:
    connection = store.get_connection(account_id, connection_id, consistent=True)
    if connection.get("status") == "disconnected":
        raise conflict("This integration is disconnected.", "connection_disconnected")
    if connection.get("provider") not in registry.CONNECTABLE:
        raise conflict("This integration has no credentials.", "not_supported")
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in CONNECT_FIELDS - {"name"}:
            issues.add(str(key)[:64], "unknown field")
    new = _credentials(payload, issues, rotating=True)
    issues.raise_if_any()
    try:
        current = credentials.read(account_id, connection_id, fresh=True)
    except credentials.CredentialsUnavailable:
        current = {}
    merged = {**current, **new}
    if not merged.get("api_key"):
        raise bad_request("api_key is required.", "invalid_credentials")
    identity, caps, expires = _verify(account_id, merged)
    previous = (connection.get("external_account") or {}).get("id")
    if previous and identity.get("id") != previous:
        raise conflict("The new credentials belong to a different external account.", "account_mismatch")
    credentials.rotate(account_id, connection_id, merged)
    sets: dict[str, Any] = {
        "status": "active",
        "external_account": identity,
        "capabilities": caps,
        "write_permissions": [p for p in connection.get("write_permissions") or [] if p in caps],
        "version": int(connection.get("version", 1)) + 1,
    }
    removes: tuple[str, ...] = ("last_error",)
    if CAP_WEBHOOKS in caps and store.callback_url(connection_id):
        sets["callback_url"] = store.callback_url(connection_id)
    if expires:
        sets["token_expires_at"] = expires
    else:
        removes += ("token_expires_at",)
    store.update_connection(account_id, connection_id, sets, removes)
    updated = store.get_connection(account_id, connection_id, consistent=True)
    store.set_lookup(updated)
    record_audit(account_id, actor, "integration.credentials_rotated", "integration", connection_id, {})
    record_activity(
        account_id,
        type="trello.connection.credentials_rotated",
        title=f"Integration credentials rotated: {connection.get('name')}",
        actor=actor,
        details={"connection_id": connection_id},
    )
    return store.public_connection(updated)


# ---------------------------------------------------------------- connections


def list_connections(account_id: str) -> list[dict[str, Any]]:
    items = store.load_prefix(account_id, CONN, maximum=store.MAX_CONNECTIONS * 4)
    items.sort(key=lambda i: i.get("created_at") or "", reverse=True)
    return [store.public_connection(i) for i in items]


def update_connection(account_id: str, connection_id: str, payload: Any, actor: str) -> dict[str, Any]:
    connection = store.get_connection(account_id, connection_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in PATCH_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    expected = expected_version(payload, issues)
    sets: dict[str, Any] = {}
    if "name" in payload:
        sets["name"] = text(payload, "name", 100, issues, required=True)
    for flag in ("write_enabled", "auto_sync"):
        if flag in payload:
            if not isinstance(payload[flag], bool):
                issues.add(flag, "must be a boolean")
            else:
                sets[flag] = payload[flag]
    if "write_permissions" in payload:
        perms = payload["write_permissions"]
        caps = set(connection.get("capabilities") or [])
        if not isinstance(perms, list) or len(perms) > len(WRITE_CAPABILITIES):
            issues.add("write_permissions", "must be a list of write capabilities")
        else:
            for perm in perms:
                if perm not in WRITE_CAPABILITIES:
                    issues.add("write_permissions", "must contain only: " + ", ".join(WRITE_CAPABILITIES))
                    break
                if perm not in caps:
                    issues.add("write_permissions", f"the connection's credentials do not allow '{perm}'")
                    break
            else:
                sets["write_permissions"] = sorted(set(perms))
    issues.raise_if_any()
    version = check_expected(connection, expected, "integration")
    if not sets:
        return store.public_connection(connection)
    if connection.get("status") == "disconnected":
        raise conflict("This integration is disconnected.", "connection_disconnected")
    versioned_update(
        integ_partition(account_id),
        f"{CONN}{connection_id}",
        current_version=version,
        sets={**sets, "updated_at": now_iso(), "updated_by": actor},
        label="integration",
    )
    updated = store.get_connection(account_id, connection_id, consistent=True)
    if "auto_sync" in sets:
        store.set_lookup(updated)
    changes = {k: {"from": connection.get(k), "to": v} for k, v in sets.items() if connection.get(k) != v}
    if changes:
        record_audit(account_id, actor, "integration.settings_changed", "integration", connection_id, changes)
    record_activity(
        account_id,
        type="trello.connection.updated",
        title=f"Integration updated: {updated.get('name')}",
        actor=actor,
        details={"connection_id": connection_id, "fields": sorted(sets)},
    )
    return store.public_connection(updated)


def disconnect(account_id: str, connection_id: str, actor: str) -> dict[str, Any]:
    """Remove our webhooks, stop syncing and schedule the secret for deletion. Tasks are kept."""
    connection = store.get_connection(account_id, connection_id, consistent=True)
    if connection.get("status") == "disconnected":
        return store.public_connection(connection)
    removed, failed = 0, 0
    hooks = [b for b in store.bindings(account_id, connection_id) if b.get("webhook_id")]
    adapter = None
    if hooks:
        try:
            adapter = store.adapter(account_id, connection)
        except ProviderError:
            adapter = None
    for binding in hooks:
        try:
            if adapter is None:
                raise ProviderError("The connection's credentials are unavailable.")
            adapter.delete_webhook(binding["webhook_id"])
            removed += 1
        except ProviderError:
            failed += 1  # the endpoint answers 410 for disconnected connections, so Trello removes it
        _set_binding(account_id, binding, {}, removes=("webhook_id",))
    update = {"status": "disconnected", "auto_sync": False, "write_enabled": False, "write_permissions": []}
    store.update_connection(
        account_id,
        connection_id,
        {**update, "disconnected_at": now_iso(), "version": int(connection.get("version", 1)) + 1},
    )
    store.set_lookup({**connection, **update})
    credentials.schedule_delete(account_id, connection_id)
    record_audit(
        account_id,
        actor,
        "integration.disconnected",
        "integration",
        connection_id,
        {"webhooks_removed": removed, "webhooks_failed": failed},
    )
    record_activity(
        account_id,
        type="trello.connection.disconnected",
        title=f"Integration disconnected: {connection.get('name')}",
        summary="Synchronization stopped and the stored credentials were scheduled for deletion. "
        "Imported tasks were kept.",
        actor=actor,
        details={"connection_id": connection_id},
    )
    return store.public_connection(store.get_connection(account_id, connection_id, consistent=True))


# ---------------------------------------------------------------- containers


def _active_adapter(account_id: str, connection: dict[str, Any]):
    store.require_usable(connection)
    return store.provider_call(account_id, connection, store.adapter, account_id, connection)


def _container_id(value: Any) -> str:
    if not isinstance(value, str) or not EXTERNAL_ID_RE.match(value):
        raise not_found("Container not found.")
    return value


def list_containers(account_id: str, connection_id: str) -> list[dict[str, Any]]:
    connection = store.get_connection(account_id, connection_id)
    adapter = _active_adapter(account_id, connection)
    containers = store.provider_call(account_id, connection, adapter.list_containers)
    bound = {b["container_id"]: b["project_id"] for b in store.bindings(account_id, connection_id)}
    return [
        {
            "external_id": c.external_id,
            "name": c.name,
            "url": c.url,
            "closed": c.closed,
            "bound_project_id": bound.get(c.external_id),
        }
        for c in containers
    ]


def describe_container(account_id: str, connection: dict[str, Any], container_id: str) -> dict[str, Any]:
    adapter = _active_adapter(account_id, connection)
    detail = dict(store.provider_call(account_id, connection, adapter.describe_container, _container_id(container_id)))
    detail["custom_fields"] = [
        {"id": f["id"], "name": f.get("name"), "type": f.get("type")} for f in detail.get("custom_fields") or []
    ]
    return detail


# ---------------------------------------------------------------- bindings


def _id_list(payload: dict, name: str, allowed: set[str], issues: Issues) -> list[str] | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > MAX_MAP_ENTRIES:
        issues.add(name, f"must be a list of at most {MAX_MAP_ENTRIES} ids")
        return None
    out: list[str] = []
    for entry in value:
        if not isinstance(entry, str) or entry not in allowed:
            issues.add(name, "contains an id that is not part of the container")
            return None
        if entry not in out:
            out.append(entry)
    return out


def _id_map(payload: dict, name: str, keys: set[str], values: tuple[str, ...], issues: Issues) -> dict | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > MAX_MAP_ENTRIES:
        issues.add(name, f"must be an object of at most {MAX_MAP_ENTRIES} entries")
        return None
    for key, target in value.items():
        if key not in keys:
            issues.add(f"{name}.{str(key)[:40]}", "is not part of the container")
            return None
        if target not in values:
            issues.add(f"{name}.{str(key)[:40]}", "must be one of: " + ", ".join(values))
            return None
    return dict(value)


def validate_binding(payload: dict[str, Any], detail: dict[str, Any], issues: Issues) -> dict[str, Any]:
    lists = {str(lst["id"]) for lst in detail.get("lists") or []}
    labels = {str(lbl["id"]) for lbl in detail.get("labels") or []}
    out: dict[str, Any] = {}
    for name, keys, values in (
        ("list_status_map", lists, IMPORTABLE_STATUSES),
        ("label_priority_map", labels, TASK_PRIORITIES),
        ("label_type_map", labels, TASK_TYPES),
    ):
        mapped = _id_map(payload, name, keys, values, issues)
        if mapped is not None:
            out[name] = mapped
    if "field_ownership" in payload:
        value = payload["field_ownership"]
        if not isinstance(value, dict) or any(k not in SYNC_FIELDS or v not in OWNERS for k, v in value.items()):
            issues.add("field_ownership", "must map " + ", ".join(SYNC_FIELDS) + " to " + ", ".join(OWNERS))
        else:
            out["field_ownership"] = {**DEFAULT_FIELD_OWNERSHIP, **value}
    policy = choice(payload, "status_sync_policy", STATUS_SYNC_POLICIES, issues)
    if policy:
        out["status_sync_policy"] = policy
    for name in ("allowed_move_lists", "completion_lists"):
        ids = _id_list(payload, name, lists, issues)
        if ids is not None:
            out[name] = ids
    for flag in ("import_comments", "import_members"):
        if flag in payload:
            if not isinstance(payload[flag], bool):
                issues.add(flag, "must be a boolean")
            else:
                out[flag] = payload[flag]
    return out


def _check_lists(binding: dict[str, Any], issues: Issues) -> None:
    allowed = set(binding.get("allowed_move_lists") or [])
    if any(lst not in allowed for lst in binding.get("completion_lists") or []):
        issues.add("completion_lists", "every completion list must also be an allowed move list")


def create_binding(account_id: str, connection_id: str, payload: Any, actor: str) -> dict[str, Any]:
    connection = store.get_connection(account_id, connection_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in BINDING_FIELDS - {"expected_version"}:
            issues.add(str(key)[:64], "unknown field")
    container_id = payload.get("container_id")
    if not isinstance(container_id, str) or not EXTERNAL_ID_RE.match(container_id):
        issues.add("container_id", "required")
    project_id = payload.get("project_id")
    if not isinstance(project_id, str) or not project_id:
        issues.add("project_id", "required")
    issues.raise_if_any()
    require_project(account_id, project_id)
    store.require_usable(connection)
    existing = store.bindings(account_id, connection_id)
    if len(existing) >= store.MAX_BINDINGS_PER_CONNECTION:
        raise conflict("The maximum number of bindings has been reached.", "limit_reached")
    if any(b["container_id"] == container_id for b in existing):
        raise conflict("This container is already bound to a project.", "already_bound")
    detail = describe_container(account_id, connection, container_id)
    fields = validate_binding(payload, detail, issues)
    binding_id = new_id("binding")
    at = now_iso()
    item: dict[str, Any] = {
        "pk": integ_partition(account_id),
        "sk": f"{BIND}{connection_id}#{binding_id}",
        "account_id": account_id,
        "binding_id": binding_id,
        "connection_id": connection_id,
        "provider": connection.get("provider"),
        "container_id": container_id,
        "container_name": detail.get("name"),
        "project_id": project_id,
        "list_status_map": {},
        "label_priority_map": {},
        "label_type_map": {},
        "field_ownership": dict(DEFAULT_FIELD_OWNERSHIP),
        "status_sync_policy": "none",
        "allowed_move_lists": [],
        "completion_lists": [],
        "import_comments": True,
        "import_members": True,
        **fields,
        "created_at": at,
        "created_by": actor,
        "updated_at": at,
        "version": 1,
    }
    _check_lists(item, issues)
    issues.raise_if_any()
    store.table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    webhook_id = _register_webhook(account_id, connection, item)
    if webhook_id:
        item["webhook_id"] = webhook_id
        _set_binding(account_id, item, {"webhook_id": webhook_id})
    run = store.create_run(account_id, connection_id, binding_id, "initial", "queued")
    store.enqueue(sync_message(account_id, connection_id, binding_id, "initial", run["sync_id"]))
    record_audit(
        account_id,
        actor,
        "integration.binding_created",
        "integration",
        connection_id,
        {"binding_id": binding_id, "project_id": project_id, "container_id": container_id},
    )
    record_activity(
        account_id,
        type="trello.binding.created",
        title=f"Board '{detail.get('name')}' bound to a project",
        actor=actor,
        project_ids=[project_id],
        details={"connection_id": connection_id, "binding_id": binding_id},
    )
    return store.public_binding(item, run)


def _register_webhook(account_id: str, connection: dict[str, Any], binding: dict[str, Any]) -> str | None:
    """Best-effort: without a webhook, scheduled reconciliation and manual sync still work."""
    url = connection.get("callback_url")
    if CAP_WEBHOOKS not in (connection.get("capabilities") or []) or not url:
        return None
    try:
        adapter = store.adapter(account_id, connection)
        return adapter.register_webhook(binding["container_id"], url, "PJS Midnight Labs synchronization")
    except CredentialsRevoked:
        store.mark_revoked(account_id, connection)
        return None
    except ProviderError as exc:
        log(
            logger,
            logging.WARNING,
            "webhook registration failed",
            connection_id=connection["connection_id"],
            code=exc.code,
        )
        return None


def _set_binding(account_id: str, binding: dict[str, Any], sets: dict[str, Any], removes: tuple[str, ...] = ()) -> None:
    names = {f"#s{i}": k for i, k in enumerate(sets)}
    expression = "SET updated_at = :u" + "".join(f", #s{i} = :s{i}" for i in range(len(sets)))
    vals: dict[str, Any] = {":u": now_iso(), **{f":s{i}": v for i, v in enumerate(sets.values())}}
    if removes:
        names.update({f"#r{i}": k for i, k in enumerate(removes)})
        expression += " REMOVE " + ", ".join(f"#r{i}" for i in range(len(removes)))
    kwargs: dict[str, Any] = {
        "Key": {"pk": integ_partition(account_id), "sk": f"{BIND}{binding['connection_id']}#{binding['binding_id']}"},
        "UpdateExpression": expression,
        "ExpressionAttributeValues": vals,
        "ConditionExpression": "attribute_exists(sk)",
    }
    if names:
        kwargs["ExpressionAttributeNames"] = names
    try:
        store.table().update_item(**kwargs)
    except ClientError as exc:
        if not store.is_conditional_failure(exc):
            raise


def update_binding(account_id: str, connection_id: str, binding_id: str, payload: Any, actor: str) -> dict:
    connection = store.get_connection(account_id, connection_id)
    binding = store.get_binding(account_id, connection_id, binding_id, consistent=True)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in BINDING_FIELDS - {"container_id", "project_id"}:
            issues.add(str(key)[:64], "unknown field")
    expected = expected_version(payload, issues)
    issues.raise_if_any()
    version = check_expected(binding, expected, "binding")
    id_fields = ("list_status_map", "label_priority_map", "label_type_map", "allowed_move_lists", "completion_lists")
    if any(k in payload for k in id_fields):
        detail = describe_container(account_id, connection, binding["container_id"])
    else:
        detail = {"lists": [], "labels": []}
    fields = validate_binding(payload, detail, issues)
    _check_lists({**binding, **fields}, issues)
    issues.raise_if_any()
    if not fields:
        return store.public_binding(binding)
    versioned_update(
        integ_partition(account_id),
        binding["sk"],
        current_version=version,
        sets={**fields, "updated_at": now_iso(), "updated_by": actor},
        label="binding",
    )
    audited = {k: {"from": binding.get(k), "to": v} for k, v in fields.items() if binding.get(k) != v}
    if audited:
        record_audit(
            account_id,
            actor,
            "integration.binding_updated",
            "integration",
            connection_id,
            {"binding_id": binding_id, "changes": audited},
        )
    return store.public_binding(store.get_binding(account_id, connection_id, binding_id, consistent=True))


def delete_binding(account_id: str, connection_id: str, binding_id: str, actor: str) -> dict[str, Any]:
    """Unbind. External data is never deleted; imported tasks and their links are kept."""
    connection = store.get_connection(account_id, connection_id)
    binding = store.get_binding(account_id, connection_id, binding_id, consistent=True)
    if binding.get("webhook_id") and connection.get("status") == "active":
        with contextlib.suppress(ProviderError):  # once unbound, deliveries for this board are ignored
            store.adapter(account_id, connection).delete_webhook(binding["webhook_id"])
    store.table().delete_item(Key={"pk": binding["pk"], "sk": binding["sk"]})
    record_audit(
        account_id,
        actor,
        "integration.binding_deleted",
        "integration",
        connection_id,
        {"binding_id": binding_id, "project_id": binding.get("project_id")},
    )
    record_activity(
        account_id,
        type="trello.binding.deleted",
        title=f"Board '{binding.get('container_name')}' unbound",
        actor=actor,
        project_ids=[binding["project_id"]],
        details={"connection_id": connection_id, "binding_id": binding_id},
    )
    return {"deleted": True}


def sync_message(account_id: str, connection_id: str, binding_id: str, mode: str, sync_id: str | None) -> dict:
    return {
        "type": "sync",
        "account_id": account_id,
        "connection_id": connection_id,
        "binding_id": binding_id,
        "mode": mode,
        "sync_id": sync_id,
    }


def manual_sync(account_id: str, connection_id: str, binding_id: str) -> dict[str, Any]:
    connection = store.get_connection(account_id, connection_id)
    store.require_usable(connection)
    store.get_binding(account_id, connection_id, binding_id)
    run = store.create_run(account_id, connection_id, binding_id, "manual", "queued")
    store.enqueue(sync_message(account_id, connection_id, binding_id, "manual", run["sync_id"]))
    return store.public_run(run)


def list_runs(account_id: str, connection_id: str, params: dict[str, str]) -> tuple[list, dict]:
    store.get_connection(account_id, connection_id)
    limit = parse_limit(params.get("limit"))
    offset = decode_offset_cursor(params.get("cursor"), store.MAX_LOADED)
    runs = [
        r
        for r in store.load_prefix(account_id, SYNC, maximum=2000, forward=False)
        if r.get("connection_id") == connection_id
        and (not params.get("binding_id") or r.get("binding_id") == params["binding_id"])
    ]
    page = runs[offset : offset + limit]
    cursor = encode_cursor("off", offset + limit) if offset + limit < len(runs) else None
    return [store.public_run(r) for r in page], {"limit": limit, "next_cursor": cursor}


# ---------------------------------------------------------------- routes


def list_route(ctx):
    return ok({"items": list_connections(ctx.account_id)})


def connect_trello_route(ctx):
    ctx.require_active()
    return ok(connect_trello(ctx.account_id, ctx.json_body(), ctx.actor), status=201)


def get_route(ctx):
    return ok(store.public_connection(store.get_connection(ctx.account_id, ctx.path("connectionId"))))


def patch_route(ctx):
    ctx.require_active()
    return ok(update_connection(ctx.account_id, ctx.path("connectionId"), ctx.json_body(), ctx.actor))


def credentials_route(ctx):
    ctx.require_active()
    return ok(rotate_credentials(ctx.account_id, ctx.path("connectionId"), ctx.json_body(), ctx.actor))


def disconnect_route(ctx):
    ctx.require_active()
    return ok(disconnect(ctx.account_id, ctx.path("connectionId"), ctx.actor))


def containers_route(ctx):
    return ok({"items": list_containers(ctx.account_id, ctx.path("connectionId"))})


def container_route(ctx):
    connection = store.get_connection(ctx.account_id, ctx.path("connectionId"))
    detail = describe_container(ctx.account_id, connection, ctx.path("containerId"))
    bound = {b["container_id"]: b["project_id"] for b in store.bindings(ctx.account_id, connection["connection_id"])}
    return ok({**detail, "bound_project_id": bound.get(detail.get("external_id"))})


def bindings_route(ctx):
    connection = store.get_connection(ctx.account_id, ctx.path("connectionId"))
    items = store.bindings(ctx.account_id, connection["connection_id"])
    items.sort(key=lambda b: b.get("created_at") or "")
    return ok({"items": [store.public_binding(b) for b in items]})


def create_binding_route(ctx):
    ctx.require_active()
    return ok(create_binding(ctx.account_id, ctx.path("connectionId"), ctx.json_body(), ctx.actor), status=201)


def get_binding_route(ctx):
    store.get_connection(ctx.account_id, ctx.path("connectionId"))
    binding = store.get_binding(ctx.account_id, ctx.path("connectionId"), ctx.path("bindingId"))
    return ok(store.public_binding(binding))


def patch_binding_route(ctx):
    ctx.require_active()
    return ok(
        update_binding(ctx.account_id, ctx.path("connectionId"), ctx.path("bindingId"), ctx.json_body(), ctx.actor)
    )


def delete_binding_route(ctx):
    ctx.require_active()
    return ok(delete_binding(ctx.account_id, ctx.path("connectionId"), ctx.path("bindingId"), ctx.actor))


def sync_route(ctx):
    ctx.require_active()
    return ok(manual_sync(ctx.account_id, ctx.path("connectionId"), ctx.path("bindingId")), status=202)


def runs_route(ctx):
    items, pagination = list_runs(ctx.account_id, ctx.path("connectionId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


ROUTES: dict = {
    "GET /v1/integrations": list_route,
    "POST /v1/integrations/trello": connect_trello_route,
    "GET /v1/integrations/{connectionId}": get_route,
    "PATCH /v1/integrations/{connectionId}": patch_route,
    "POST /v1/integrations/{connectionId}/credentials": credentials_route,
    "POST /v1/integrations/{connectionId}/disconnect": disconnect_route,
    "GET /v1/integrations/{connectionId}/containers": containers_route,
    "GET /v1/integrations/{connectionId}/containers/{containerId}": container_route,
    "GET /v1/integrations/{connectionId}/bindings": bindings_route,
    "POST /v1/integrations/{connectionId}/bindings": create_binding_route,
    "GET /v1/integrations/{connectionId}/bindings/{bindingId}": get_binding_route,
    "PATCH /v1/integrations/{connectionId}/bindings/{bindingId}": patch_binding_route,
    "DELETE /v1/integrations/{connectionId}/bindings/{bindingId}": delete_binding_route,
    "POST /v1/integrations/{connectionId}/bindings/{bindingId}/sync": sync_route,
    "GET /v1/integrations/{connectionId}/sync-runs": runs_route,
}
