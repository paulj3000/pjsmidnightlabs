"""SQS consumer for the ``integration-sync`` queue, plus the scheduled reconciler.

Messages (produced only by this platform: routes, the public webhook, the reconciler)::

    {"type": "sync", "account_id", "connection_id", "binding_id", "mode", "sync_id"?, "attempt"?}
    {"type": "webhook", "account_id", "connection_id", "event_id", "item_id"?, "container_id"?, "action_type"}
    {"type": "reconcile", "account_id", "connection_id"}

Messages never contain credentials. Partial batch responses are used:

* 429 (``RateLimited``) -> the job is re-queued with an exponential delay (bounded attempts),
  never retried immediately; webhook jobs are left to SQS visibility-timeout retries.
* 401 (``CredentialsRevoked``) -> the connection becomes ``revoked``, syncing stops and an
  error activity notifies the user (handled in ``sync``); the message is consumed.
* Permanently invalid messages go to the dead-letter queue with the reason attached.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

from shared import db
from shared.config import get_settings
from shared.errors import ApiError
from shared.ids import ACCOUNT_ID_RE
from shared.logs import get_logger, log

from . import store, sync
from .common import is_id
from .keys import ACTIVE_GSI
from .providers.base import ProviderError, RateLimited

logger = get_logger("integrations-processor")
MAX_RATE_LIMIT_ATTEMPTS = 8
SYNC_MODES = ("initial", "incremental", "manual", "reconcile")
MAX_RECONCILE_CONNECTIONS = 1000
RECONCILE_SPREAD_SECONDS = 900


class Permanent(Exception):
    pass


def _dead_letter(record: dict[str, Any], reason: str) -> bool:
    settings = get_settings()
    if not settings.integration_dlq_url:
        return False
    try:
        db.sqs_client().send_message(
            QueueUrl=settings.integration_dlq_url,
            MessageBody=record.get("body", ""),
            MessageAttributes={"failure_reason": {"DataType": "String", "StringValue": reason[:256]}},
        )
        return True
    except (ClientError, BotoCoreError):
        return False


def _ids(message: dict[str, Any]) -> tuple[str, str]:
    account_id = message.get("account_id")
    connection_id = message.get("connection_id")
    if not isinstance(account_id, str) or not ACCOUNT_ID_RE.match(account_id) or not is_id("connection", connection_id):
        raise Permanent("invalid job")
    return account_id, connection_id


def _backoff(attempt: int, retry_after: int) -> int:
    return max(1, min(900, max(retry_after, 10) * (2 ** min(attempt - 1, 6))))


def _sync(message: dict[str, Any]) -> str:
    account_id, connection_id = _ids(message)
    mode = message.get("mode")
    if mode not in SYNC_MODES or not is_id("binding", message.get("binding_id")):
        raise Permanent("invalid sync job")
    try:
        connection = store.get_connection(account_id, connection_id, consistent=True)
        binding = store.get_binding(account_id, connection_id, message["binding_id"], consistent=True)
    except ApiError:
        return "skipped:not_found"
    run = store.get_run(account_id, message.get("sync_id") or "")
    if run and run.get("connection_id") != connection_id:
        run = None
    if connection.get("status") != "active":
        if run:
            store.finish_run(
                account_id,
                run,
                "failed",
                run.get("counts") or {},
                [{"external_id": None, "code": "connection_inactive", "message": "The integration is not active."}],
            )
        return f"skipped:{connection.get('status')}"
    if run is None:
        run = store.create_run(account_id, connection_id, binding["binding_id"], mode, "running")
    try:
        finished = sync.sync_binding(account_id, connection, binding, mode, run=run)
    except RateLimited as exc:
        attempt = int(message.get("attempt", 0)) + 1
        if attempt > MAX_RATE_LIMIT_ATTEMPTS:
            store.finish_run(
                account_id,
                run,
                "failed",
                run.get("counts") or {},
                [{"external_id": None, "code": "rate_limited", "message": "Rate limited too many times."}],
            )
            raise Permanent("rate limited too many times") from exc
        delay = _backoff(attempt, exc.retry_after)
        store.enqueue({**message, "sync_id": run["sync_id"], "attempt": attempt}, delay_seconds=delay)
        return f"rate_limited:{delay}s"
    except sync.SyncAborted as exc:
        return f"skipped:{exc}"
    return f"sync:{(finished or {}).get('status', 'done')}"


def _webhook(message: dict[str, Any]) -> str:
    account_id, _ = _ids(message)
    try:
        return sync.handle_webhook(account_id, message)
    except ApiError:
        return "skipped:not_found"


def _reconcile(message: dict[str, Any]) -> str:
    account_id, connection_id = _ids(message)
    try:
        connection = store.get_connection(account_id, connection_id, consistent=True)
    except ApiError:
        return "skipped:not_found"
    if connection.get("status") != "active":
        return f"skipped:{connection.get('status')}"
    queued = 0
    for idx, binding in enumerate(store.bindings(account_id, connection_id)):
        run = store.create_run(account_id, connection_id, binding["binding_id"], "reconcile", "queued")
        store.enqueue(
            {
                "type": "sync",
                "account_id": account_id,
                "connection_id": connection_id,
                "binding_id": binding["binding_id"],
                "mode": "reconcile",
                "sync_id": run["sync_id"],
            },
            delay_seconds=(idx * 5) % 900,
        )
        queued += 1
    return f"reconcile:{queued}"


HANDLERS = {"sync": _sync, "webhook": _webhook, "reconcile": _reconcile}


def handler(event, context):
    failures: list[dict[str, str]] = []
    for record in (event or {}).get("Records", []):
        sqs_id = record.get("messageId", "")
        try:
            try:
                message = json.loads(record.get("body") or "")
            except ValueError as exc:
                raise Permanent("body is not JSON") from exc
            if not isinstance(message, dict) or message.get("type") not in HANDLERS:
                raise Permanent("unknown message type")
            outcome = HANDLERS[message["type"]](message)
            log(
                logger,
                logging.INFO,
                "integration message processed",
                type=message.get("type"),
                connection_id=message.get("connection_id"),
                outcome=outcome[:100],
            )
        except Permanent as exc:
            if _dead_letter(record, str(exc)):
                log(
                    logger, logging.WARNING, "integration message dead-lettered", sqs_message_id=sqs_id, reason=str(exc)
                )
            else:
                failures.append({"itemIdentifier": sqs_id})
        except (ProviderError, ClientError, BotoCoreError, ApiError) as exc:
            # Includes webhook RateLimited: SQS redelivers after the visibility timeout (backoff).
            failures.append({"itemIdentifier": sqs_id})
            log(
                logger,
                logging.WARNING,
                "integration message will be retried",
                sqs_message_id=sqs_id,
                error=type(exc).__name__,
            )
        except Exception:
            failures.append({"itemIdentifier": sqs_id})
            logger.exception("unexpected integration processing failure", extra={"fields": {"sqs_message_id": sqs_id}})
    return {"batchItemFailures": failures}


# ---------------------------------------------------------------- scheduled reconciliation


def active_connections(maximum: int = MAX_RECONCILE_CONNECTIONS) -> list[dict[str, Any]]:
    """Connections with auto-sync on, from the sparse ``gsi1`` (``INTEG#ACTIVE``); bounded, never a scan."""
    kwargs: dict[str, Any] = {"IndexName": "gsi1", "KeyConditionExpression": Key("gsi1pk").eq(ACTIVE_GSI)}
    items: list[dict[str, Any]] = []
    while True:
        resp = db.platform_table().query(**kwargs)
        items.extend(resp.get("Items", []))
        if len(items) >= maximum or "LastEvaluatedKey" not in resp:
            return items[:maximum]
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def reconcile_handler(event, context):
    """EventBridge schedule: queue one reconcile job per active connection, spread over 15 minutes."""
    queued = 0
    for item in active_connections():
        account_id, connection_id = item.get("account_id"), item.get("gsi1sk")
        if item.get("status") != "active" or not isinstance(account_id, str) or not is_id("connection", connection_id):
            continue
        store.enqueue(
            {"type": "reconcile", "account_id": account_id, "connection_id": connection_id},
            delay_seconds=(queued * 7) % RECONCILE_SPREAD_SECONDS,
        )
        queued += 1
    log(logger, logging.INFO, "integration reconciliation queued", connections=queued)
    return {"connections": queued}
