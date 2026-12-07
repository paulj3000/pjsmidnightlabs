"""API key authenticator for the reporting endpoint.

Runs in-process inside the ingestion Lambda *before* anything is admitted to
SQS (see ADR-0005). Keys are looked up by their public key id with a strongly
consistent read, so revocation takes effect for the very next request.
API keys are ingestion-only: the resulting context carries no dashboard rights.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from botocore.exceptions import ClientError

from api_keys.keys import parse_key, verify_key
from api_keys.service import effective_status
from shared import db
from shared.errors import ApiError, unauthorized
from shared.logs import get_logger, log
from shared.timeutil import iso, now

logger = get_logger("authorizer")


@dataclass(frozen=True)
class KeyContext:
    key_id: str
    account_id: str
    project_id: str | None = None  # project-scoped keys may only report for this project


def header(event: dict, name: str) -> str | None:
    headers = event.get("headers") or {}
    lower = name.lower()
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == lower:
            return value
    return None


def authenticate(raw_key: str | None, last_used_update_seconds: int = 60) -> KeyContext:
    if not raw_key:
        raise unauthorized("Missing X-API-Key header.", "missing_api_key")
    key_id = parse_key(raw_key)
    if key_id is None:
        raise unauthorized("Invalid API key.", "invalid_api_key")
    item = db.api_keys_table().get_item(Key={"key_id": key_id}, ConsistentRead=True).get("Item")
    if not item or not verify_key(raw_key, item.get("key_hash", "")):
        raise unauthorized("Invalid API key.", "invalid_api_key")
    status = effective_status(item)
    if status == "revoked":
        raise unauthorized("This API key has been revoked.", "api_key_revoked")
    if status == "expired":
        raise unauthorized("This API key has expired.", "api_key_expired")
    account_id = item.get("account_id")
    if not account_id:
        raise ApiError(401, "invalid_api_key", "Invalid API key.")
    _touch_last_used(key_id, last_used_update_seconds)
    return KeyContext(key_id=key_id, account_id=account_id, project_id=item.get("project_id"))


def _touch_last_used(key_id: str, min_interval_seconds: int) -> None:
    """Record last use, at most once per interval, never failing the request."""
    current = now()
    try:
        db.api_keys_table().update_item(
            Key={"key_id": key_id},
            UpdateExpression="SET last_used_at = :now",
            ConditionExpression="attribute_exists(key_id) AND "
            "(attribute_not_exists(last_used_at) OR last_used_at < :threshold)",
            ExpressionAttributeValues={
                ":now": iso(current),
                ":threshold": iso(current - timedelta(seconds=min_interval_seconds)),
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            log(logger, logging.WARNING, "last_used update failed", key_id=key_id)
