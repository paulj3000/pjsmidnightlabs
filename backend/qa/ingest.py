"""Automated QA report ingestion (API key auth, not JWT).

Routes (handled by one Lambda):

* ``POST /v1/qa/reports`` – submit a JSON report, an inline JUnit document, or a
  reference to a previously uploaded artifact (``upload_id``). Responds 202
  ``{report_id, status: "queued"}`` once the message is durably in the QA queue.
* ``POST /v1/qa/reports/uploads`` – get a pre-signed S3 POST for a large report.

Authentication, key revocation/expiry and the account-active check are exactly
those of ``POST /v1/report`` (shared code). The account id always comes from the
key; the raw API key never leaves this module and is never logged or queued.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import time
from datetime import timedelta
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from accounts.service import get_account
from authorizer.api_key import KeyContext, authenticate, header
from ingestion.handler import MAX_IDEMPOTENCY_KEY_LENGTH, _check_content_type, _claim_idempotency, _release_idempotency
from projects.service import project_exists
from shared import db
from shared.config import Settings, get_settings
from shared.errors import ApiError, bad_request, conflict, forbidden, not_found, too_many, unavailable
from shared.logs import get_logger, log
from shared.responses import error, json_response
from shared.timeutil import iso, now
from shared.validation import PROJECT_ID_RE, parse_json_body

from .common import Issues, is_id, new_id
from .junit import check_declarations
from .keys import qa_partition
from .report_model import FORMATS, REQUEST_FIELDS, validate_json_content, validate_meta

logger = get_logger("qa.ingest")
MESSAGE_SCHEMA_VERSION = 1
UPLOAD_SK = "UPLOAD#"
UPLOAD_EXPIRY_SECONDS = 600
UPLOAD_RECORD_TTL_SECONDS = 86400
MAX_UPLOAD_REQUEST_BYTES = 4096
SQS_SAFE_BYTES = 250 * 1024
ROUTE_REPORTS = "POST /v1/qa/reports"
ROUTE_UPLOADS = "POST /v1/qa/reports/uploads"


def upload_key(account_id: str, project_id: str, object_id: str) -> str:
    return f"acct/{account_id}/projects/{project_id}/qa-reports/{object_id}"


def upload_prefix(account_id: str, project_id: str) -> str:
    return f"acct/{account_id}/projects/{project_id}/qa-reports/"


# ---------------------------------------------------------------- request helpers


def _body(event: dict[str, Any], max_bytes: int, too_large_message: str) -> bytes:
    body = event.get("body")
    if body is None or body == "":
        raise bad_request("Request body is required.", "invalid_json")
    too_large = ApiError(413, "payload_too_large", too_large_message)
    if event.get("isBase64Encoded"):
        if len(body) > (max_bytes * 4) // 3 + 8:
            raise too_large
        try:
            raw = base64.b64decode(body, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise bad_request("Request body is not valid base64.", "invalid_body") from exc
    else:
        if isinstance(body, str) and len(body) > max_bytes:  # cheap pre-check (chars <= bytes)
            raise too_large
        raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    if len(raw) > max_bytes:
        raise too_large
    return raw


def _json_object(raw: bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise bad_request("Request body must be UTF-8 encoded JSON.", "invalid_json") from exc
    payload = parse_json_body(text)
    if not isinstance(payload, dict):
        raise bad_request("Request body must be a JSON object.", "invalid_body")
    return payload


def _require_active(key_ctx: KeyContext) -> None:
    account = get_account(key_ctx.account_id)
    if not account:
        raise forbidden("The account for this API key is not available.", "account_unavailable")
    if account.get("status", "active") != "active":
        raise forbidden("The account for this API key is suspended.", "account_suspended")


def resolve_project(key_ctx: KeyContext, requested: Any) -> str:
    """Project-scoped keys fix the project; unscoped keys must name a project of the key's account."""
    if requested is not None and (not isinstance(requested, str) or not PROJECT_ID_RE.match(requested)):
        raise ApiError(
            422,
            "validation_error",
            "The request failed validation.",
            [{"field": "project_id", "issue": "must be a project id (prj_...)"}],
        )
    if key_ctx.project_id:
        if requested not in (None, key_ctx.project_id):
            raise forbidden("This API key is restricted to a different project.", "key_project_mismatch")
        return key_ctx.project_id
    if requested is None:
        raise ApiError(
            422,
            "validation_error",
            "The request failed validation.",
            [{"field": "project_id", "issue": "required for API keys that are not scoped to a project"}],
        )
    if not project_exists(key_ctx.account_id, requested):
        # Same answer for "does not exist" and "belongs to another account" (no oracle).
        raise not_found("Project not found.")
    return requested


def _enforce_rate(key_ctx: KeyContext, settings: Settings, at) -> None:
    minute = int(at.timestamp() // 60)
    try:
        db.accounts_table().update_item(
            Key={"pk": f"RATE#qa#{key_ctx.key_id}#{minute}"},
            UpdateExpression="ADD #c :one SET expires_at = if_not_exists(expires_at, :ttl)",
            ConditionExpression="attribute_not_exists(#c) OR #c < :limit",
            ExpressionAttributeNames={"#c": "count"},
            ExpressionAttributeValues={
                ":one": 1,
                ":limit": settings.qa_report_rate_limit_per_minute,
                ":ttl": (minute + 3) * 60,
            },
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            retry = max(1, 60 - int(at.timestamp()) % 60)
            raise too_many("QA report rate limit exceeded for this API key.", "rate_limited", retry) from exc
        raise


def _idempotency_key(event: dict[str, Any]) -> str | None:
    value = header(event, "idempotency-key")
    if value is None:
        return None
    value = value.strip()
    if not value or len(value) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise bad_request(
            f"Idempotency-Key must be 1-{MAX_IDEMPOTENCY_KEY_LENGTH} characters.", "invalid_idempotency_key"
        )
    # Separate namespace from /v1/report keys: the same header value can be reused across endpoints.
    return "qa:" + value


def _accepted(report_id: str, duplicate: bool = False) -> dict:
    body: dict[str, Any] = {"success": True, "report_id": report_id, "status": "queued"}
    if duplicate:
        body["duplicate"] = True
    return json_response(202, body)


# ---------------------------------------------------------------- uploads


def _claim_upload(account_id: str, project_id: str, upload_id: str, report_id: str, settings: Settings) -> str:
    """Bind an upload to this report (once). Returns the S3 key. The lookup is inside the caller's partition."""
    pk = qa_partition(account_id, project_id)
    try:
        resp = db.platform_table().update_item(
            Key={"pk": pk, "sk": UPLOAD_SK + upload_id},
            UpdateExpression="SET report_id = :r",
            ConditionExpression="attribute_exists(sk) AND account_id = :a AND project_id = :p "
            "AND attribute_not_exists(report_id) AND expires_at > :now",
            ExpressionAttributeValues={
                ":r": report_id,
                ":a": account_id,
                ":p": project_id,
                ":now": int(time.time()),
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            item = db.platform_table().get_item(Key={"pk": pk, "sk": UPLOAD_SK + upload_id}).get("Item")
            if item and item.get("account_id") == account_id and item.get("report_id"):
                raise conflict("This upload was already used by another report.", "upload_already_used") from exc
            raise not_found("Upload not found.") from exc
        raise
    key = resp["Attributes"]["s3_key"]
    if not key.startswith(upload_prefix(account_id, project_id)):
        raise not_found("Upload not found.")
    try:
        head = db.s3_client().head_object(Bucket=settings.qa_evidence_bucket, Key=key)
    except ClientError as exc:
        _unclaim_upload(account_id, project_id, upload_id)
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            raise bad_request("The upload has not been completed yet.", "upload_incomplete") from exc
        raise
    if int(head.get("ContentLength", 0)) > settings.qa_report_upload_max_bytes:
        _unclaim_upload(account_id, project_id, upload_id)
        raise ApiError(413, "payload_too_large", "The uploaded report is too large.")
    return key


def _unclaim_upload(account_id: str, project_id: str, upload_id: str) -> None:
    try:
        db.platform_table().update_item(
            Key={"pk": qa_partition(account_id, project_id), "sk": UPLOAD_SK + upload_id},
            UpdateExpression="REMOVE report_id",
            ConditionExpression="attribute_exists(sk)",
        )
    except (ClientError, BotoCoreError):
        log(logger, logging.WARNING, "upload unclaim failed", upload_id=upload_id)


def create_upload(event: dict[str, Any], settings: Settings) -> dict:
    _check_content_type(event)
    raw = _body(event, MAX_UPLOAD_REQUEST_BYTES, "Upload request body is too large.") if event.get("body") else b"{}"
    key_ctx = authenticate(header(event, "x-api-key"), settings.last_used_update_seconds)
    payload = _json_object(raw)
    unknown = sorted(set(payload) - {"project_id", "format", "content_length"})
    issues = Issues()
    for field in unknown:
        issues.add(str(field)[:64], "unknown field")
    fmt = payload.get("format")
    if fmt is not None and fmt not in FORMATS:
        issues.add("format", "must be one of: json, junit")
    length = payload.get("content_length")
    max_bytes = settings.qa_report_upload_max_bytes
    if length is not None and (isinstance(length, bool) or not isinstance(length, int) or not 1 <= length <= max_bytes):
        issues.add("content_length", f"must be between 1 and {settings.qa_report_upload_max_bytes} bytes")
    issues.raise_if_any()
    project_id = resolve_project(key_ctx, payload.get("project_id"))
    _require_active(key_ctx)
    if not settings.qa_evidence_bucket:
        raise unavailable("Report uploads are not configured.")
    at = now()
    _enforce_rate(key_ctx, settings, at)
    upload_id = new_id("upload")
    key = upload_key(key_ctx.account_id, project_id, upload_id)
    db.platform_table().put_item(
        Item={
            "pk": qa_partition(key_ctx.account_id, project_id),
            "sk": UPLOAD_SK + upload_id,
            "account_id": key_ctx.account_id,
            "project_id": project_id,
            "upload_id": upload_id,
            "s3_key": key,
            "api_key_id": key_ctx.key_id,
            "created_at": iso(at),
            "expires_at": int(at.timestamp()) + UPLOAD_RECORD_TTL_SECONDS,
        },
        ConditionExpression="attribute_not_exists(sk)",
    )
    post = db.s3_client().generate_presigned_post(
        Bucket=settings.qa_evidence_bucket,
        Key=key,
        Fields={"x-amz-server-side-encryption": "AES256"},
        Conditions=[
            ["content-length-range", 1, settings.qa_report_upload_max_bytes],
            {"x-amz-server-side-encryption": "AES256"},
        ],
        ExpiresIn=UPLOAD_EXPIRY_SECONDS,
    )
    log(logger, logging.INFO, "qa upload issued", account_id=key_ctx.account_id, api_key_id=key_ctx.key_id)
    return json_response(
        201,
        {
            "success": True,
            "upload_id": upload_id,
            "project_id": project_id,
            "max_bytes": settings.qa_report_upload_max_bytes,
            "upload": {
                "url": post["url"],
                "fields": post["fields"],
                "expires_at": iso(at + timedelta(seconds=UPLOAD_EXPIRY_SECONDS)),
            },
        },
    )


# ---------------------------------------------------------------- reports


def _validate(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Cheap structural validation at the edge. Returns (format, payload to queue)."""
    issues = Issues()
    for field in sorted(set(payload) - REQUEST_FIELDS, key=str):
        issues.add(str(field)[:64], "unknown field")
    fmt = payload.get("format")
    upload_id = payload.get("upload_id")
    has_xml = payload.get("junit_xml") is not None
    if fmt is None:
        fmt = "junit" if has_xml else "json"
    if fmt not in FORMATS:
        issues.add("format", "must be one of: json, junit")
        issues.raise_if_any()
    if upload_id is not None:
        if not is_id("upload", upload_id):
            issues.add("upload_id", "must be an upload id from POST /v1/qa/reports/uploads")
        for field in ("junit_xml", "suites", "results"):
            if payload.get(field) is not None:
                issues.add(field, "must not be sent together with upload_id")
    meta_payload = {k: v for k, v in payload.items() if k not in {"format", "junit_xml", "upload_id"}}
    validate_meta(meta_payload, issues, require_suite=not (upload_id and fmt == "json"))
    if upload_id is None and fmt == "junit":
        xml = payload.get("junit_xml")
        if not isinstance(xml, str) or not xml.strip():
            issues.add("junit_xml", "required for format junit")
        else:
            try:
                check_declarations(xml)
            except ValueError:
                issues.add("junit_xml", "DOCTYPE and ENTITY declarations are not allowed")
        for field in ("suites", "results"):
            if payload.get(field) is not None:
                issues.add(field, "not allowed with format junit")
    elif upload_id is None:
        if has_xml:
            issues.add("junit_xml", "only allowed with format junit")
        validate_json_content(payload, issues, payload.get("suite") if isinstance(payload.get("suite"), str) else None)
        if payload.get("suites") is None and payload.get("results") is None and payload.get("totals") is None:
            issues.add("results", "send results, suites or totals")
    issues.raise_if_any()
    return fmt, payload


def submit_report(event: dict[str, Any], settings: Settings) -> dict:
    _check_content_type(event)
    raw = _body(
        event,
        settings.qa_report_inline_max_bytes,
        f"Inline reports must be at most {settings.qa_report_inline_max_bytes} bytes. "
        "Use POST /v1/qa/reports/uploads for larger reports.",
    )
    key_ctx = authenticate(header(event, "x-api-key"), settings.last_used_update_seconds)
    payload = _json_object(raw)
    project_id = resolve_project(key_ctx, payload.get("project_id"))
    fmt, payload = _validate(payload)
    _require_active(key_ctx)

    received = now()
    report_id = new_id("report")
    idem = _idempotency_key(event)
    if idem is not None:
        existing = _claim_idempotency(key_ctx.account_id, idem, report_id, settings.idempotency_ttl_seconds, received)
        if existing:
            return _accepted(existing, duplicate=True)
    claimed_upload = None
    try:
        _enforce_rate(key_ctx, settings, received)
        envelope: dict[str, Any] = {
            "schema_version": MESSAGE_SCHEMA_VERSION,
            "kind": "qa_report",
            "message_id": report_id,
            "report_id": report_id,
            "account_id": key_ctx.account_id,
            "api_key_id": key_ctx.key_id,
            "project_id": project_id,
            "received_at": iso(received),
            "format": fmt,
        }
        upload_id = payload.get("upload_id")
        if upload_id:
            s3_key = _claim_upload(key_ctx.account_id, project_id, upload_id, report_id, settings)
            claimed_upload = upload_id
            envelope["upload"] = {"upload_id": upload_id, "s3_key": s3_key}
            envelope["payload"] = {k: v for k, v in payload.items() if k not in {"upload_id", "format"}}
        else:
            envelope["payload"] = {k: v for k, v in payload.items() if k != "format"}
        message = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False)
        if len(message.encode("utf-8")) > SQS_SAFE_BYTES:
            # JSON escaping can push an inline report past the SQS limit: spill the body to S3.
            s3_key = upload_key(key_ctx.account_id, project_id, report_id)
            db.s3_client().put_object(
                Bucket=settings.qa_evidence_bucket,
                Key=s3_key,
                Body=json.dumps(envelope.pop("payload"), ensure_ascii=False).encode("utf-8"),
                ServerSideEncryption="AES256",
                ContentType="application/json",
            )
            envelope["upload"] = {"s3_key": s3_key, "inline_spill": True}
            message = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False)
        db.sqs_client().send_message(
            QueueUrl=settings.qa_queue_url,
            MessageBody=message,
            MessageAttributes={
                "schema_version": {"DataType": "Number", "StringValue": str(MESSAGE_SCHEMA_VERSION)},
                "kind": {"DataType": "String", "StringValue": "qa_report"},
            },
        )
    except Exception:
        if idem:
            _release_idempotency(key_ctx.account_id, idem)
        if claimed_upload:
            _unclaim_upload(key_ctx.account_id, project_id, claimed_upload)
        raise
    log(
        logger,
        logging.INFO,
        "qa report accepted",
        report_id=report_id,
        account_id=key_ctx.account_id,
        api_key_id=key_ctx.key_id,
        format=fmt,
        bytes=len(raw),
    )
    return _accepted(report_id)


ROUTES = {ROUTE_REPORTS: submit_report, ROUTE_UPLOADS: create_upload}


def handler(event, context):
    event = event or {}
    request_id = (event.get("requestContext") or {}).get("requestId")
    started = time.monotonic()
    try:
        route = ROUTES.get(event.get("routeKey") or "")
        if route is None:
            raise not_found("Route not found.")
        return route(event, get_settings())
    except ApiError as err:
        level = logging.ERROR if err.status >= 500 else logging.INFO
        log(logger, level, "qa report rejected", code=err.code, status=err.status, request_id=request_id)
        return error(err, request_id)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else type(exc).__name__
        log(logger, logging.ERROR, "dependency failure", error_code=code, request_id=request_id)
        return error(unavailable(), request_id)
    except Exception:
        logger.exception("unexpected qa ingestion failure", extra={"fields": {"request_id": request_id}})
        return error(ApiError(500, "internal_error", "An unexpected error occurred."), request_id)
    finally:
        log(logger, logging.DEBUG, "qa ingestion finished", ms=int((time.monotonic() - started) * 1000))


__all__ = ["handler", "resolve_project", "upload_key", "upload_prefix"]
