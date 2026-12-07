"""POST /v1/report — authenticate, validate, rate-limit and enqueue a report.

The response is HTTP 202 once the message is durably stored in SQS. Only
trusted, server-generated metadata accompanies the client's
``agent``/``message``/``data``; the raw API key never leaves this function.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import logging
import time
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from accounts.service import effective_limits, get_account
from authorizer.api_key import authenticate, header
from shared import db
from shared.config import Settings, get_settings
from shared.errors import ApiError, bad_request, forbidden, too_many, unavailable
from shared.ids import ulid
from shared.logs import get_logger, log
from shared.responses import error, json_response
from shared.timeutil import iso, now
from shared.validation import ensure_size, parse_json_body, validate_report

logger = get_logger("ingestion")
MESSAGE_SCHEMA_VERSION = 1
MAX_IDEMPOTENCY_KEY_LENGTH = 128


def _body_bytes(event: dict[str, Any], settings: Settings) -> bytes:
    body = event.get("body")
    if body is None:
        raise bad_request("Request body is required.", "invalid_json")
    if event.get("isBase64Encoded"):
        # Bound decoding work before allocating the decoded body.
        if len(body) > (settings.max_request_bytes * 4) // 3 + 8:
            ensure_size(b"x" * (settings.max_request_bytes + 1), settings)
        try:
            raw = base64.b64decode(body, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise bad_request("Request body is not valid base64.", "invalid_body") from exc
    else:
        raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    ensure_size(raw, settings)
    return raw


def _check_content_type(event: dict[str, Any]) -> None:
    ctype = (header(event, "content-type") or "").split(";")[0].strip().lower()
    if ctype and ctype != "application/json":
        raise ApiError(415, "unsupported_media_type", "Content-Type must be application/json.")


def _enforce_limits(account_id: str, limits: dict[str, int], at) -> None:
    table = db.accounts_table()
    minute = int(at.timestamp() // 60)
    try:
        table.update_item(
            Key={"pk": f"RATE#{account_id}#{minute}"},
            UpdateExpression="ADD #c :one SET expires_at = if_not_exists(expires_at, :ttl)",
            ConditionExpression="attribute_not_exists(#c) OR #c < :limit",
            ExpressionAttributeNames={"#c": "count"},
            ExpressionAttributeValues={
                ":one": 1,
                ":limit": limits["rate_limit_per_minute"],
                ":ttl": (minute + 3) * 60,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            retry = max(1, 60 - int(at.timestamp()) % 60)
            raise too_many("Rate limit exceeded for this account.", "rate_limited", retry) from exc
        raise
    day = at.strftime("%Y-%m-%d")
    try:
        table.update_item(
            Key={"pk": f"USAGE#{account_id}#{day}"},
            UpdateExpression="ADD #a :one SET expires_at = if_not_exists(expires_at, :ttl), "
            "account_id = :acct, usage_date = :day",
            ConditionExpression="attribute_not_exists(#a) OR #a < :quota",
            ExpressionAttributeNames={"#a": "accepted"},
            ExpressionAttributeValues={
                ":one": 1,
                ":quota": limits["daily_message_quota"],
                ":ttl": int(at.timestamp()) + 400 * 86400,
                ":acct": account_id,
                ":day": day,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            seconds_left = 86400 - int(at.timestamp()) % 86400
            raise too_many("Daily message quota exceeded for this account.", "quota_exceeded", seconds_left) from exc
        raise


def _claim_idempotency(account_id: str, key: str, message_id: str, ttl_seconds: int, at) -> str | None:
    """Return an existing message id if this idempotency key was already used, else claim it."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    table = db.accounts_table()
    pk = f"IDEMP#{account_id}#{digest}"
    try:
        table.put_item(
            Item={"pk": pk, "message_id": message_id, "expires_at": int(at.timestamp()) + ttl_seconds},
            ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
            ExpressionAttributeValues={":now": int(at.timestamp())},
        )
        return None
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
    existing = table.get_item(Key={"pk": pk}, ConsistentRead=True).get("Item")
    return existing.get("message_id") if existing else None


def _release_idempotency(account_id: str, key: str) -> None:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    with contextlib.suppress(ClientError, BotoCoreError):
        db.accounts_table().delete_item(Key={"pk": f"IDEMP#{account_id}#{digest}"})


def accepted(message_id: str, duplicate: bool = False) -> dict:
    body = {"success": True, "message_id": message_id, "status": "accepted"}
    if duplicate:
        body["duplicate"] = True
    return json_response(202, body)


def process(event: dict[str, Any], settings: Settings) -> dict:
    _check_content_type(event)
    raw = _body_bytes(event, settings)
    key_ctx = authenticate(header(event, "x-api-key"), settings.last_used_update_seconds)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise bad_request("Request body must be UTF-8 encoded JSON.", "invalid_json") from exc
    report = validate_report(parse_json_body(text), settings)
    context = dict(report.context)
    if key_ctx.project_id:
        # Project-scoped key: the project is fixed by the key, never by the caller.
        if context.get("project_id") not in (None, key_ctx.project_id):
            raise forbidden("This API key is restricted to a different project.", "key_project_mismatch")
        context["project_id"] = key_ctx.project_id

    account = get_account(key_ctx.account_id)
    if not account:
        raise forbidden("The account for this API key is not available.", "account_unavailable")
    if account.get("status", "active") != "active":
        raise forbidden("The account for this API key is suspended.", "account_suspended")

    received = now()
    message_id = ulid(received)

    idem_key = header(event, "idempotency-key")
    if idem_key is not None:
        idem_key = idem_key.strip()
        if not idem_key or len(idem_key) > MAX_IDEMPOTENCY_KEY_LENGTH:
            raise bad_request(
                f"Idempotency-Key must be 1-{MAX_IDEMPOTENCY_KEY_LENGTH} characters.", "invalid_idempotency_key"
            )
        existing = _claim_idempotency(
            key_ctx.account_id, idem_key, message_id, settings.idempotency_ttl_seconds, received
        )
        if existing:
            return accepted(existing, duplicate=True)

    try:
        _enforce_limits(key_ctx.account_id, effective_limits(account, settings), received)
        envelope = {
            "schema_version": MESSAGE_SCHEMA_VERSION,
            "message_id": message_id,
            "account_id": key_ctx.account_id,
            "api_key_id": key_ctx.key_id,
            "received_at": iso(received),
            "agent": report.agent,
            "message": report.message,
            "data": report.data,
            "source": "api",
        }
        if report.status is not None:
            envelope["status"] = report.status
        if report.event != "message":
            envelope["event"] = report.event
        if context:
            envelope["context"] = context
        if report.report_context:
            # v0.5.1 structured context: labels only (validated formats); never used for authorization.
            envelope["report_context"] = report.report_context
        db.sqs_client().send_message(
            QueueUrl=settings.queue_url,
            MessageBody=json.dumps(envelope, separators=(",", ":"), ensure_ascii=False),
            MessageAttributes={"schema_version": {"DataType": "Number", "StringValue": str(MESSAGE_SCHEMA_VERSION)}},
        )
    except Exception:
        if idem_key:
            _release_idempotency(key_ctx.account_id, idem_key)
        raise
    log(
        logger,
        logging.INFO,
        "report accepted",
        message_id=message_id,
        account_id=key_ctx.account_id,
        api_key_id=key_ctx.key_id,
        bytes=len(raw),
    )
    return accepted(message_id)


def handler(event, context):
    request_id = ((event or {}).get("requestContext") or {}).get("requestId")
    started = time.monotonic()
    try:
        return process(event or {}, get_settings())
    except ApiError as err:
        if err.status >= 500:
            log(logger, logging.ERROR, "report rejected", code=err.code, request_id=request_id)
        else:
            log(logger, logging.INFO, "report rejected", code=err.code, status=err.status, request_id=request_id)
        return error(err, request_id)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
        log(logger, logging.ERROR, "dependency failure", error_code=code, request_id=request_id)
        return error(unavailable(), request_id)
    except Exception:
        logger.exception("unexpected ingestion failure", extra={"fields": {"request_id": request_id}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
    finally:
        log(logger, logging.DEBUG, "ingestion finished", ms=int((time.monotonic() - started) * 1000))


__all__ = ["handler", "process"]
