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
* **Agent context (v0.2)** – host, AI, assignment, git and execution fields
  carry their own ordering marker (``context_message_id``); heartbeats update
  ``last_heartbeat_at`` (``heartbeat_message_id``) without adding a message.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from shared import db
from shared.agent_status import normalize_status
from shared.config import Settings
from shared.ids import agent_id_for
from shared.report_context import validate_report_context
from shared.timeutil import now_iso, parse_iso
from shared.validation import EVENTS, MAX_STATUS_LENGTH, extract_scalar, validate_context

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
    previous: dict[str, Any] | None = None  # agent attributes before this update (when it applied)
    status_changed: bool = False
    agent_status: str | None = None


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
    item["agent_status"] = normalize_status(item["status"])
    ctx = env.get("context") or {}
    if ctx.get("project_id"):
        item["project_id"] = ctx["project_id"]
    git = ctx.get("git") or {}
    for key in ("repository", "branch", "commit_sha", "pull_request"):
        if git.get(key) is not None:
            item[f"git_{key}"] = git[key]
    if ctx.get("session_id"):
        item["session_id"] = ctx["session_id"]
    report_context = env.get("report_context") or {}
    if report_context:
        # v0.5.1 structured context (labels only, never used for authorization), stored as one JSON attribute.
        item["report_context_json"] = json.dumps(report_context, separators=(",", ":"), ensure_ascii=False)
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
    if env.get("event", "message") not in EVENTS:
        raise PermanentError("invalid event")
    context = env.get("context")
    if context is not None:
        if not isinstance(context, dict):
            raise PermanentError("invalid context")
        issues: list[dict[str, str]] = []
        normalized = validate_context(context, issues)
        if issues or set(context) - set(normalized):
            raise PermanentError("invalid context")
        env["context"] = normalized
    report_context = env.get("report_context")
    if report_context is not None:
        # Re-validated defensively; an invalid structured context is dropped rather than losing the message.
        rc_issues: list[dict[str, str]] = []
        normalized_rc = validate_report_context(report_context, rc_issues)
        if rc_issues or not normalized_rc:
            env.pop("report_context", None)
        else:
            env["report_context"] = normalized_rc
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

    latest_updated, previous = _apply_latest(item, settings)
    status_changed = bool(
        latest_updated
        and item.get("agent_status")
        and previous is not None
        and previous.get("agent_status") != item["agent_status"]
    )
    _apply_context(item, env.get("context") or {}, env.get("report_context") or {})
    return StoreResult(
        message_id, agent_id, duplicate, new_agent, latest_updated, previous, status_changed, item.get("agent_status")
    )


def _new_agent_transaction(item: dict[str, Any], settings: Settings, max_agents: int) -> bool:
    """Register an agent first seen through a heartbeat. Returns True when it was created."""
    account_id, agent_id = item["account_id"], item["agent_id"]
    try:
        _transact(
            [
                {
                    "Update": {
                        "TableName": settings.agents_table,
                        "Key": {"account_id": {"S": account_id}, "agent_id": {"S": agent_id}},
                        "UpdateExpression": "SET agent_name = :name, created_at = :now, updated_at = :now, "
                        "message_count = :zero",
                        "ConditionExpression": "attribute_not_exists(agent_id)",
                        "ExpressionAttributeValues": _values(
                            {":name": item["agent_name"], ":now": item["processed_at"], ":zero": 0}
                        ),
                    }
                },
                {
                    "Update": {
                        "TableName": settings.accounts_table,
                        "Key": {"pk": {"S": f"ACCOUNT#{account_id}"}},
                        "UpdateExpression": "ADD agent_count :one",
                        "ConditionExpression": "attribute_exists(pk) AND "
                        "(attribute_not_exists(agent_count) OR agent_count < :max)",
                        "ExpressionAttributeValues": _values({":one": 1, ":max": max_agents}),
                    }
                },
            ]
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise TransientError(exc.response.get("Error", {}).get("Code", "ClientError")) from exc
        codes = _cancellation_codes(exc)
        if codes and codes[0] == "ConditionalCheckFailed":
            return False  # already exists
        if len(codes) > 1 and codes[1] == "ConditionalCheckFailed":
            raise PermanentError("agent limit reached for account or account missing") from exc
        raise TransientError("transaction conflict") from exc


def store_heartbeat(env: dict[str, Any], settings: Settings, max_agents: int) -> StoreResult:
    """A heartbeat updates connectivity (and optional status/context) but adds no message to the history."""
    item = build_message_item(env, settings)
    table = db.agents_table()
    key = {"account_id": item["account_id"], "agent_id": item["agent_id"]}
    exists = "Item" in table.get_item(Key=key, ProjectionExpression="agent_id", ConsistentRead=True)
    new_agent = False if exists else _new_agent_transaction(item, settings, max_agents)
    previous: dict[str, Any] | None = None
    applied = False
    try:
        resp = table.update_item(
            Key=key,
            UpdateExpression="SET last_heartbeat_at = :ts, heartbeat_message_id = :mid, agent_name = :name",
            ConditionExpression="attribute_exists(agent_id) AND "
            "(attribute_not_exists(heartbeat_message_id) OR heartbeat_message_id < :mid)",
            ExpressionAttributeValues={
                ":ts": item["received_at"],
                ":mid": item["message_id"],
                ":name": item["agent_name"],
            },
            ReturnValues="ALL_OLD",
        )
        previous = resp.get("Attributes") or {}
        applied = True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise TransientError("heartbeat update failed") from exc
    status_changed = False
    if item.get("status") is not None:
        old = _apply_status(table, key, item)
        status_changed = old is not None and old.get("agent_status") != item.get("agent_status")
    _apply_context(item, env.get("context") or {}, env.get("report_context") or {})
    return StoreResult(item["message_id"], item["agent_id"], not applied, new_agent, applied, previous, status_changed)


def _apply_status(table, key: dict[str, Any], item: dict[str, Any]) -> dict[str, Any] | None:
    """Ordered status update; returns the previous attributes when it applied."""
    values: dict[str, Any] = {":mid": item["message_id"], ":status": item["status"]}
    sets = ["status_message_id = :mid", "latest_status = :status"]
    if item.get("agent_status"):
        sets.append("agent_status = :canon")
        values[":canon"] = item["agent_status"]
    try:
        resp = table.update_item(
            Key=key,
            UpdateExpression="SET " + ", ".join(sets),
            ConditionExpression="attribute_exists(agent_id) AND "
            "(attribute_not_exists(status_message_id) OR status_message_id < :mid)",
            ExpressionAttributeValues=values,
            ReturnValues="ALL_OLD",
        )
        return resp.get("Attributes") or {}
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise TransientError("status update failed") from exc


_CONTEXT_UNITS: dict[str, tuple[str, ...]] = {
    "host": ("hostname", "os"),
    "ai": ("provider", "model"),
    "git": ("repository", "branch", "commit_sha", "pull_request", "issue"),
    "execution": ("started_at", "completed_at"),
}
_UNIT_PREFIX = {"host": "", "ai": "ai_", "git": "git_", "execution": "execution_"}


def _apply_context(item: dict[str, Any], ctx: dict[str, Any], report_context: dict[str, Any] | None = None) -> bool:
    """Store optional agent context on the agent record, newest report wins.

    Grouped objects (``host``, ``ai``, ``git``, ``execution``) are replaced as a
    unit so a report about a new branch never leaves a stale pull request number.
    The v0.5.1 structured ``report_context`` is stored as one JSON attribute (replaced as a unit).
    """
    if not ctx and not report_context:
        return False
    sets: list[str] = ["context_message_id = :mid", "context_updated_at = :ts"]
    removes: list[str] = []
    values: dict[str, Any] = {":mid": item["message_id"], ":ts": item["received_at"]}
    for name in ("project_id", "assignment", "session_id"):
        if ctx.get(name) is not None:
            sets.append(f"{name} = :{name}")
            values[f":{name}"] = ctx[name]
    for unit, fields in _CONTEXT_UNITS.items():
        if unit not in ctx:
            continue
        for field in fields:
            attr = f"{_UNIT_PREFIX[unit]}{field}"
            if ctx[unit].get(field) is not None:
                sets.append(f"{attr} = :{attr}")
                values[f":{attr}"] = ctx[unit][field]
            else:
                removes.append(attr)
    if ctx.get("metadata") is not None:
        sets.append("metadata_json = :meta")
        values[":meta"] = json.dumps(ctx["metadata"], separators=(",", ":"), ensure_ascii=False)
    if report_context:
        sets.append("report_context_json = :rctx")
        values[":rctx"] = json.dumps(report_context, separators=(",", ":"), ensure_ascii=False)
    expression = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    return _conditional(
        db.agents_table(),
        {"account_id": item["account_id"], "agent_id": item["agent_id"]},
        expression,
        "attribute_exists(agent_id) AND (attribute_not_exists(context_message_id) OR context_message_id < :mid)",
        values,
    )


def _apply_latest(item: dict[str, Any], settings: Settings) -> tuple[bool, dict[str, Any] | None]:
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
        for field, attr in (
            ("status", "latest_status"),
            ("project", "latest_project"),
            ("agent_status", "agent_status"),
        ):
            if item.get(field) is not None:
                sets.append(f"{attr} = :{field}")
                values[f":{field}"] = item[field]
    expression = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    try:
        resp = table.update_item(
            Key=key,
            UpdateExpression=expression,
            ConditionExpression="attribute_exists(agent_id) AND "
            "(attribute_not_exists(latest_message_id) OR latest_message_id < :mid)",
            ExpressionAttributeValues=values,
            ReturnValues="ALL_OLD",
        )
        return True, resp.get("Attributes") or {}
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
        for field, attr in (
            ("status", "latest_status"),
            ("project", "latest_project"),
            ("agent_status", "agent_status"),
        ):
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
    return False, None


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
