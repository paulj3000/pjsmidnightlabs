"""POST /v1/github/webhook — GitHub webhook receiver (no Cognito, no API key).

Authentication is the ``X-Hub-Signature-256`` HMAC of the **raw** request body
with the App's webhook secret, compared in constant time before the body is
parsed. Valid deliveries are reduced to the fields the platform uses (bodies
of untrusted text truncated, URLs other than ``html_url`` dropped) and queued
on the GitHub SQS queue; the processor resolves the owning account from the
installation id and drops anything it cannot attribute. This function never
calls GitHub and never logs payloads or headers.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from authorizer.api_key import header
from github.config import load_config
from shared import db
from shared.config import get_settings
from shared.errors import ApiError, bad_request, unauthorized, unavailable
from shared.logs import get_logger, log
from shared.responses import error, json_response

logger = get_logger("github-webhook")

SUPPORTED_EVENTS = frozenset(
    {
        "push",
        "pull_request",
        "pull_request_review",
        "issues",
        "issue_comment",
        "workflow_run",
        "check_run",
        "check_suite",
        "release",
        "create",
        "delete",
        "installation",
        "installation_repositories",
        "repository",
    }
)
DELIVERY_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
EVENT_RE = re.compile(r"^[a-z_]{1,64}$")
MAX_QUEUE_BYTES = 240 * 1024
MAX_TEXT = 2000
MAX_LIST = 50
MAX_COMMITS = 20
KEEP_URLS = {"html_url"}
DROP_KEYS = {
    "_links",
    "enterprise",
    "organization",
    "head_repository",
    "performed_via_github_app",
    "reactions",
    "body_html",
    "body_text",
    "avatar_url",
    "gravatar_id",
    "node_id",
}


def compact(value: Any, depth: int = 0, key: str | None = None) -> Any:
    """Shrink a webhook payload to what the processor needs."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in DROP_KEYS or (k.endswith("_url") and k not in KEEP_URLS) or (k == "url" and depth > 1):
                continue
            out[k] = compact(v, depth + 1, k)
        return out
    if isinstance(value, list):
        limit = MAX_COMMITS if key == "commits" else MAX_LIST
        return [compact(v, depth + 1) for v in value[:limit]]
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[: MAX_TEXT - 1] + "…"
    return value


def verify_signature(raw: bytes, signature: str | None, secret: str) -> bool:
    if not signature or not signature.startswith("sha256=") or not secret:
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def _raw_body(event: dict[str, Any], limit: int) -> bytes:
    body = event.get("body")
    if body is None:
        raise bad_request("Request body is required.", "invalid_body")
    if event.get("isBase64Encoded"):
        if len(body) > (limit * 4) // 3 + 8:
            raise ApiError(413, "payload_too_large", "Webhook payload is too large.")
        try:
            raw = base64.b64decode(body, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise bad_request("Request body is not valid base64.", "invalid_body") from exc
    else:
        raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    if len(raw) > limit:
        raise ApiError(413, "payload_too_large", "Webhook payload is too large.")
    return raw


def process(event: dict[str, Any]) -> dict:
    settings = get_settings()
    config = load_config()
    if not config.webhooks_enabled:
        raise unavailable("GitHub webhooks are not configured.")
    raw = _raw_body(event, settings.max_webhook_bytes)
    if not verify_signature(raw, header(event, "x-hub-signature-256"), config.webhook_secret):
        log(logger, logging.WARNING, "webhook signature invalid")
        raise unauthorized("Invalid webhook signature.", "invalid_signature")
    name = (header(event, "x-github-event") or "").strip()
    delivery = (header(event, "x-github-delivery") or "").strip()
    if not EVENT_RE.match(name) or not DELIVERY_RE.match(delivery):
        raise bad_request("Missing GitHub event headers.", "invalid_headers")
    if name == "ping":
        return json_response(200, {"success": True, "status": "pong"})
    if name not in SUPPORTED_EVENTS:
        log(logger, logging.INFO, "webhook ignored", github_event=name, delivery_id=delivery)
        return json_response(202, {"success": True, "status": "ignored"})
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise bad_request("Webhook body must be JSON.", "invalid_json") from exc
    if not isinstance(payload, dict):
        raise bad_request("Webhook body must be a JSON object.", "invalid_json")
    installation_id = (payload.get("installation") or {}).get("id")
    repo_id = (payload.get("repository") or {}).get("id")
    message: dict[str, Any] = {
        "kind": "webhook",
        "event": name,
        "delivery_id": delivery,
        "installation_id": installation_id,
        "payload": compact(payload),
    }
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False)
    if len(body.encode("utf-8")) > MAX_QUEUE_BYTES:
        # Too large for SQS even after compaction: fall back to a resync of the repository.
        body = json.dumps(
            {
                "kind": "resync",
                "event": name,
                "delivery_id": delivery,
                "installation_id": installation_id,
                "repo_id": repo_id,
            },
            separators=(",", ":"),
        )
    db.sqs_client().send_message(QueueUrl=settings.github_queue_url, MessageBody=body)
    log(
        logger,
        logging.INFO,
        "webhook accepted",
        github_event=name,
        delivery_id=delivery,
        installation_id=installation_id,
        bytes=len(raw),
    )
    return json_response(202, {"success": True, "status": "accepted"})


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
        logger.exception("unexpected webhook failure", extra={"fields": {"request_id": request_id}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
