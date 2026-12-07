"""``HEAD|POST /v1/integrations/trello/webhooks/{connectionId}`` — public Trello webhook receiver.

No Cognito and no API key: the request is authenticated by Trello's signature,
``X-Trello-Webhook = base64(HMAC-SHA1(app_secret, raw_body + callbackURL))``, computed
with the connection's own app secret (Secrets Manager) and the callback URL stored
when the webhook was created, compared in constant time *before* the body is parsed.

* ``HEAD`` (Trello's check when a webhook is created) -> 200 for a known connection.
* Unknown or malformed connection id -> 404; a disconnected connection -> 410, which
  makes Trello delete the webhook.
* Invalid or missing signature -> 401 without detail.
* A valid delivery is reduced to identifiers only (action id/type, card id, board id,
  member id) and queued; the processor re-reads the card from Trello. Payload content
  is never trusted, stored or executed, and neither payloads nor headers are logged.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from authorizer.api_key import header
from shared import db
from shared.config import get_settings
from shared.errors import ApiError, not_found, unauthorized, unavailable
from shared.logs import get_logger, log
from shared.responses import error, json_response

from . import credentials, store
from .common import EXTERNAL_ID_RE, is_id
from .providers.trello import TrelloAdapter, verify_signature

logger = get_logger("integrations-webhook")


def _empty(status: int) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "text/plain"}, "body": ""}


def _raw_body(event: dict[str, Any], limit: int) -> bytes:
    body = event.get("body")
    if body is None:
        return b""
    if event.get("isBase64Encoded"):
        if len(body) > (limit * 4) // 3 + 8:
            raise ApiError(413, "payload_too_large", "Webhook payload is too large.")
        try:
            raw = base64.b64decode(body, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ApiError(400, "invalid_body", "Invalid body.") from exc
    else:
        raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    if len(raw) > limit:
        raise ApiError(413, "payload_too_large", "Webhook payload is too large.")
    return raw


def _clean_id(value: Any) -> str | None:
    return value if isinstance(value, str) and EXTERNAL_ID_RE.match(value) else None


def process(event: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    method = ((event.get("requestContext") or {}).get("http") or {}).get("method") or event.get("httpMethod") or ""
    connection_id = (event.get("pathParameters") or {}).get("connectionId") or ""
    if not is_id("connection", connection_id):
        raise not_found("Not found.")
    record = store.lookup(connection_id)
    if not record or record.get("provider") != "trello" or not record.get("account_id"):
        raise not_found("Not found.")
    if record.get("status") == "disconnected":
        return _empty(410)  # Trello deletes webhooks whose callback answers 410 Gone
    if method.upper() == "HEAD":
        return _empty(200)
    raw = _raw_body(event, settings.max_integration_webhook_bytes)
    account_id = record["account_id"]
    try:
        secret = credentials.read(account_id, connection_id).get("app_secret")
    except (credentials.CredentialsUnavailable, ValueError):
        secret = None
    if not verify_signature(secret, raw, record.get("callback_url"), header(event, "x-trello-webhook")):
        log(logger, logging.WARNING, "integration webhook signature invalid", connection_id=connection_id)
        raise unauthorized("Unauthorized.", "invalid_signature")
    if record.get("status") != "active":
        return json_response(200, {"success": True, "status": "ignored"})
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return json_response(200, {"success": True, "status": "ignored"})
    parsed = TrelloAdapter.parse_webhook(payload) if isinstance(payload, dict) else None
    event_id = _clean_id(parsed.event_id) if parsed else None
    if not parsed or not event_id:
        return json_response(200, {"success": True, "status": "ignored"})
    message = {
        "type": "webhook",
        "account_id": account_id,
        "connection_id": connection_id,
        "event_id": event_id,
        "action_type": parsed.action_type if parsed.action_type.isalnum() else "unknown",
        "item_id": _clean_id(parsed.item_external_id),
        "container_id": _clean_id(parsed.container_id),
        "actor_id": _clean_id(parsed.actor_external_id),
        "occurred_at": parsed.occurred_at[:40] if parsed.occurred_at else None,
    }
    db.sqs_client().send_message(
        QueueUrl=settings.integration_queue_url, MessageBody=json.dumps(message, separators=(",", ":"))
    )
    log(
        logger,
        logging.INFO,
        "integration webhook accepted",
        connection_id=connection_id,
        event_id=event_id,
        action_type=message["action_type"],
        bytes=len(raw),
    )
    return json_response(200, {"success": True, "status": "accepted"})


def handler(event, context):
    event = event or {}
    request_id = (event.get("requestContext") or {}).get("requestId")
    try:
        return process(event)
    except ApiError as err:
        return error(err, request_id)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
        log(logger, logging.ERROR, "dependency failure", error_code=code, request_id=request_id)
        return error(unavailable(), request_id)
    except Exception:
        logger.exception("unexpected integration webhook failure", extra={"fields": {"request_id": request_id}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
