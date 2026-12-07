"""Execution events and logs: host ingestion, the dashboard log viewer and plain-text log downloads.

Storage: ``ACCT#<a>#JOBLOG#<job_id>`` / ``EV#<attempt:04d>#<seq:08d>`` (idempotent conditional put, TTL
``log_retention_days``). The per-attempt byte budget (``min(MAX_LOG_BYTES_PER_ATTEMPT, limits.max_output_bytes)``)
is reserved on the attempt record with a conditional update before events are written; events that do not fit
are dropped and one ``truncated`` event is written instead. Messages and ``data`` are redacted again on the server
(the host already redacts) and once more when read.

The viewer pages with an opaque ``after`` cursor that carries the job id and the last sort key; it is only
accepted for the same job, so it can never address another job's (or account's) partition. Log text is
untrusted output: it is returned as plain data and never interpreted.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from qa.common import Issues, body_object
from shared import db
from shared.config import get_settings as platform_settings
from shared.errors import bad_request, unavailable
from shared.ids import ulid
from shared.pagination import decode_cursor, encode_cursor
from shared.responses import ok
from shared.timeutil import iso, parse_iso

from . import bridge, jobstore, keys
from .claims import leased_job, stale_lease
from .clock import now
from .common import (
    LEASED_STATUSES,
    LOG_LEVELS,
    LOG_STREAMS,
    MAX_EVENT_MESSAGE,
    MAX_EVENTS_PER_REQUEST,
    MAX_LOG_BYTES_PER_ATTEMPT,
    TERMINAL_STATUSES,
)
from .redaction import redact_text, redact_value

MAX_SEQ = 99_999_999
MAX_DATA_BYTES = 2048
MAX_PAGE = 500
SCAN_BUDGET = 2000
MAX_EXPORT_EVENTS = 20000
DOWNLOAD_EXPIRY_SECONDS = 300
EVENT_SK_RE = re.compile(r"^EV#\d{4}#\d{8}$")
TRUNCATED_MESSAGE = "Log output truncated: the per-attempt log limit was reached; later output was not stored."


# ---------------------------------------------------------------- ingestion (host)


def _event(entry: Any, idx: int, issues: Issues) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        issues.add(f"events[{idx}]", "must be an object")
        return None
    unknown = set(entry) - {"seq", "at", "stream", "level", "message", "stage", "data"}
    if unknown:
        issues.add(f"events[{idx}].{sorted(unknown)[0][:32]}", "unknown field")
        return None
    seq = entry.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= MAX_SEQ:
        issues.add(f"events[{idx}].seq", f"must be an integer between 0 and {MAX_SEQ}")
        return None
    try:
        at = iso(parse_iso(entry.get("at")))
    except (TypeError, ValueError):
        issues.add(f"events[{idx}].at", "must be an ISO-8601 timestamp")
        return None
    stream = entry.get("stream")
    level = entry.get("level", "info")
    if stream not in LOG_STREAMS:
        issues.add(f"events[{idx}].stream", "must be one of: " + ", ".join(LOG_STREAMS))
        return None
    if level not in LOG_LEVELS:
        issues.add(f"events[{idx}].level", "must be one of: " + ", ".join(LOG_LEVELS))
        return None
    message = entry.get("message")
    if not isinstance(message, str):
        issues.add(f"events[{idx}].message", "must be a string")
        return None
    truncated = len(message) > MAX_EVENT_MESSAGE
    message = redact_text(message[:MAX_EVENT_MESSAGE])
    stage = entry.get("stage")
    if stage is not None and (not isinstance(stage, str) or len(stage) > 64):
        issues.add(f"events[{idx}].stage", "must be a string of at most 64 characters")
        return None
    data_json = None
    if entry.get("data") is not None:
        data = entry["data"]
        try:
            raw = json.dumps(data, separators=(",", ":"))
        except (TypeError, ValueError):
            raw = None
        if not isinstance(data, dict) or raw is None or len(raw) > MAX_DATA_BYTES:
            issues.add(f"events[{idx}].data", f"must be an object of at most {MAX_DATA_BYTES} bytes")
            return None
        data_json = json.dumps(redact_value(data), separators=(",", ":"))
    out = {"seq": seq, "at": at, "stream": stream, "level": level, "message": message, "stage": stage}
    if data_json:
        out["data_json"] = data_json
    if truncated:
        out["message_truncated"] = True
    out["bytes"] = len(message.encode("utf-8")) + len(data_json or "")
    return out


def _existing(pk: str, sks: list[str]) -> set[str]:
    found: set[str] = set()
    table = platform_settings().platform_table
    for start in range(0, len(sks), 100):
        request = {
            table: {"Keys": [{"pk": pk, "sk": sk} for sk in sks[start : start + 100]], "ProjectionExpression": "sk"}
        }
        for _ in range(5):
            resp = db.dynamodb().batch_get_item(RequestItems=request)
            found.update(i["sk"] for i in resp.get("Responses", {}).get(table, []))
            request = resp.get("UnprocessedKeys") or {}
            if not request:
                break
    return found


def _reserve(account_id: str, job_id: str, attempt: int, sizes: list[int], budget: int) -> tuple[int, bool]:
    """Reserve bytes for a prefix of ``sizes``. Returns (number of events that fit, truncation newly flagged)."""
    attempt_key = {"pk": jobstore.job_pk(account_id), "sk": keys.attempt_sk(job_id, attempt)}
    for _ in range(5):
        record = jobstore.attempt_item(account_id, job_id, attempt) or {}
        if record.get("log_truncated"):
            # Truncation is sticky: accepting later small events would leave a silent gap in the log.
            return 0, False
        used = int(record.get("log_bytes", 0))
        fit, total = 0, 0
        for size in sizes:
            if used + total + size > budget:
                break
            total += size
            fit += 1
        try:
            if total:
                db.platform_table().update_item(
                    Key=attempt_key,
                    UpdateExpression="SET log_bytes = :new",
                    ConditionExpression=(
                        "attribute_exists(sk) AND (attribute_not_exists(log_bytes) OR log_bytes = :old)"
                    ),
                    ExpressionAttributeValues={":new": used + total, ":old": used},
                )
            newly = False
            if fit < len(sizes) and not record.get("log_truncated"):
                try:
                    db.platform_table().update_item(
                        Key=attempt_key,
                        UpdateExpression="SET log_truncated = :t",
                        ConditionExpression="attribute_exists(sk) AND attribute_not_exists(log_truncated)",
                        ExpressionAttributeValues={":t": True},
                    )
                    newly = True
                except ClientError as exc:
                    if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                        raise
            return fit, newly
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
    return 0, False


def ingest_events(account_id: str, host_id: str, job_id: str, payload: Any) -> dict[str, Any]:
    from .claims import _lease_fields

    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("lease_id", "fence", "attempt", "events"):
            issues.add(str(key)[:64], "unknown field")
    lease_id, fence, attempt = _lease_fields(payload, issues, attempt=True)
    raw = payload.get("events")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_EVENTS_PER_REQUEST:
        issues.add("events", f"must be a list of 1 to {MAX_EVENTS_PER_REQUEST} events")
        raw = []
    events: list[dict[str, Any]] = []
    seen: set[int] = set()
    for idx, entry in enumerate(raw):
        event = _event(entry, idx, issues)
        if event is not None and event["seq"] not in seen:
            seen.add(event["seq"])
            events.append(event)
    issues.raise_if_any()
    job = leased_job(account_id, host_id, job_id)
    if (
        job.get("status") not in LEASED_STATUSES
        or job.get("lease_id") != lease_id
        or int(job.get("fence", 0)) != fence
        or int(job.get("attempt", 0)) != attempt
    ):
        raise stale_lease()
    pk = keys.joblog_partition(account_id, job_id)
    events.sort(key=lambda e: e["seq"])
    existing = _existing(pk, [keys.event_sk(attempt, e["seq"]) for e in events])
    fresh = [e for e in events if keys.event_sk(attempt, e["seq"]) not in existing]
    duplicates = len(events) - len(fresh)
    budget = MAX_LOG_BYTES_PER_ATTEMPT
    max_output = (job.get("limits") or {}).get("max_output_bytes")
    if max_output:
        budget = min(budget, int(max_output))
    fit, newly_truncated = _reserve(account_id, job_id, attempt, [e["bytes"] for e in fresh], budget)
    settings = bridge.get_settings(account_id)
    expires_at = int((now() + timedelta(days=int(settings.get("log_retention_days", 30)))).timestamp())
    accepted = 0
    table = db.platform_table()
    for event in fresh[:fit]:
        item = {
            "pk": pk,
            "sk": keys.event_sk(attempt, event["seq"]),
            "account_id": account_id,
            "job_id": job_id,
            "attempt": attempt,
            "expires_at": expires_at,
            **{k: v for k, v in event.items() if v is not None},
        }
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
            accepted += 1
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            duplicates += 1
    dropped = len(fresh) - fit
    if newly_truncated and dropped:
        first = fresh[fit]
        marker = {
            "pk": pk,
            "sk": keys.event_sk(attempt, first["seq"]),
            "account_id": account_id,
            "job_id": job_id,
            "attempt": attempt,
            "expires_at": expires_at,
            "seq": first["seq"],
            "at": first["at"],
            "stream": "event",
            "level": "warning",
            "stage": "truncated",
            "message": TRUNCATED_MESSAGE,
            "truncated": True,
            "bytes": 0,
        }
        try:
            table.put_item(Item=marker, ConditionExpression="attribute_not_exists(sk)")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
    stages = [e["stage"] for e in fresh[:fit] if e.get("stage")]
    if stages and stages[-1] != job.get("stage"):
        with contextlib.suppress(ClientError):
            table.update_item(
                Key={"pk": jobstore.job_pk(account_id), "sk": jobstore.job_sk(job_id)},
                UpdateExpression="SET stage = :s",
                ConditionExpression="lease_id = :l AND fence = :f",
                ExpressionAttributeValues={":s": stages[-1], ":l": lease_id, ":f": fence},
            )
    return {"accepted": accepted, "duplicates": duplicates, "dropped": dropped, "truncated": dropped > 0}


# ---------------------------------------------------------------- viewer (dashboard)


def public_event(item: dict[str, Any]) -> dict[str, Any]:
    data = None
    if item.get("data_json"):
        try:
            data = redact_value(json.loads(item["data_json"]))
        except ValueError:
            data = None
    return {
        "attempt": int(item.get("attempt", 0)),
        "seq": int(item.get("seq", 0)),
        "at": item.get("at"),
        "stream": item.get("stream"),
        "level": item.get("level"),
        "message": redact_text(str(item.get("message") or "")),
        "stage": item.get("stage"),
        "data": data,
        "truncated": bool(item.get("truncated") or item.get("message_truncated")),
    }


def _decode_after(raw: str | None, job_id: str) -> str | None:
    position = decode_cursor(raw, "jev")
    if position is None:
        return None
    if (
        not isinstance(position, dict)
        or position.get("j") != job_id
        or not isinstance(position.get("s"), str)
        or not EVENT_SK_RE.match(position["s"])
    ):
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    return position["s"]


def _encode_after(job_id: str, sk: str) -> str:
    return encode_cursor("jev", {"j": job_id, "s": sk})


def list_events(account_id: str, job_id: str, params: dict[str, str]) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id)
    issues = Issues()
    raw_limit = params.get("limit")
    limit = 200
    if raw_limit:
        if not raw_limit.isdigit() or not 1 <= int(raw_limit) <= MAX_PAGE:
            issues.add("limit", f"must be between 1 and {MAX_PAGE}")
        else:
            limit = int(raw_limit)
    attempt = params.get("attempt")
    if attempt and (not attempt.isdigit() or not 1 <= int(attempt) <= 9999):
        issues.add("attempt", "must be a positive integer")
    streams = [s for s in (params.get("stream") or "").split(",") if s]
    levels = [s for s in (params.get("level") or "").split(",") if s]
    if any(s not in LOG_STREAMS for s in streams):
        issues.add("stream", "must be one of: " + ", ".join(LOG_STREAMS))
    if any(s not in LOG_LEVELS for s in levels):
        issues.add("level", "must be one of: " + ", ".join(LOG_LEVELS))
    q = (params.get("q") or "").strip().lower()
    if len(q) > 200:
        issues.add("q", "must be at most 200 characters")
    issues.raise_if_any()
    after = _decode_after(params.get("after"), job["job_id"])
    prefix = f"{keys.EV}{int(attempt):04d}#" if attempt else keys.EV
    if after is not None and not after.startswith(prefix):
        after = None if after < prefix else after
    pk = keys.joblog_partition(account_id, job["job_id"])
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(prefix),
        "ScanIndexForward": True,
        "Limit": MAX_PAGE,
    }
    if after:
        kwargs["ExclusiveStartKey"] = {"pk": pk, "sk": after}
    items: list[dict[str, Any]] = []
    last_sk = after
    scanned = 0
    exhausted = False
    table = db.platform_table()
    while True:
        resp = table.query(**kwargs)
        page = resp.get("Items", [])
        stop = False
        for item in page:
            scanned += 1
            last_sk = item["sk"]
            if item.get("account_id") != account_id:
                continue
            if streams and item.get("stream") not in streams:
                continue
            if levels and item.get("level") not in levels:
                continue
            if q and q not in str(item.get("message") or "").lower() and q not in str(item.get("stage") or "").lower():
                continue
            items.append(item)
            if len(items) >= limit:
                stop = True
                break
        if stop:
            more = True
            break
        if "LastEvaluatedKey" not in resp:
            exhausted = True
            more = False
            break
        if scanned >= SCAN_BUDGET:
            more = True
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    if exhausted and items and last_sk == items[-1]["sk"]:
        more = False
    terminal = job.get("status") in TERMINAL_STATUSES or job.get("status") in ("interrupted", "recovery_required")
    return {
        "items": [public_event(i) for i in items],
        "after": _encode_after(job["job_id"], last_sk) if last_sk else params.get("after") or None,
        "more": more,
        "complete": bool(terminal and not more),
        "status": job.get("status"),
    }


# ---------------------------------------------------------------- download


def _bucket() -> str:
    bucket = os.environ.get("JOB_LOGS_BUCKET") or platform_settings().qa_evidence_bucket
    if not bucket:
        raise unavailable("Log storage is not configured.")
    return bucket


def export_key(account_id: str, job_id: str) -> str:
    return f"acct/{account_id}/jobs/{job_id}/export/log-{ulid().lower()}.txt"


def log_download(account_id: str, job_id: str) -> dict[str, Any]:
    job = jobstore.get_job(account_id, job_id)
    pk = keys.joblog_partition(account_id, job["job_id"])
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(keys.EV),
        "ScanIndexForward": True,
    }
    lines = [
        f"Job {job['job_id']} ({job.get('task_key') or job.get('task_id')}), status {job.get('status')}",
        "This log is untrusted program output. It is provided for reading only; never execute it.",
        "",
    ]
    count = 0
    table = db.platform_table()
    while count < MAX_EXPORT_EVENTS:
        resp = table.query(**kwargs)
        for item in resp.get("Items", []):
            if item.get("account_id") != account_id:
                continue
            event = public_event(item)
            stage = f" {event['stage']}" if event.get("stage") else ""
            head = f"{event['at']} [attempt {event['attempt']} #{event['seq']}]"
            lines.append(f"{head} {event['stream']}/{event['level']}{stage}: " + event["message"].replace("\r", ""))
            count += 1
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    body = ("\n".join(lines) + "\n").encode("utf-8")
    key = export_key(account_id, job["job_id"])
    s3 = db.s3_client()
    s3.put_object(
        Bucket=_bucket(),
        Key=key,
        Body=body,
        ContentType="text/plain; charset=utf-8",
        ServerSideEncryption="AES256",
    )
    url = s3.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": _bucket(),
            "Key": key,
            "ResponseContentDisposition": f'attachment; filename="{job["job_id"]}-log.txt"',
            "ResponseContentType": "text/plain; charset=utf-8",
        },
        ExpiresIn=DOWNLOAD_EXPIRY_SECONDS,
    )
    return {
        "url": url,
        "expires_at": iso(now() + timedelta(seconds=DOWNLOAD_EXPIRY_SECONDS)),
        "events": count,
        "bytes": len(body),
    }


# ---------------------------------------------------------------- routes


def list_events_route(ctx):
    return ok(list_events(ctx.account_id, ctx.path("jobId"), ctx.params))


def log_download_route(ctx):
    return ok(log_download(ctx.account_id, ctx.path("jobId")))


ROUTES: dict = {
    "GET /v1/jobs/{jobId}/events": list_events_route,
    "GET /v1/jobs/{jobId}/log-download": log_download_route,
}
