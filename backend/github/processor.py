"""SQS consumer for the GitHub queue: webhook deliveries, repository syncs and purges.

Message kinds (all produced by this platform, never by browsers):

* ``webhook`` – a verified, compacted GitHub delivery (from ``github.webhook``).
* ``resync`` – a delivery too large for SQS; the repository is re-synced.
* ``sync`` – initial sync, manual refresh or reconciliation of one repository.
* ``purge`` – delete synchronised data of a repository that was untracked or revoked.

Partial batch responses are used. Rate-limited syncs are re-queued with a
delay (not retried immediately); permanently invalid messages go to the
GitHub dead-letter queue with the reason attached.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

from github import client as gh
from github import events
from github.service import enqueue
from github.sync import SyncSkipped, sync_repository
from shared import db
from shared.config import get_settings
from shared.ids import ACCOUNT_ID_RE
from shared.logs import get_logger, log
from shared.platform_keys import acct, repo_partition

logger = get_logger("github-processor")
MAX_SYNC_ATTEMPTS = 8


class Permanent(Exception):
    pass


def _dead_letter(record: dict[str, Any], reason: str) -> bool:
    settings = get_settings()
    if not settings.github_dlq_url:
        return False
    try:
        db.sqs_client().send_message(
            QueueUrl=settings.github_dlq_url,
            MessageBody=record.get("body", ""),
            MessageAttributes={"failure_reason": {"DataType": "String", "StringValue": reason[:256]}},
        )
        return True
    except (ClientError, BotoCoreError):
        return False


def purge_repository(account_id: str, repo_id: int) -> int:
    """Delete synchronised GitHub data for a repository that is no longer tracked (bounded per call)."""
    item = db.platform_table().get_item(Key={"pk": acct(account_id), "sk": f"REPO#{int(repo_id)}"}).get("Item")
    if item and item.get("tracked") and item.get("access") != "revoked":
        return 0  # tracked again since the purge was requested
    table = db.platform_table()
    deleted = 0
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(repo_partition(account_id, repo_id)),
        "ProjectionExpression": "pk, sk",
    }
    with table.batch_writer() as batch:
        while True:
            resp = table.query(**kwargs)
            for row in resp.get("Items", []):
                batch.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})
                deleted += 1
            if "LastEvaluatedKey" not in resp or deleted >= 5000:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    if deleted >= 5000:
        enqueue({"kind": "purge", "account_id": account_id, "repo_id": int(repo_id)})
    return deleted


def _handle(message: dict[str, Any], cache: dict) -> str:
    kind = message.get("kind")
    if kind == "webhook":
        delivery_id = str(message.get("delivery_id") or "")
        if not delivery_id:
            raise Permanent("missing delivery id")
        if events.already_processed(delivery_id):
            return "duplicate"
        try:
            outcome = events.handle(str(message.get("event")), delivery_id, message.get("payload") or {}, cache)
            installation_id = ((message.get("payload") or {}).get("installation") or {}).get("id")
            account_id = events.owner_of_installation(installation_id) if installation_id else None
        except events.Ignored as exc:
            outcome, account_id = f"ignored:{exc}", None
        events.mark_processed(delivery_id, str(message.get("event")), account_id, outcome[:64])
        return outcome
    if kind == "resync":
        try:
            return events.resync(message.get("installation_id"), message.get("repo_id"))
        except events.Ignored as exc:
            return f"ignored:{exc}"
    account_id = message.get("account_id")
    repo_id = message.get("repo_id")
    if not isinstance(account_id, str) or not ACCOUNT_ID_RE.match(account_id) or not str(repo_id).isdigit():
        raise Permanent("invalid job")
    if kind == "sync":
        try:
            counts = sync_repository(account_id, int(repo_id))
        except SyncSkipped as exc:
            return f"skipped:{exc}"
        except gh.RateLimited as exc:
            attempts = int(message.get("attempt", 0)) + 1
            if attempts > MAX_SYNC_ATTEMPTS:
                raise Permanent("rate limited too many times") from exc
            enqueue({**message, "attempt": attempts}, delay_seconds=min(900, exc.retry_after))
            return f"rate_limited:{exc.retry_after}s"
        except gh.NotConfigured as exc:
            raise Permanent("GitHub App not configured") from exc
        return "synced:" + ",".join(f"{k}={v}" for k, v in counts.items())
    if kind == "purge":
        return f"purged:{purge_repository(account_id, int(repo_id))}"
    raise Permanent(f"unknown kind {kind!r}")


def handler(event, context):
    failures: list[dict[str, str]] = []
    cache: dict = {}
    for record in (event or {}).get("Records", []):
        sqs_id = record.get("messageId", "")
        try:
            try:
                message = json.loads(record.get("body") or "")
            except ValueError as exc:
                raise Permanent("body is not JSON") from exc
            if not isinstance(message, dict):
                raise Permanent("body is not an object")
            outcome = _handle(message, cache)
            log(
                logger,
                logging.INFO,
                "github message processed",
                kind=message.get("kind"),
                github_event=message.get("event"),
                delivery_id=message.get("delivery_id"),
                outcome=outcome,
            )
        except Permanent as exc:
            if _dead_letter(record, str(exc)):
                log(logger, logging.WARNING, "github message dead-lettered", sqs_message_id=sqs_id, reason=str(exc))
            else:
                failures.append({"itemIdentifier": sqs_id})
        except (gh.Unavailable, gh.GitHubError, ClientError, BotoCoreError) as exc:
            failures.append({"itemIdentifier": sqs_id})
            log(
                logger,
                logging.WARNING,
                "github message will be retried",
                sqs_message_id=sqs_id,
                error=type(exc).__name__,
            )
        except Exception:
            failures.append({"itemIdentifier": sqs_id})
            logger.exception("unexpected github processing failure", extra={"fields": {"sqs_message_id": sqs_id}})
    return {"batchItemFailures": failures}
