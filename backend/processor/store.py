"""Idempotent, order-tolerant persistence of report messages.

Guarantees (see ADR-0008):

* **Duplicate deliveries** – the message item is written with
  ``attribute_not_exists`` in the same transaction that increments the agent's
  ``message_count``, so a redelivered message can never be stored twice or
  inflate counts.
* **Out-of-order delivery** – "latest" agent fields are only replaced when the
  incoming message ID (a time-ordered ULID) is greater than the stored
  ``latest_message_id``; ``first_reported_at`` is only lowered by older
  messages. Status/project keep their own ordering marker so a newer
  status-less message does not erase the most recently reported status.
* **Agent discovery** – unknown agents are created automatically inside the
  same transaction, guarded by the account's ``max_agents`` limit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from shared import db
from shared.config import Settings
from shared.ids import agent_id_for
from shared.timeutil import now_iso, parse_iso
from shared.validation import MAX_STATUS_LENGTH, extract_scalar

_ser = TypeSerializer()


class PermanentError(Exception):
    """The message can never be stored (it will be dead-lettered, not retried)."""


class TransientError(Exception):
    """A retryable failure (the SQS message will be redelivered)."""


@dataclass
class StoreResult:
    message_id: str
    agent_id: str
    duplicate: bool
    new_agent: bool
    latest_updated: bool


def _attrs(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in item.items() if v is not None}


def _values(values: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in values.items()}


def _cancellation_codes(exc: ClientError) -> list[str]:
    reasons = exc.response.get("CancellationReasons") or []
    codes = [r.get("Code", "None") for r in reasons]
    if not codes:
        # Some SDK/emulator versions only include reasons in the message text.
        message = exc.response.get("Error", {}).get("Message", "")
        if "[" in message:
            inner = message[message.find("[") + 1 : message.rfind("]")]
            codes = [part.strip() for part in inner.split(",")]
    return codes


def build_message_item(env: dict[str, Any], settings: Settings) -> dict[str, Any]:
    data = env.get("data")
    account_id = env["account_id"]
    agent_id = agent_id_for(env["agent"])
    item: dict[str, Any] = {
        "account_id": account_id,
        "message_id": env["message_id"],
        "agent_id": agent_id,
        "agent_key": f"{account_id}#{agent_id}",
        "agent_name": env["agent"],
        "api_key_id": env.get("api_key_id"),
        "received_at": env["received_at"],
        "processed_at": now_iso(),
        "message": env["message"],
        "message_lc": env["message"].lower(),
        "source": env.get("source", "api"),
    }
    if data:
        item["data_json"] = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        item["project"] = extract_scalar(data, "project")
    # A top-level status (protocol field) wins; data.status is the older convention.
    item["status"] = env.get("status") or extract_scalar(data, "status")
    if env.get("legacy_s3_key"):
        item["legacy_s3_key"] = env["legacy_s3_key"]
    if settings.message_retention_days > 0:
        received = parse_iso(env["received_at"])
        item["expires_at"] = int(received.timestamp()) + settings.message_retention_days * 86400
    return item


def validate_envelope(env: Any, settings: Settings) -> dict[str, Any]:
    from shared.ids import ACCOUNT_ID_RE, KEY_ID_RE, is_ulid

    if not isinstance(env, dict):
        raise PermanentError("envelope is not an object")
    if env.get("schema_version") != 1:
        raise PermanentError("unsupported schema_version")
    if not is_ulid(env.get("message_id")):
        raise PermanentError("invalid message_id")
    if not isinstance(env.get("account_id"), str) or not ACCOUNT_ID_RE.match(env["account_id"]):
        raise PermanentError("invalid account_id")
    source = env.get("source", "api")
    if source == "api":
        if not isinstance(env.get("api_key_id"), str) or not KEY_ID_RE.match(env["api_key_id"]):
            raise PermanentError("invalid api_key_id")
    elif source != "legacy-s3":
        raise PermanentError("invalid source")
    try:
        parse_iso(env.get("received_at"))
    except (ValueError, TypeError) as exc:
        raise PermanentError("invalid received_at") from exc
    agent = env.get("agent")
    if not isinstance(agent, str) or not agent or len(agent) > settings.max_agent_name_length:
        raise PermanentError("invalid agent")
    message = env.get("message")
    if not isinstance(message, str) or not message or len(message) > settings.max_message_length:
        raise PermanentError("invalid message")
    if env.get("data") is not None and not isinstance(env["data"], dict):
        raise PermanentError("invalid data")
    status = env.get("status")
    if status is not None and (not isinstance(status, str) or not status or len(status) > MAX_STATUS_LENGTH):
        raise PermanentError("invalid status")
    return env


def _transact(items: list[dict[str, Any]]) -> None:
    db.dynamodb_client().transact_write_items(TransactItems=items)


def store_message(env: dict[str, Any], settings: Settings, max_agents: int) -> StoreResult:
    item = build_message_item(env, settings)
    account_id = item["account_id"]
    agent_id = item["agent_id"]
    message_id = item["message_id"]
    received_at = item["received_at"]

    put_message = {
        "Put": {
            "TableName": settings.messages_table,
            "Item": _attrs(item),
            "ConditionExpression": "attribute_not_exists(message_id)",
        }
    }
    agent_key = {"account_id": {"S": account_id}, "agent_id": {"S": agent_id}}
    existing_agent_update = {
        "Update": {
            "TableName": settings.agents_table,
            "Key": agent_key,
            "UpdateExpression": "ADD message_count :one SET updated_at = :now",
            "ConditionExpression": "attribute_exists(agent_id)",
            "ExpressionAttributeValues": _values({":one": 1, ":now": item["processed_at"]}),
        }
    }
    new_agent_values = {
        ":one": 1,
        ":now": item["processed_at"],
        ":name": item["agent_name"],
        ":ts": received_at,
        ":mid": message_id,
    }
    new_agent_update = {
        "Update": {
            "TableName": settings.agents_table,
            "Key": agent_key,
            "UpdateExpression": "ADD message_count :one SET agent_name = :name, created_at = :now, "
            "updated_at = :now, first_reported_at = :ts, first_message_id = :mid",
            "ConditionExpression": "attribute_not_exists(agent_id)",
            "ExpressionAttributeValues": _values(new_agent_values),
        }
    }
    account_agent_count = {
        "Update": {
            "TableName": settings.accounts_table,
            "Key": {"pk": {"S": f"ACCOUNT#{account_id}"}},
            "UpdateExpression": "ADD agent_count :one",
            "ConditionExpression": "attribute_exists(pk) AND (attribute_not_exists(agent_count) OR agent_count < :max)",
            "ExpressionAttributeValues": _values({":one": 1, ":max": max_agents}),
        }
    }

    duplicate = False
    new_agent = False
    for _attempt in range(3):
        try:
            _transact([put_message, existing_agent_update])
            break
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise TransientError(exc.response.get("Error", {}).get("Code", "ClientError")) from exc
            codes = _cancellation_codes(exc)
            if codes and codes[0] == "ConditionalCheckFailed":
                duplicate = True
                break
            if len(codes) < 2 or codes[1] != "ConditionalCheckFailed":
                raise TransientError("transaction conflict") from exc
        # The agent does not exist yet: discover it.
        try:
            _transact([put_message, new_agent_update, account_agent_count])
            new_agent = True
            break
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise TransientError(exc.response.get("Error", {}).get("Code", "ClientError")) from exc
            codes = _cancellation_codes(exc)
            if codes and codes[0] == "ConditionalCheckFailed":
                duplicate = True
                break
            if len(codes) > 1 and codes[1] == "ConditionalCheckFailed":
                continue  # created concurrently by another message — retry as existing agent
            if len(codes) > 2 and codes[2] == "ConditionalCheckFailed":
                raise PermanentError("agent limit reached for account or account missing") from exc
            raise TransientError("transaction conflict") from exc
    else:
        raise TransientError("could not resolve agent after retries")

    latest_updated = _apply_latest(item, settings)
    return StoreResult(message_id, agent_id, duplicate, new_agent, latest_updated)


def _apply_latest(item: dict[str, Any], settings: Settings) -> bool:
    """Apply "latest" fields only if this message is newer than what is stored. Idempotent."""
    table = db.agents_table()
    key = {"account_id": item["account_id"], "agent_id": item["agent_id"]}
    mid = item["message_id"]
    has_status = item.get("status") is not None or item.get("project") is not None
    values: dict[str, Any] = {
        ":mid": mid,
        ":ts": item["received_at"],
        ":msg": item["message"],
        ":name": item["agent_name"],
    }
    sets = [
        "latest_message_id = :mid",
        "last_reported_at = :ts",
        "latest_message = :msg",
        "agent_name = :name",
    ]
    removes: list[str] = []
    if item.get("data_json"):
        sets.append("latest_data_json = :data")
        values[":data"] = item["data_json"]
    else:
        removes.append("latest_data_json")
    if has_status:
        sets.append("status_message_id = :mid")
        for field, attr in (("status", "latest_status"), ("project", "latest_project")):
            if item.get(field) is not None:
                sets.append(f"{attr} = :{field}")
                values[f":{field}"] = item[field]
    expression = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    try:
        table.update_item(
            Key=key,
            UpdateExpression=expression,
            ConditionExpression="attribute_exists(agent_id) AND "
            "(attribute_not_exists(latest_message_id) OR latest_message_id < :mid)",
            ExpressionAttributeValues=values,
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise TransientError("latest update failed") from exc

    # Older (out-of-order) message: it may still be the earliest report or carry a newer status.
    _conditional(
        table,
        key,
        "SET first_reported_at = :ts, first_message_id = :mid",
        "attribute_exists(agent_id) AND (attribute_not_exists(first_message_id) OR first_message_id > :mid)",
        {":ts": item["received_at"], ":mid": mid},
    )
    if has_status:
        status_sets = ["status_message_id = :mid"]
        status_values: dict[str, Any] = {":mid": mid}
        for field, attr in (("status", "latest_status"), ("project", "latest_project")):
            if item.get(field) is not None:
                status_sets.append(f"{attr} = :{field}")
                status_values[f":{field}"] = item[field]
        _conditional(
            table,
            key,
            "SET " + ", ".join(status_sets),
            "attribute_exists(agent_id) AND (attribute_not_exists(status_message_id) OR status_message_id < :mid)",
            status_values,
        )
    return False


def _conditional(table, key, update: str, condition: str, values: dict[str, Any]) -> bool:
    try:
        table.update_item(
            Key=key, UpdateExpression=update, ConditionExpression=condition, ExpressionAttributeValues=values
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise TransientError("conditional update failed") from exc
