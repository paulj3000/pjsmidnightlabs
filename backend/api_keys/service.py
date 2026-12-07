"""API key management (dashboard side) — create, list, rotate, revoke.

Table ``pml-api-keys``: partition key ``key_id``; GSI ``account-index``
(``account_id`` + ``created_at``) projects everything except ``key_hash``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from api_keys.keys import generate_key
from shared import db
from shared.config import get_settings
from shared.errors import conflict, not_found, validation_error
from shared.ids import KEY_ID_RE
from shared.timeutil import iso, now, now_iso, parse_iso

ACCOUNT_INDEX = "account-index"
MAX_NAME_LENGTH = 100
PUBLIC_FIELDS = (
    "key_id",
    "name",
    "prefix",
    "status",
    "created_at",
    "last_used_at",
    "expires_at",
    "revoked_at",
    "rotated_from",
    "rotated_to",
    "project_id",
)


def effective_status(item: dict[str, Any], at=None) -> str:
    if item.get("status") == "revoked":
        return "revoked"
    expires = item.get("expires_at")
    if expires:
        try:
            if parse_iso(expires) <= (at or now()):
                return "expired"
        except ValueError:
            return "expired"
    return "active"


def public_key(item: dict[str, Any]) -> dict[str, Any]:
    out = {field: item.get(field) for field in PUBLIC_FIELDS}
    out["status"] = effective_status(item)
    return out


def _validate_name(value: Any, issues: list) -> str | None:
    if not isinstance(value, str) or not value.strip():
        issues.append({"field": "name", "issue": "required non-empty string"})
        return None
    name = value.strip()
    if len(name) > MAX_NAME_LENGTH:
        issues.append({"field": "name", "issue": f"must be at most {MAX_NAME_LENGTH} characters"})
        return None
    if any(ord(ch) < 32 for ch in name):
        issues.append({"field": "name", "issue": "must not contain control characters"})
        return None
    return name


def _validate_expiry(value: Any, issues: list) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        issues.append({"field": "expires_at", "issue": "must be an ISO-8601 timestamp"})
        return None
    try:
        when = parse_iso(value)
    except ValueError:
        issues.append({"field": "expires_at", "issue": "must be an ISO-8601 timestamp"})
        return None
    if when <= now() + timedelta(minutes=5):
        issues.append({"field": "expires_at", "issue": "must be at least 5 minutes in the future"})
        return None
    if when > now() + timedelta(days=3650):
        issues.append({"field": "expires_at", "issue": "must be within 10 years"})
        return None
    return iso(when)


def list_keys(account_id: str) -> list[dict[str, Any]]:
    table = db.api_keys_table()
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "IndexName": ACCOUNT_INDEX,
        "KeyConditionExpression": Key("account_id").eq(account_id),
        "ScanIndexForward": False,
    }
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp or len(items) >= 1000:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    # Defence in depth: never return a key that is not owned by the caller.
    owned = [item for item in items if item.get("account_id") == account_id]
    _attach_scopes(owned)
    return [public_key(item) for item in owned]


def _attach_scopes(items: list[dict[str, Any]]) -> None:
    """``project_id`` (v0.2) is not projected into the listing index; read it from the base table."""
    if not items:
        return
    table_name = get_settings().api_keys_table
    scopes: dict[str, str] = {}
    for start in range(0, len(items), 100):
        keys = [{"key_id": {"S": i["key_id"]}} for i in items[start : start + 100]]
        request = {table_name: {"Keys": keys, "ProjectionExpression": "key_id, project_id"}}
        for _ in range(5):
            resp = db.dynamodb_client().batch_get_item(RequestItems=request)
            for row in resp.get("Responses", {}).get(table_name, []):
                if "project_id" in row:
                    scopes[row["key_id"]["S"]] = row["project_id"]["S"]
            request = resp.get("UnprocessedKeys") or {}
            if not request:
                break
    for item in items:
        if item["key_id"] in scopes:
            item["project_id"] = scopes[item["key_id"]]


def _new_item(account_id: str, name: str, expires_at: str | None, created_by: str, **extra) -> tuple[dict, str]:
    generated = generate_key()
    item = {
        "key_id": generated.key_id,
        "account_id": account_id,
        "name": name,
        "key_hash": generated.key_hash,
        "prefix": generated.display_prefix,
        "status": "active",
        "created_at": now_iso(),
        "created_by": created_by,
    }
    if expires_at:
        item["expires_at"] = expires_at
    item.update({k: v for k, v in extra.items() if v is not None})
    return item, generated.plaintext


def create_key(account_id: str, payload: Any, created_by: str, max_keys: int) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    issues: list[dict[str, str]] = []
    for field in sorted(set(payload) - {"name", "expires_at", "project_id"}):
        issues.append({"field": field[:64], "issue": "unknown field"})
    name = _validate_name(payload.get("name"), issues)
    expires_at = _validate_expiry(payload.get("expires_at"), issues)
    project_id = payload.get("project_id") or None
    if project_id is not None:
        from projects.service import project_exists

        if not isinstance(project_id, str) or not project_exists(account_id, project_id):
            issues.append({"field": "project_id", "issue": "must be one of your projects"})
    if issues:
        raise validation_error(issues)

    active = [k for k in list_keys(account_id) if k["status"] == "active"]
    if len(active) >= max_keys:
        raise conflict(f"Active API key limit reached ({max_keys}). Revoke an unused key first.", "key_limit")

    item, plaintext = _new_item(account_id, name, expires_at, created_by, project_id=project_id)
    db.api_keys_table().put_item(Item=item, ConditionExpression="attribute_not_exists(key_id)")
    result = public_key(item)
    result["api_key"] = plaintext  # shown exactly once
    return result


def _get_owned(account_id: str, key_id: str) -> dict[str, Any]:
    if not KEY_ID_RE.match(key_id or ""):
        raise not_found("API key not found.")
    item = db.api_keys_table().get_item(Key={"key_id": key_id}, ConsistentRead=True).get("Item")
    if not item or item.get("account_id") != account_id:
        # Same response whether the key does not exist or belongs to another account.
        raise not_found("API key not found.")
    return item


def revoke_key(account_id: str, key_id: str, revoked_by: str) -> dict[str, Any]:
    item = _get_owned(account_id, key_id)
    if item.get("status") == "revoked":
        return public_key(item)
    resp = db.api_keys_table().update_item(
        Key={"key_id": key_id},
        UpdateExpression="SET #s = :revoked, revoked_at = :at, revoked_by = :by",
        ConditionExpression="account_id = :acct",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":revoked": "revoked", ":at": now_iso(), ":by": revoked_by, ":acct": account_id},
        ReturnValues="ALL_NEW",
    )
    return public_key(resp["Attributes"])


def rotate_key(account_id: str, key_id: str, payload: Any, rotated_by: str) -> dict[str, Any]:
    """Issue a replacement key and retire the old one.

    By default the old key is revoked immediately. ``grace_period_minutes``
    (max 10080 = 7 days) instead lets it keep working until the grace period
    ends so that deployments can be updated without downtime.
    """
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    issues: list[dict[str, str]] = []
    for field in sorted(set(payload) - {"grace_period_minutes", "name", "expires_at"}):
        issues.append({"field": field[:64], "issue": "unknown field"})
    grace = payload.get("grace_period_minutes", 0)
    if not isinstance(grace, int) or isinstance(grace, bool) or not 0 <= grace <= 10080:
        issues.append({"field": "grace_period_minutes", "issue": "must be an integer 0-10080"})
    name = _validate_name(payload["name"], issues) if "name" in payload else None
    expires_at = _validate_expiry(payload.get("expires_at"), issues)
    if issues:
        raise validation_error(issues)

    old = _get_owned(account_id, key_id)
    if effective_status(old) != "active":
        raise conflict("Only active keys can be rotated.", "key_not_active")

    new_item, plaintext = _new_item(
        account_id,
        name or old["name"],
        expires_at if "expires_at" in payload else old.get("expires_at"),
        rotated_by,
        rotated_from=key_id,
        project_id=old.get("project_id"),
    )
    at = now_iso()
    settings = get_settings()
    from accounts.service import _to_attr

    if grace:
        old_update = {
            "UpdateExpression": "SET rotated_to = :new, expires_at = :exp, rotated_at = :at",
            "ExpressionAttributeValues": {
                ":new": {"S": new_item["key_id"]},
                ":exp": {"S": iso(now() + timedelta(minutes=grace))},
                ":at": {"S": at},
                ":acct": {"S": account_id},
                ":active": {"S": "active"},
            },
        }
    else:
        old_update = {
            "UpdateExpression": "SET rotated_to = :new, #s = :revoked, revoked_at = :at, rotated_at = :at",
            "ExpressionAttributeValues": {
                ":new": {"S": new_item["key_id"]},
                ":revoked": {"S": "revoked"},
                ":at": {"S": at},
                ":acct": {"S": account_id},
                ":active": {"S": "active"},
            },
        }
    names = {"#s": "status"}
    try:
        db.dynamodb_client().transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": settings.api_keys_table,
                        "Item": _to_attr(new_item),
                        "ConditionExpression": "attribute_not_exists(key_id)",
                    }
                },
                {
                    "Update": {
                        "TableName": settings.api_keys_table,
                        "Key": {"key_id": {"S": key_id}},
                        "ConditionExpression": "account_id = :acct AND #s = :active",
                        "ExpressionAttributeNames": names,
                        **old_update,
                    }
                },
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise conflict("The key changed during rotation. Refresh and try again.", "rotation_conflict") from exc
        raise
    result = public_key(new_item)
    result["api_key"] = plaintext
    result["previous_key"] = public_key(db.api_keys_table().get_item(Key={"key_id": key_id}).get("Item") or old)
    return result
