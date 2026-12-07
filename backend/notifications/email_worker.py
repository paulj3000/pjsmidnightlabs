"""Email worker (scheduled): sends queued immediate emails every minute and the daily summaries once a day.

Entry point ``handler``: ``{"mode": "daily_summary"}`` (daily EventBridge rule) builds and sends the summaries
of previous days; anything else (every-minute rule) drains the immediate queue. This is the only function that
needs ``ses:SendEmail`` (scoped to ``PML_EMAIL_IDENTITY_ARN``).

Delivery semantics: **at most once per queued email**. A queue entry is leased with a conditional write; the
entry is marked ``send_started_at`` before the SES call. If the worker dies after that mark, the next run
records the delivery as ``unknown`` instead of sending again (a missed email is preferred over a duplicate).
Known transient SES errors (throttling, service errors) are retried up to ``MAX_SEND_ATTEMPTS`` with backoff.

Before sending, every email passes: the account's current settings (still enabled, type still selected),
duplicate suppression (same type + dedupe key/title inside 6 hours) and the hourly/daily rate limits.
Everything ends in the delivery history (``EMAILLOG#``); no address or SES error message is logged.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from shared import db
from shared.logs import get_logger, log
from shared.timeutil import iso, now

from . import email
from .email_adapter import EmailSendError, get_adapter

logger = get_logger("notifications.email")

MAX_SEND_ATTEMPTS = 3
LEASE_SECONDS = 300
BATCH = 50
MAX_SUMMARY_ITEMS = 200
SEVERITY_LABEL = {"info": "Info", "warning": "Warning", "critical": "Critical"}


def _later(seconds: int) -> str:
    return iso(now() + timedelta(seconds=seconds))


def _subject(text: str) -> str:
    clean = "".join(ch if ch.isprintable() else " " for ch in text).strip()
    return clean[:180] or "Notification"


def _link(path: str | None, config: dict[str, Any]) -> str | None:
    if not path:
        return None
    if path.startswith("https://"):
        return path
    if path.startswith("/") and not path.startswith("//") and config.get("app_base_url"):
        return config["app_base_url"] + path
    return None


def _body(entry: dict[str, Any], config: dict[str, Any]) -> str:
    lines = [
        f"{SEVERITY_LABEL.get(entry.get('severity') or 'info', 'Info')}: {entry.get('title') or ''}",
        "",
    ]
    if entry.get("body"):
        lines += [str(entry["body"]), ""]
    label = email.EMAIL_TYPE_LABELS.get(entry.get("type") or "")
    if label:
        lines.append(f"Type: {label}")
    link = _link(entry.get("link"), config)
    if link:
        lines.append(f"Open: {link}")
    lines += [
        "",
        "You receive this because email notifications are enabled for your PJS Midnight Labs account.",
        "Change or turn them off in Settings > Notifications > Email.",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- immediate queue


def _claim(entry: dict[str, Any]) -> dict[str, Any] | None:
    at_iso = iso(now())
    expires = _later(LEASE_SECONDS)
    try:
        resp = db.platform_table().update_item(
            Key={"pk": entry["pk"], "sk": entry["sk"]},
            UpdateExpression="SET lease_until = :exp, gsi1sk = :gs ADD attempts :one",
            ConditionExpression="attribute_exists(sk) AND (attribute_not_exists(lease_until) OR lease_until <= :now)",
            ExpressionAttributeValues={
                ":exp": expires,
                ":now": at_iso,
                ":one": 1,
                ":gs": f"{expires}#{entry['account_id']}#{entry['sk'][len(email.QUEUE_PREFIX) :]}",
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise
    return resp.get("Attributes")


def _delete(item: dict[str, Any]) -> None:
    db.platform_table().delete_item(Key={"pk": item["pk"], "sk": item["sk"]})


def _mark_send_started(item: dict[str, Any]) -> None:
    db.platform_table().update_item(
        Key={"pk": item["pk"], "sk": item["sk"]},
        UpdateExpression="SET send_started_at = :at, guards_passed = :t",
        ExpressionAttributeValues={":at": iso(now()), ":t": True},
    )


def _reschedule(item: dict[str, Any], delay: int) -> None:
    due = _later(delay)
    db.platform_table().update_item(
        Key={"pk": item["pk"], "sk": item["sk"]},
        UpdateExpression="SET gsi1sk = :gs, lease_until = :due REMOVE send_started_at",
        ExpressionAttributeValues={
            ":gs": f"{due}#{item['account_id']}#{item['sk'][len(email.QUEUE_PREFIX) :]}",
            ":due": due,
        },
    )


def send_one(item: dict[str, Any], config: dict[str, Any]) -> str:
    """Process one claimed queue entry. Returns the delivery status recorded."""
    account_id = item["account_id"]
    kind = item.get("kind") or "immediate"
    subject = _subject(f"[PJS Midnight Labs] {item.get('title') or 'Notification'}")
    settings = email.settings_for_send(account_id)
    recipient = settings.get("recipient")

    def finish(status: str, reason: str | None = None, message_id: str | None = None) -> str:
        email.record_delivery(
            account_id,
            kind=kind,
            status=status,
            subject=subject,
            recipient=recipient,
            reason=reason,
            entry=item,
            message_id=message_id,
        )
        _delete(item)
        return status

    if item.get("send_started_at"):
        return finish("unknown", "the worker stopped during a previous send; not resent to avoid a duplicate")
    if email.status_of(settings, config) != "enabled":
        return finish("skipped", f"email is {email.status_of(settings, config)}")
    if kind != "test":
        if item.get("type") not in settings["types"]:
            return finish("skipped", "type no longer selected")
        eff = email.effective(settings, item.get("project_id"))
        if eff is None:
            return finish("skipped", "email turned off for this project")
    if not item.get("guards_passed"):  # a retry after a transient SES error already passed them
        epoch = int(now().timestamp())
        if kind != "test":
            dup_key = f"{item.get('type')}|{item.get('dedupe_hash') or item.get('title')}"
            if not email.claim_duplicate_window(account_id, dup_key, epoch):
                return finish("suppressed", "duplicate within 6 hours")
        limit = email.claim_rate_slot(account_id)
        if limit:
            return finish("suppressed", f"rate limit reached ({limit.replace('_', ' ')})")
    _mark_send_started(item)
    try:
        message_id = get_adapter().send(
            sender=config["sender"],
            identity_arn=config["identity_arn"],
            to=recipient,
            subject=subject,
            text=_body(item, config),
        )
    except EmailSendError as exc:
        attempts = int(item.get("attempts", 1))
        if exc.transient and attempts < MAX_SEND_ATTEMPTS:
            _reschedule(item, 60 * (2 ** (attempts - 1)))
            log(logger, logging.WARNING, "email send deferred", code=exc.code, attempt=attempts)
            return "retry"
        log(logger, logging.WARNING, "email send failed", code=exc.code)
        return finish("failed", f"SES error {exc.code}")
    return finish("sent", None, message_id)


def drain(limit: int = BATCH) -> dict[str, int]:
    config = email.owner_config()
    counts: dict[str, int] = {}
    if not config["configured"]:
        return {"not_configured": 1}
    at = iso(now())
    for shard in range(email.DUE_SHARDS):
        resp = db.platform_table().query(
            IndexName="gsi1",
            KeyConditionExpression=Key("gsi1pk").eq(f"EMAILDUE#{shard}") & Key("gsi1sk").lt(at),
            ScanIndexForward=True,
            Limit=limit,
        )
        for entry in resp.get("Items", []):
            parts = str(entry.get("gsi1sk", "")).split("#")
            if len(parts) != 3 or entry.get("account_id") != parts[1]:
                continue
            item = email.get_queue_item(parts[1], email.QUEUE_PREFIX + parts[2])
            claimed = _claim(item) if item else None
            if not claimed:
                continue
            try:
                status = send_one(claimed, config)
            except Exception as exc:  # one bad entry must not stop the worker
                status = "error"
                log(logger, logging.WARNING, "email entry failed", error=type(exc).__name__)
            counts[status] = counts.get(status, 0) + 1
    return counts


# ---------------------------------------------------------------- daily summary


def _summary_text(account_id: str, day: str, entries: list[dict[str, Any]], config: dict[str, Any]) -> str:
    lines = [f"Notifications summary for {day[:4]}-{day[4:6]}-{day[6:]} (UTC): {len(entries)} item(s)", ""]
    for sev in ("critical", "warning", "info"):
        group = [e for e in entries if e.get("severity") == sev]
        if not group:
            continue
        lines.append(f"{SEVERITY_LABEL[sev]} ({len(group)})")
        for e in group[:50]:
            label = email.EMAIL_TYPE_LABELS.get(e.get("type") or "", e.get("type") or "")
            link = _link(e.get("link"), config)
            lines.append(f"- [{label}] {e.get('title') or ''}" + (f"  {link}" if link else ""))
        if len(group) > 50:
            lines.append(f"- ... and {len(group) - 50} more")
        lines.append("")
    lines += [
        "You receive this daily summary because email notifications are enabled for your account.",
        "Change or turn them off in Settings > Notifications > Email.",
    ]
    return "\n".join(lines)


def send_summary(account_id: str, day: str, config: dict[str, Any]) -> str:
    table = db.platform_table()
    pk = email.partition(account_id)
    marker_key = {"pk": pk, "sk": f"{email.SUM_DAY_PREFIX}{day}"}
    # Claim the marker (conditional): a concurrent or repeated run of the daily job sends nothing twice.
    try:
        resp = table.update_item(
            Key=marker_key,
            UpdateExpression="SET send_started_at = if_not_exists(send_started_at, :at), claimed = :t",
            ConditionExpression="attribute_exists(sk) AND attribute_not_exists(claimed)",
            ExpressionAttributeValues={":at": iso(now()), ":t": True},
            ReturnValues="ALL_OLD",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return "already_claimed"
        raise
    del resp
    entries_resp = table.query(
        KeyConditionExpression=Key("pk").eq(pk) & Key("sk").begins_with(f"{email.SUM_ITEM_PREFIX}{day}#"),
        Limit=MAX_SUMMARY_ITEMS,
    )
    entries = [e for e in entries_resp.get("Items", []) if e.get("account_id") == account_id]
    settings = email.settings_for_send(account_id)
    recipient = settings.get("recipient")
    subject = _subject(f"[PJS Midnight Labs] Daily notifications summary ({len(entries)})")
    status, reason, message_id = "sent", None, None
    if not entries:
        status, reason = "skipped", "nothing to summarise"
    elif email.status_of(settings, config) != "enabled":
        status, reason = "skipped", f"email is {email.status_of(settings, config)}"
    else:
        limit = email.claim_rate_slot(account_id)
        if limit:
            status, reason = "suppressed", f"rate limit reached ({limit.replace('_', ' ')})"
        else:
            try:
                message_id = get_adapter().send(
                    sender=config["sender"],
                    identity_arn=config["identity_arn"],
                    to=recipient,
                    subject=subject,
                    text=_summary_text(account_id, day, entries, config),
                )
            except EmailSendError as exc:
                status, reason = "failed", f"SES error {exc.code}"
                log(logger, logging.WARNING, "summary send failed", code=exc.code)
    email.record_delivery(
        account_id,
        kind="daily_summary",
        status=status,
        subject=subject,
        recipient=recipient,
        reason=reason,
        message_id=message_id,
        count=len(entries),
    )
    with table.batch_writer() as batch:
        for e in entries:
            batch.delete_item(Key={"pk": e["pk"], "sk": e["sk"]})
    table.delete_item(Key=marker_key)
    return status


def daily_summaries(limit: int = 200) -> dict[str, int]:
    config = email.owner_config()
    if not config["configured"]:
        return {"not_configured": 1}
    today = now().strftime("%Y%m%d")
    counts: dict[str, int] = {}
    for shard in range(email.DUE_SHARDS):
        resp = db.platform_table().query(
            IndexName="gsi1",
            KeyConditionExpression=Key("gsi1pk").eq(f"EMAILSUM#{shard}") & Key("gsi1sk").lt(today),
            ScanIndexForward=True,
            Limit=limit,
        )
        for marker in resp.get("Items", []):
            parts = str(marker.get("gsi1sk", "")).split("#")
            if len(parts) != 2 or marker.get("account_id") != parts[1]:
                continue
            try:
                status = send_summary(parts[1], parts[0], config)
            except Exception as exc:
                status = "error"
                log(logger, logging.WARNING, "summary failed", error=type(exc).__name__)
            counts[status] = counts.get(status, 0) + 1
    return counts


def handler(event: Any = None, context: Any = None) -> dict[str, Any]:
    mode = (event or {}).get("mode") if isinstance(event, dict) else None
    if mode == "daily_summary":
        return {"daily_summary": daily_summaries()}
    return {"immediate": drain()}
