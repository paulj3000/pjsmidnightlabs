"""Account provisioning and management.

Item types stored in the ``pml-accounts`` table (partition key ``pk``):

* ``ACCOUNT#<account_id>`` – the account record.
* ``USER#<cognito_sub>``   – maps a Cognito user to their account (uniqueness guard).
* ``USAGE#<account_id>#<YYYY-MM-DD>`` – daily usage counters (TTL).
* ``RATE#<account_id>#<epoch-minute>`` – per-minute rate counter (TTL).
* ``IDEMP#<account_id>#<hash>`` – idempotency records for report retries (TTL).
"""

from __future__ import annotations

import re
from typing import Any

from botocore.exceptions import ClientError

from shared import db
from shared.config import Settings, get_settings
from shared.errors import not_found, validation_error
from shared.ids import new_account_id
from shared.timeutil import now_iso

DEFAULT_PREFERENCES = {
    "freshness_minutes": 15,
    "timezone": "local",
    "date_format": "locale",
    "heartbeat_warning_minutes": 5,
    "heartbeat_offline_minutes": 15,
}
PREFERENCE_RULES = {
    "freshness_minutes": (int, 1, 10080),
    "heartbeat_warning_minutes": (int, 1, 1440),
    "heartbeat_offline_minutes": (int, 1, 10080),
    "timezone": (str, 1, 64),
    "date_format": (str, 1, 16),
}
TIMEZONE_RE = re.compile(r"^(local|UTC|[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+){0,2})$")


def account_pk(account_id: str) -> str:
    return f"ACCOUNT#{account_id}"


def user_pk(sub: str) -> str:
    return f"USER#{sub}"


def effective_limits(account: dict[str, Any], settings: Settings | None = None) -> dict[str, int]:
    settings = settings or get_settings()
    overrides = account.get("usage_limits") or {}

    def pick(name: str, default: int) -> int:
        value = overrides.get(name)
        try:
            return int(value) if value is not None else default
        except (TypeError, ValueError):
            return default

    return {
        "rate_limit_per_minute": pick("rate_limit_per_minute", settings.default_rate_limit_per_minute),
        "daily_message_quota": pick("daily_message_quota", settings.default_daily_message_quota),
        "max_agents": pick("max_agents", settings.default_max_agents),
        "max_api_keys": pick("max_api_keys", settings.default_max_api_keys),
    }


def get_account(account_id: str, consistent: bool = False) -> dict[str, Any] | None:
    resp = db.accounts_table().get_item(Key={"pk": account_pk(account_id)}, ConsistentRead=consistent)
    return resp.get("Item")


def find_account_id_for_user(sub: str) -> str | None:
    resp = db.accounts_table().get_item(Key={"pk": user_pk(sub)}, ConsistentRead=True)
    item = resp.get("Item")
    return item.get("account_id") if item else None


def provision_account(sub: str, email: str | None = None, display_name: str | None = None) -> dict[str, Any]:
    """Create the private account for a Cognito user. Safe to call repeatedly or concurrently."""
    existing_id = find_account_id_for_user(sub)
    if existing_id:
        account = get_account(existing_id, consistent=True)
        if account:
            return account

    account_id = new_account_id()
    created = now_iso()
    account = {
        "pk": account_pk(account_id),
        "item_type": "account",
        "account_id": account_id,
        "cognito_sub": sub,
        "display_name": (display_name or (email.split("@")[0] if email else "My account"))[:100],
        "status": "active",
        "created_at": created,
        "updated_at": created,
        "preferences": dict(DEFAULT_PREFERENCES),
        "agent_count": 0,
    }
    if email:
        account["email"] = email[:254]
    client = db.dynamodb_client()
    settings = get_settings()
    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": settings.accounts_table,
                        "Item": {
                            "pk": {"S": user_pk(sub)},
                            "item_type": {"S": "user"},
                            "account_id": {"S": account_id},
                            "created_at": {"S": created},
                        },
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                },
                {
                    "Put": {
                        "TableName": settings.accounts_table,
                        "Item": _to_attr(account),
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                },
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        # Another invocation provisioned this user concurrently: return the winner.
        winner = find_account_id_for_user(sub)
        if winner:
            account_item = get_account(winner, consistent=True)
            if account_item:
                return account_item
        raise
    return account


def _to_attr(item: dict[str, Any]) -> dict[str, Any]:
    from boto3.dynamodb.types import TypeSerializer

    serializer = TypeSerializer()
    return {k: serializer.serialize(v) for k, v in item.items()}


def public_account(account: dict[str, Any], email_fallback: str | None = None) -> dict[str, Any]:
    prefs = dict(DEFAULT_PREFERENCES)
    prefs.update(account.get("preferences") or {})
    return {
        "account_id": account["account_id"],
        "display_name": account.get("display_name"),
        "email": account.get("email") or email_fallback,
        "status": account.get("status", "active"),
        "created_at": account.get("created_at"),
        "updated_at": account.get("updated_at"),
        "preferences": prefs,
        "usage_limits": effective_limits(account),
        "agent_count": account.get("agent_count", 0),
    }


def _check_heartbeat_order(account_id: str, prefs: dict[str, Any], issues: list[dict[str, str]]) -> None:
    """The offline threshold must not be below the delayed threshold (same rule as project settings)."""
    keys = ("heartbeat_warning_minutes", "heartbeat_offline_minutes")
    if not any(k in prefs for k in keys) or any(i["field"] in {f"preferences.{k}" for k in keys} for i in issues):
        return
    current: dict[str, Any] = {}
    if not all(k in prefs for k in keys):
        item = db.accounts_table().get_item(Key={"pk": account_pk(account_id)}).get("Item") or {}
        current = item.get("preferences") or {}
    merged = {k: int(prefs.get(k, current.get(k, DEFAULT_PREFERENCES[k]))) for k in keys}
    if merged["heartbeat_offline_minutes"] < merged["heartbeat_warning_minutes"]:
        issues.append(
            {"field": "preferences.heartbeat_offline_minutes", "issue": "must be >= heartbeat_warning_minutes"}
        )


def update_account(account_id: str, payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    issues: list[dict[str, str]] = []
    allowed = {"display_name", "preferences"}
    for field in sorted(set(payload) - allowed):
        issues.append({"field": field[:64], "issue": "field cannot be updated"})

    sets: list[str] = ["updated_at = :updated"]
    values: dict[str, Any] = {":updated": now_iso()}
    names: dict[str, str] = {}

    if "display_name" in payload:
        name = payload["display_name"]
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            issues.append({"field": "display_name", "issue": "must be 1-100 characters"})
        else:
            sets.append("display_name = :name")
            values[":name"] = name.strip()

    if "preferences" in payload:
        prefs = payload["preferences"]
        if not isinstance(prefs, dict):
            issues.append({"field": "preferences", "issue": "must be an object"})
        else:
            for idx, (key, value) in enumerate(prefs.items()):
                rule = PREFERENCE_RULES.get(key)
                if rule is None:
                    issues.append({"field": f"preferences.{str(key)[:32]}", "issue": "unknown preference"})
                    continue
                kind, lo, hi = rule
                if kind is int:
                    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
                        issues.append({"field": f"preferences.{key}", "issue": f"must be an integer {lo}-{hi}"})
                        continue
                else:
                    if not isinstance(value, str) or not lo <= len(value) <= hi:
                        issues.append({"field": f"preferences.{key}", "issue": f"must be {lo}-{hi} characters"})
                        continue
                    if key == "timezone" and not TIMEZONE_RE.match(value):
                        issues.append({"field": "preferences.timezone", "issue": "must be an IANA time zone"})
                        continue
                    if key == "date_format" and value not in {"locale", "iso"}:
                        issues.append({"field": "preferences.date_format", "issue": "must be 'locale' or 'iso'"})
                        continue
                names[f"#p{idx}"] = key
                sets.append(f"preferences.#p{idx} = :p{idx}")
                values[f":p{idx}"] = value
            _check_heartbeat_order(account_id, prefs, issues)

    if issues:
        raise validation_error(issues)

    try:
        resp = db.accounts_table().update_item(
            Key={"pk": account_pk(account_id)},
            UpdateExpression="SET " + ", ".join(sets),
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeValues=values,
            **({"ExpressionAttributeNames": names} if names else {}),
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise not_found("Account not found.") from exc
        raise
    return resp["Attributes"]
