"""AI request worker: SQS batch handler for the AI request queue (v0.5.2 envelope, v0.6 run execution).

Message envelope (JSON body), version 1::

    {"version": 1, "account_id": "acct_...", "request_id": "...", "kind": "...", "created_at": "<ISO-8601>",
     "payload": {...optional, never logged}}

v0.6 runs use ``kind = "ai.run"``, ``request_id = <run_id>`` and ``payload = {"run_id": <run_id>}``; the worker calls
``ai_engine.engine.execute_run`` (idempotent: a redelivered message for a finished or running run does nothing, and
a run is never executed twice). The run id in the payload must equal ``request_id`` and belong to ``account_id``.

Outcomes per record:

* **Malformed** (not JSON, wrong version, missing/invalid field, unknown top-level key, too large, an ``ai.run``
  without a matching run id): reported in ``batchItemFailures`` so SQS redelivers it and, after the queue's
  ``maxReceiveCount``, moves it to the DLQ (the DLQ depth alarm fires).
* **Valid, but AI is disabled** (platform flag off), or a kind other than ``ai.run``: *refused*. The message is
  acknowledged and one minimal, idempotent record is written to the shared platform table::

      pk = ACCT#<account_id>#AIUSAGE   sk = REFUSED#<request_id>
      event = "ai.request_refused", reason = "ai_disabled" | "unsupported_kind", kind, cost_usd = 0, expires_at

  A run refused this way is also closed (failed, ``ai_disabled``) so it never stays queued.
* **Transient failure** (DynamoDB error): ``batchItemFailures`` (retried by SQS; execution itself is idempotent).

Logs carry request id, kind and outcome only (never payloads, prompts or outputs).

Environment: ``PLATFORM_TABLE``, ``PML_ENVIRONMENT``, ``PML_AI_ENABLED``, ``PML_AI_BEDROCK_ENABLED``,
``PML_AI_SECRET_PREFIX``, ``PML_AI_BEDROCK_REGION`` (see ``ai_api/config.py``).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from ai_api.config import get_ai_settings, usage_partition
from shared import db
from shared.config import get_settings
from shared.logs import get_logger, log
from shared.timeutil import iso, now, parse_iso

logger = get_logger("ai_worker")

ENVELOPE_VERSION = 1
MAX_BODY_BYTES = 64 * 1024
ALLOWED_KEYS = frozenset({"version", "account_id", "request_id", "kind", "created_at", "payload"})
ACCOUNT_ID_RE = re.compile(r"^acct_[0-9a-f]{32}$")
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
KIND_RE = re.compile(r"^[a-z][a-z0-9_.]{0,63}$")
REFUSED_EVENT = "ai.request_refused"


class Malformed(ValueError):
    """The message can never be processed; it is left to reach the DLQ."""


def parse_envelope(body: Any) -> dict[str, Any]:
    if not isinstance(body, str) or not body:
        raise Malformed("empty body")
    if len(body.encode("utf-8")) > MAX_BODY_BYTES:
        raise Malformed("body too large")
    try:
        message = json.loads(body)
    except ValueError as exc:
        raise Malformed("body is not JSON") from exc
    if not isinstance(message, dict):
        raise Malformed("body is not an object")
    version = message.get("version")
    if type(version) is not int or version != ENVELOPE_VERSION:
        raise Malformed("unsupported envelope version")
    unknown = set(message) - ALLOWED_KEYS
    if unknown:
        raise Malformed("unknown envelope field")
    for field, pattern in (("account_id", ACCOUNT_ID_RE), ("request_id", REQUEST_ID_RE), ("kind", KIND_RE)):
        value = message.get(field)
        if not isinstance(value, str) or not pattern.match(value):
            raise Malformed(f"invalid {field}")
    created_at = message.get("created_at")
    if not isinstance(created_at, str) or len(created_at) > 64:
        raise Malformed("invalid created_at")
    try:
        parse_iso(created_at)
    except (ValueError, TypeError) as exc:
        raise Malformed("invalid created_at") from exc
    if "payload" in message and not isinstance(message["payload"], dict):
        raise Malformed("invalid payload")
    return message


def record_refusal(message: dict[str, Any], reason: str) -> bool:
    """Write the idempotent refusal record; returns False when it already existed (redelivery)."""
    at = now()
    item = {
        "pk": usage_partition(message["account_id"]),
        "sk": f"REFUSED#{message['request_id']}",
        "item_type": "ai_usage",
        "event": REFUSED_EVENT,
        "account_id": message["account_id"],
        "request_id": message["request_id"],
        "kind": message["kind"],
        "reason": reason,
        "request_created_at": message["created_at"],
        "recorded_at": iso(at),
        "cost_usd": 0,
        "expires_at": int(at.timestamp()) + get_settings().audit_retention_days * 86400,
    }
    try:
        db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


RUN_KIND = "ai.run"


def _run_id(message: dict[str, Any]) -> str | None:
    if message["kind"] != RUN_KIND:
        return None
    run_id = (message.get("payload") or {}).get("run_id")
    if not isinstance(run_id, str) or run_id != message["request_id"] or not run_id.startswith("airun_"):
        raise Malformed("ai.run without a matching run id")
    return run_id


def process(message: dict[str, Any], deadline_seconds: float | None = None) -> str:
    settings = get_ai_settings()
    run_id = _run_id(message)
    if run_id is not None and settings.enabled:
        from ai_engine.engine import DEFAULT_DEADLINE_SECONDS, execute_run

        run = execute_run(
            message["account_id"],
            run_id,
            deadline_seconds=deadline_seconds if deadline_seconds is not None else DEFAULT_DEADLINE_SECONDS,
        )
        log(logger, logging.INFO, "ai run processed", request_id=run_id, status=run.get("status"))
        return f"run:{run.get('status')}"
    reason = "ai_disabled" if not settings.enabled else "unsupported_kind"
    if run_id is not None:
        from ai_engine import runs

        runs.finalize(
            message["account_id"],
            run_id,
            "queued",
            "failed",
            {"error": runs._err("ai_disabled", "AI was disabled before the run started. Nothing was sent.")},
        )
    created = record_refusal(message, reason)
    log(
        logger,
        logging.WARNING,
        "ai request refused",
        request_id=message["request_id"],
        kind=message["kind"],
        reason=reason,
        duplicate=not created,
    )
    return f"refused:{reason}"


def _deadline(context) -> float | None:
    remaining = getattr(context, "get_remaining_time_in_millis", None)
    if not callable(remaining):
        return None
    return max(30.0, remaining() / 1000.0 - 30.0)  # keep 30 s to record the outcome


def handler(event, context):
    failures: list[dict[str, str]] = []
    for record in (event or {}).get("Records", []) or []:
        sqs_id = str((record or {}).get("messageId", "")) if isinstance(record, dict) else ""
        try:
            if not isinstance(record, dict) or record.get("eventSource", "aws:sqs") != "aws:sqs":
                raise Malformed("not an SQS record")
            process(parse_envelope(record.get("body")), _deadline(context))
        except Malformed as exc:
            failures.append({"itemIdentifier": sqs_id})
            log(logger, logging.WARNING, "ai message malformed", sqs_message_id=sqs_id, reason=str(exc))
        except (ClientError, BotoCoreError) as exc:
            failures.append({"itemIdentifier": sqs_id})
            log(logger, logging.WARNING, "ai message will be retried", sqs_message_id=sqs_id, error=type(exc).__name__)
        except Exception:
            failures.append({"itemIdentifier": sqs_id})
            logger.exception("unexpected ai worker failure", extra={"fields": {"sqs_message_id": sqs_id}})
    return {"batchItemFailures": failures}
