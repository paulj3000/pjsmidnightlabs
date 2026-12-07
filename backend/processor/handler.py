"""SQS consumer: validates queued reports and stores them in DynamoDB.

Uses Lambda partial batch responses (``ReportBatchItemFailures``): only
transiently failed records are returned for redelivery. Permanently invalid
records are forwarded to the dead-letter queue with the reason attached and
acknowledged, so they are not retried pointlessly.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from accounts.service import effective_limits, get_account
from processor.platform import PlatformCache, after_store
from processor.store import PermanentError, TransientError, store_heartbeat, store_message, validate_envelope
from shared import db
from shared.config import Settings, get_settings
from shared.logs import get_logger, log
from shared.timeutil import now

logger = get_logger("processor")


class _Cache:
    def __init__(self) -> None:
        self.accounts: dict[str, dict | None] = {}
        self.keys: dict[str, dict | None] = {}

    def account(self, account_id: str) -> dict | None:
        if account_id not in self.accounts:
            self.accounts[account_id] = get_account(account_id)
        return self.accounts[account_id]

    def key(self, key_id: str) -> dict | None:
        if key_id not in self.keys:
            self.keys[key_id] = (
                db.api_keys_table()
                .get_item(Key={"key_id": key_id}, ProjectionExpression="key_id, account_id")
                .get("Item")
            )
        return self.keys[key_id]


def _verify_trusted_metadata(env: dict[str, Any], cache: _Cache) -> dict:
    account = cache.account(env["account_id"])
    if not account:
        raise PermanentError("account does not exist")
    if env.get("source", "api") == "api":
        key = cache.key(env["api_key_id"])
        # Revocation policy: messages accepted before revocation are still processed,
        # but the key must exist and belong to the same account.
        if not key or key.get("account_id") != env["account_id"]:
            raise PermanentError("api key does not belong to account")
    return account


def _record_usage(account_id: str, count: int) -> None:
    if count <= 0:
        return
    at = now()
    day = at.strftime("%Y-%m-%d")
    try:
        db.accounts_table().update_item(
            Key={"pk": f"USAGE#{account_id}#{day}"},
            UpdateExpression="ADD #p :n SET expires_at = if_not_exists(expires_at, :ttl), "
            "account_id = :acct, usage_date = :day",
            ExpressionAttributeNames={"#p": "processed"},
            ExpressionAttributeValues={
                ":n": count,
                ":ttl": int(at.timestamp()) + 400 * 86400,
                ":acct": account_id,
                ":day": day,
            },
        )
    except (ClientError, BotoCoreError):
        log(logger, logging.WARNING, "usage update failed", account_id=account_id)


def _dead_letter(record: dict[str, Any], reason: str, settings: Settings) -> bool:
    if not settings.dlq_url:
        return False
    try:
        db.sqs_client().send_message(
            QueueUrl=settings.dlq_url,
            MessageBody=record.get("body", ""),
            MessageAttributes={
                "failure_reason": {"DataType": "String", "StringValue": reason[:256]},
                "source_message_id": {"DataType": "String", "StringValue": record.get("messageId", "unknown")},
            },
        )
        return True
    except (ClientError, BotoCoreError):
        return False


def handler(event, context):
    settings = get_settings()
    cache = _Cache()
    platform_cache = PlatformCache()
    failures: list[dict[str, str]] = []
    processed_by_account: dict[str, int] = {}
    stats = {"stored": 0, "duplicates": 0, "dead_lettered": 0, "retry": 0}

    for record in (event or {}).get("Records", []):
        sqs_id = record.get("messageId", "")
        try:
            try:
                env = json.loads(record.get("body") or "")
            except ValueError as exc:
                raise PermanentError("body is not JSON") from exc
            env = validate_envelope(env, settings)
            account = _verify_trusted_metadata(env, cache)
            limits = effective_limits(account, settings)
            if env.get("event") == "heartbeat":
                result = store_heartbeat(env, settings, limits["max_agents"])
            else:
                result = store_message(env, settings, limits["max_agents"])
            after_store(env, result, account, platform_cache)
            if env.get("event") == "heartbeat":
                stats["heartbeats"] = stats.get("heartbeats", 0) + 1
            elif result.duplicate:
                stats["duplicates"] += 1
            else:
                stats["stored"] += 1
                processed_by_account[env["account_id"]] = processed_by_account.get(env["account_id"], 0) + 1
        except PermanentError as exc:
            if _dead_letter(record, str(exc), settings):
                stats["dead_lettered"] += 1
                log(logger, logging.WARNING, "message dead-lettered", sqs_message_id=sqs_id, reason=str(exc))
            else:
                failures.append({"itemIdentifier": sqs_id})
                stats["retry"] += 1
        except (TransientError, ClientError, BotoCoreError) as exc:
            failures.append({"itemIdentifier": sqs_id})
            stats["retry"] += 1
            log(logger, logging.WARNING, "message will be retried", sqs_message_id=sqs_id, error=type(exc).__name__)
        except Exception:
            failures.append({"itemIdentifier": sqs_id})
            stats["retry"] += 1
            logger.exception("unexpected processing failure", extra={"fields": {"sqs_message_id": sqs_id}})

    for account_id, count in processed_by_account.items():
        _record_usage(account_id, count)
    log(logger, logging.INFO, "batch processed", **stats)
    return {"batchItemFailures": failures}
