"""Data access shared by the integration engine modules.

Every function takes the *authenticated* (or, for queue jobs, the verified owning)
account id and builds partition keys from it; items are additionally checked for
``account_id`` before use. No function here ever reads, stores or returns a
credential: adapters are built from the connection's Secrets Manager secret.
"""

from __future__ import annotations

import json
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from activity.service import record_activity
from shared import db
from shared.config import get_settings
from shared.errors import ApiError, conflict, not_found
from shared.logs import get_logger
from shared.timeutil import now, now_iso

from . import credentials
from .common import check_id, new_id
from .keys import (
    ACTIVE_GSI,
    BIND,
    CONN,
    LOOKUP_SK,
    SYNC,
    XRES,
    conn_lookup_pk,
    integ_partition,
    xres_sk,
)
from .providers import registry
from .providers.base import CAP_WEBHOOKS, CredentialsRevoked, ProviderAdapter, ProviderError, RateLimited

logger = get_logger("integrations")

MAX_CONNECTIONS = 50
MAX_BINDINGS_PER_CONNECTION = 50
MAX_LOADED = 5000
SYNC_RUN_TTL_DAYS = 90
MAX_RUN_ERRORS = 20


def table():
    return db.platform_table()


def ttl(days: int) -> int:
    return int(now().timestamp()) + days * 86400


def plain(value: Any) -> Any:
    """DynamoDB Decimal -> int/float, recursively (for JSON responses)."""
    from decimal import Decimal

    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def load_prefix(account_id: str, prefix: str, *, maximum: int = MAX_LOADED, forward: bool = True) -> list[dict]:
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(integ_partition(account_id)) & Key("sk").begins_with(prefix),
        "ScanIndexForward": forward,
    }
    items: list[dict[str, Any]] = []
    while True:
        resp = table().query(**kwargs)
        items.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
        if len(items) >= maximum or "LastEvaluatedKey" not in resp:
            return items[:maximum]
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def get(account_id: str, sk: str, *, consistent: bool = False) -> dict[str, Any] | None:
    item = table().get_item(Key={"pk": integ_partition(account_id), "sk": sk}, ConsistentRead=consistent).get("Item")
    if item and item.get("account_id") == account_id:
        return item
    return None


# ---------------------------------------------------------------- connections


def callback_url(connection_id: str) -> str | None:
    base = get_settings().integration_webhook_base_url
    if not base:
        return None
    return f"{base}/v1/integrations/trello/webhooks/{connection_id}"


def get_connection(account_id: str, connection_id: str, *, consistent: bool = False) -> dict[str, Any]:
    check_id("connection", connection_id, "Integration")
    item = get(account_id, f"{CONN}{connection_id}", consistent=consistent)
    if not item:
        raise not_found("Integration not found.")
    return item


def public_connection(item: dict[str, Any]) -> dict[str, Any]:
    caps = list(item.get("capabilities") or [])
    return plain(
        {
            "connection_id": item["connection_id"],
            "provider": item.get("provider"),
            "name": item.get("name"),
            "status": item.get("status", "active"),
            "external_account": item.get("external_account"),
            "capabilities": caps,
            "write_enabled": bool(item.get("write_enabled")),
            "write_permissions": list(item.get("write_permissions") or []),
            "auto_sync": bool(item.get("auto_sync")),
            "token_expires_at": item.get("token_expires_at"),
            "webhooks_enabled": CAP_WEBHOOKS in caps and bool(item.get("callback_url")),
            "last_sync_at": item.get("last_sync_at"),
            "last_error": item.get("last_error"),
            "created_at": item.get("created_at"),
            "created_by": item.get("created_by"),
            "updated_at": item.get("updated_at"),
            "version": int(item.get("version", 1)),
        }
    )


def lookup(connection_id: str) -> dict[str, Any] | None:
    """Global connection-id -> account mapping (public webhook only)."""
    return table().get_item(Key={"pk": conn_lookup_pk(connection_id), "sk": LOOKUP_SK}).get("Item")


def set_lookup(connection: dict[str, Any]) -> None:
    """Keep the global lookup (and the reconciler's sparse index) in step with the connection."""
    active = connection.get("status") == "active" and bool(connection.get("auto_sync"))
    sets = ["#st = :st", "provider = :p", "account_id = :a"]
    vals: dict[str, Any] = {
        ":st": connection.get("status", "active"),
        ":p": connection.get("provider"),
        ":a": connection["account_id"],
    }
    removes: list[str] = []
    if connection.get("callback_url"):
        sets.append("callback_url = :cb")
        vals[":cb"] = connection["callback_url"]
    if active:
        sets += ["gsi1pk = :g", "gsi1sk = :c"]
        vals[":g"] = ACTIVE_GSI
        vals[":c"] = connection["connection_id"]
    else:
        removes += ["gsi1pk", "gsi1sk"]
    expression = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    table().update_item(
        Key={"pk": conn_lookup_pk(connection["connection_id"]), "sk": LOOKUP_SK},
        UpdateExpression=expression,
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues=vals,
        ConditionExpression="attribute_not_exists(account_id) OR account_id = :a",
    )


def update_connection(account_id: str, connection_id: str, sets: dict[str, Any], removes: tuple[str, ...] = ()) -> None:
    names: dict[str, str] = {}
    vals: dict[str, Any] = {":a": account_id, ":u": now_iso()}
    parts = ["updated_at = :u"]
    for idx, (key, value) in enumerate(sets.items()):
        names[f"#s{idx}"] = key
        vals[f":s{idx}"] = value
        parts.append(f"#s{idx} = :s{idx}")
    expression = "SET " + ", ".join(parts)
    if removes:
        for idx, key in enumerate(removes):
            names[f"#r{idx}"] = key
        expression += " REMOVE " + ", ".join(f"#r{idx}" for idx in range(len(removes)))
    kwargs: dict[str, Any] = {
        "Key": {"pk": integ_partition(account_id), "sk": f"{CONN}{connection_id}"},
        "UpdateExpression": expression,
        "ConditionExpression": "attribute_exists(sk) AND account_id = :a",
        "ExpressionAttributeValues": vals,
    }
    if names:
        kwargs["ExpressionAttributeNames"] = names
    table().update_item(**kwargs)


def error_entry(code: str, message: str) -> dict[str, str]:
    return {"code": code[:64], "message": message[:300], "at": now_iso()}


def mark_revoked(account_id: str, connection: dict[str, Any], *, reason: str = "") -> None:
    """A provider rejected the credentials (401): stop syncing and tell the user."""
    if connection.get("status") in ("revoked", "disconnected"):
        return
    err = error_entry("credentials_revoked", "The provider rejected the stored credentials. Reconnect to resume.")
    update_connection(account_id, connection["connection_id"], {"status": "revoked", "last_error": err})
    set_lookup({**connection, "status": "revoked"})
    record_activity(
        account_id,
        type=f"{_category(connection)}.connection.revoked",
        title=f"Integration '{connection.get('name')}' lost access",
        summary="The provider rejected the stored credentials (revoked or expired). Synchronization has stopped; "
        "rotate the credentials to resume." + (f" ({reason[:100]})" if reason else ""),
        severity="error",
        details={"connection_id": connection["connection_id"], "provider": connection.get("provider")},
        dedupe_key=f"integ-revoked:{connection['connection_id']}:{connection.get('version', 1)}",
    )


def _category(connection: dict[str, Any]) -> str:
    return "trello" if connection.get("provider") == "trello" else "system"


def adapter(account_id: str, connection: dict[str, Any]) -> ProviderAdapter:
    """Build the provider adapter from the connection's secret (never from request data)."""
    if connection.get("provider") in registry.CONNECTABLE:
        try:
            creds = credentials.read(account_id, connection["connection_id"])
        except credentials.CredentialsUnavailable as exc:
            raise ProviderError("The connection's credentials are unavailable.", code="credentials_missing") from exc
        return registry.adapter_for(connection["provider"], account_id, creds)
    return registry.adapter_for(connection.get("provider", ""), account_id)


def require_usable(connection: dict[str, Any]) -> None:
    status = connection.get("status", "active")
    if status == "disconnected":
        raise conflict("This integration is disconnected.", "connection_disconnected")
    if status == "revoked":
        raise conflict("The provider rejected this integration's credentials. Rotate them first.", "connection_revoked")


def provider_call(account_id: str, connection: dict[str, Any], fn, *args, **kwargs):
    """Run an adapter call on behalf of a user request, mapping provider errors to safe API errors."""
    try:
        return fn(*args, **kwargs)
    except RateLimited as exc:
        raise ApiError(
            503,
            "provider_rate_limited",
            "The provider's rate limit was reached. Try again shortly.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except CredentialsRevoked as exc:
        mark_revoked(account_id, connection)
        raise conflict(
            "The provider rejected this integration's credentials. Rotate them to resume.", "connection_revoked"
        ) from exc
    except ProviderError as exc:
        if exc.code == "not_found":
            raise not_found("The external resource was not found.") from exc
        if exc.code == "unsupported":
            raise ApiError(403, "external_write_disabled", "This provider does not support that operation.") from exc
        if exc.code == "credentials_missing":
            raise conflict(
                "The integration's credentials are unavailable. Rotate them.", "credentials_missing"
            ) from exc
        raise ApiError(502, "provider_error", "The provider returned an error. Try again later.") from exc


# ---------------------------------------------------------------- bindings


def get_binding(account_id: str, connection_id: str, binding_id: str, *, consistent: bool = False) -> dict:
    check_id("binding", binding_id, "Binding")
    item = get(account_id, f"{BIND}{connection_id}#{binding_id}", consistent=consistent)
    if not item:
        raise not_found("Binding not found.")
    return item


def bindings(account_id: str, connection_id: str) -> list[dict[str, Any]]:
    return load_prefix(account_id, f"{BIND}{connection_id}#", maximum=MAX_BINDINGS_PER_CONNECTION * 2)


def public_binding(item: dict[str, Any], last_run: dict[str, Any] | None = None) -> dict[str, Any]:
    return plain(
        {
            "binding_id": item["binding_id"],
            "connection_id": item["connection_id"],
            "provider": item.get("provider"),
            "container_id": item["container_id"],
            "container_name": item.get("container_name"),
            "project_id": item["project_id"],
            "list_status_map": dict(item.get("list_status_map") or {}),
            "label_priority_map": dict(item.get("label_priority_map") or {}),
            "label_type_map": dict(item.get("label_type_map") or {}),
            "field_ownership": dict(item.get("field_ownership") or {}),
            "status_sync_policy": item.get("status_sync_policy", "none"),
            "allowed_move_lists": list(item.get("allowed_move_lists") or []),
            "completion_lists": list(item.get("completion_lists") or []),
            "import_comments": bool(item.get("import_comments", True)),
            "import_members": bool(item.get("import_members", True)),
            "webhook_id": item.get("webhook_id"),
            "last_sync": public_run(last_run) if last_run else item.get("last_sync"),
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
            "version": int(item.get("version", 1)),
        }
    )


# ---------------------------------------------------------------- external resources


def get_xres(account_id: str, connection_id: str, kind: str, external_id: str, *, consistent=False) -> dict | None:
    return get(account_id, xres_sk(connection_id, kind, external_id), consistent=consistent)


def xres_for_connection(account_id: str, connection_id: str) -> list[dict[str, Any]]:
    return load_prefix(account_id, f"{XRES}{connection_id}#")


# ---------------------------------------------------------------- sync runs


def public_run(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if not item:
        return None
    return plain(
        {
            "sync_id": item["sync_id"],
            "connection_id": item["connection_id"],
            "binding_id": item.get("binding_id"),
            "type": item.get("type"),
            "status": item.get("status"),
            "counts": {
                k: int(plain((item.get("counts") or {}).get(k, 0)))
                for k in ("created", "updated", "unchanged", "conflicts", "errors")
            },
            "errors": list(item.get("errors") or []),
            "started_at": item.get("started_at"),
            "finished_at": item.get("finished_at"),
        }
    )


def create_run(account_id: str, connection_id: str, binding_id: str | None, sync_type: str, status: str) -> dict:
    sync_id = new_id("sync")
    item = {
        "pk": integ_partition(account_id),
        "sk": f"{SYNC}{sync_id}",
        "account_id": account_id,
        "sync_id": sync_id,
        "connection_id": connection_id,
        "binding_id": binding_id,
        "type": sync_type,
        "status": status,
        "counts": {"created": 0, "updated": 0, "unchanged": 0, "conflicts": 0, "errors": 0},
        "errors": [],
        "started_at": now_iso(),
        "expires_at": ttl(SYNC_RUN_TTL_DAYS),
    }
    table().put_item(Item={k: v for k, v in item.items() if v is not None})
    return item


def finish_run(account_id: str, run: dict[str, Any], status: str, counts: dict, errors: list[dict]) -> dict:
    run = {
        **run,
        "status": status,
        "counts": counts,
        "errors": errors[:MAX_RUN_ERRORS],
        "finished_at": now_iso() if status not in ("queued", "running") else None,
    }
    table().put_item(Item={k: v for k, v in run.items() if v is not None})
    return run


def get_run(account_id: str, sync_id: str) -> dict[str, Any] | None:
    from .common import is_id

    if not is_id("sync", sync_id):
        return None
    return get(account_id, f"{SYNC}{sync_id}")


# ---------------------------------------------------------------- queue


def enqueue(message: dict[str, Any], delay_seconds: int = 0) -> None:
    settings = get_settings()
    if not settings.integration_queue_url:
        raise ApiError(503, "integrations_unavailable", "Integration processing is not configured.")
    body = json.dumps(message, separators=(",", ":"))
    if any(word in body for word in ('"token"', '"api_key"', '"app_secret"')):
        raise ValueError("refusing to enqueue a message with credential fields")
    db.sqs_client().send_message(
        QueueUrl=settings.integration_queue_url,
        MessageBody=body,
        DelaySeconds=max(0, min(900, int(delay_seconds))),
    )


def is_conditional_failure(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") in (
        "ConditionalCheckFailedException",
        "TransactionCanceledException",
    )
