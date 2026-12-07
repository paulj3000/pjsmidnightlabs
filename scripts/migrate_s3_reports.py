#!/usr/bin/env python3
"""Import legacy S3 agent reports into Pjs Midnight Labs V2 (optional, one-off).

Legacy reports live at ``s3://<bucket>/agents/{project}/{agent}/{file}.json``.
This script only *reads* them (ListBucket + GetObject); it never modifies or
deletes anything in S3.

Safety:
  * Dry-run is the default. Nothing is written unless ``--apply`` is given.
  * Reports are imported into one explicitly selected account (``--account-id``),
    which must exist; ``--expected-email`` adds a second check.
  * Message IDs are derived deterministically from the S3 key + ETag and the
    historical timestamp, so re-running never creates duplicates.

Examples:
  python scripts/migrate_s3_reports.py --account-id acct_... --region us-east-1
  python scripts/migrate_s3_reports.py --account-id acct_... --expected-email me@example.com --apply
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

KEY_RE = re.compile(r"^agents/([^/]+)/([^/]+)/([^/]+\.json)$")
MAX_OBJECT_BYTES = 2_000_000
MAX_DATA_JSON_BYTES = 300_000
TIMESTAMP_FIELDS = ("updated", "updated_at", "timestamp", "finished_at", "since", "created_at")
MESSAGE_FIELDS = ("message", "said", "summary", "note")


@dataclass
class Stats:
    scanned: int = 0
    matched: int = 0
    converted: int = 0
    imported: int = 0
    duplicates: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def _first_line(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def parse_timestamp(report: dict[str, Any], fallback: datetime) -> datetime:
    from shared.timeutil import parse_iso

    for name in TIMESTAMP_FIELDS:
        value = report.get(name)
        if isinstance(value, str) and value.strip():
            try:
                return parse_iso(value)
            except ValueError:
                continue
        if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
            seconds = value / 1000 if value > 1e11 else value
            try:
                return datetime.fromtimestamp(seconds, tz=fallback.tzinfo)
            except (OverflowError, OSError, ValueError):
                continue
    return fallback


def convert_report(
    key: str,
    etag: str,
    last_modified: datetime,
    report: Any,
    account_id: str,
    bucket: str,
    max_message: int = 8192,
    max_agent: int = 128,
) -> dict[str, Any]:
    """Convert one legacy report into a V2 queue envelope (source=legacy-s3)."""
    from shared.ids import deterministic_ulid
    from shared.timeutil import iso

    match = KEY_RE.match(key)
    if not match:
        raise ValueError("key does not match agents/{project}/{agent}/{file}.json")
    if not isinstance(report, dict):
        raise ValueError("report is not a JSON object")
    project, path_agent, filename = match.groups()

    agent = report.get("agent") if isinstance(report.get("agent"), str) and report["agent"].strip() else path_agent
    agent = agent.strip()[:max_agent]
    timestamp = parse_timestamp(report, last_modified)

    message = None
    for name in MESSAGE_FIELDS:
        value = report.get(name)
        if isinstance(value, str) and value.strip():
            message = _first_line(value, max_message)
            break
    ticket = report.get("ticket") or report.get("code")
    status = report.get("status") or report.get("state")
    if message is None:
        parts = [str(p) for p in (ticket, status) if p]
        message = " — ".join(parts) if parts else f"Legacy report {filename}"

    data: dict[str, Any] = {k: v for k, v in report.items() if k != "agent"}
    data.setdefault("project", project)
    if ticket is not None:
        data.setdefault("ticket", ticket)
    if status is not None:
        data.setdefault("status", status)
    data["legacy"] = {"s3_key": key, "etag": etag, "imported_from": "s3"}

    encoded = json.dumps(data, default=str, ensure_ascii=False)
    if len(encoded.encode()) > MAX_DATA_JSON_BYTES:
        for bulky in ("activity", "said", "log", "logs"):
            if bulky in data:
                data[bulky] = f"[omitted during import: field larger than {MAX_DATA_JSON_BYTES} bytes]"
        encoded = json.dumps(data, default=str, ensure_ascii=False)
        if len(encoded.encode()) > MAX_DATA_JSON_BYTES:
            raise ValueError("report data too large to import")
    data = json.loads(encoded)

    return {
        "schema_version": 1,
        "message_id": deterministic_ulid(timestamp, f"s3://{bucket}/{key}@{etag}"),
        "account_id": account_id,
        "api_key_id": None,
        "received_at": iso(timestamp),
        "agent": agent,
        "message": message,
        "data": data,
        "source": "legacy-s3",
        "legacy_s3_key": key,
    }


def iter_reports(s3, bucket: str, prefix: str):
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        yield from page.get("Contents", [])


def run(args: argparse.Namespace, s3=None, out=sys.stdout) -> Stats:
    import boto3

    from accounts.service import effective_limits, get_account
    from processor.store import PermanentError, TransientError, store_message, validate_envelope
    from shared.config import get_settings
    from shared.ids import ACCOUNT_ID_RE

    if not ACCOUNT_ID_RE.match(args.account_id):
        raise SystemExit("--account-id must look like acct_<32 hex characters>")
    settings = get_settings()
    account = get_account(args.account_id, consistent=True)
    if not account:
        raise SystemExit(f"Account {args.account_id} does not exist in table {settings.accounts_table}.")
    if args.expected_email and (account.get("email") or "").lower() != args.expected_email.lower():
        raise SystemExit("--expected-email does not match the selected account. Aborting.")
    limits = effective_limits(account, settings)

    s3 = s3 or boto3.client("s3", region_name=args.region)
    stats = Stats()
    mode = "APPLY" if args.apply else "DRY RUN"
    print(f"[{mode}] s3://{args.bucket}/{args.prefix} -> account {args.account_id}", file=out)
    for obj in iter_reports(s3, args.bucket, args.prefix):
        stats.scanned += 1
        key = obj["Key"]
        if not KEY_RE.match(key):
            continue
        stats.matched += 1
        if args.limit and stats.matched > args.limit:
            break
        if obj.get("Size", 0) > MAX_OBJECT_BYTES:
            stats.skipped += 1
            stats.errors.append(f"{key}: larger than {MAX_OBJECT_BYTES} bytes")
            continue
        try:
            resp = s3.get_object(Bucket=args.bucket, Key=key)
            with resp["Body"] as body:
                report = json.loads(body.read(MAX_OBJECT_BYTES + 1))
            envelope = convert_report(
                key,
                obj.get("ETag", "").strip('"'),
                obj["LastModified"],
                report,
                args.account_id,
                args.bucket,
                settings.max_message_length,
                settings.max_agent_name_length,
            )
            validate_envelope(envelope, settings)
        except (ValueError, PermanentError) as exc:
            stats.skipped += 1
            stats.errors.append(f"{key}: {exc}")
            continue
        stats.converted += 1
        if not args.apply:
            if args.verbose:
                print(f"  would import {key} as {envelope['agent']} @ {envelope['received_at']}", file=out)
            continue
        try:
            result = store_message(envelope, settings, limits["max_agents"])
        except (PermanentError, TransientError) as exc:
            stats.skipped += 1
            stats.errors.append(f"{key}: {exc}")
            continue
        if result.duplicate:
            stats.duplicates += 1
        else:
            stats.imported += 1
        if args.verbose:
            state = "duplicate" if result.duplicate else "imported"
            print(f"  {state} {key}", file=out)

    print(
        f"scanned={stats.scanned} matched={stats.matched} converted={stats.converted} "
        f"imported={stats.imported} duplicates={stats.duplicates} skipped={stats.skipped}",
        file=out,
    )
    for err in stats.errors[:50]:
        print(f"  skipped: {err}", file=out)
    if not args.apply:
        print("Dry run only. Re-run with --apply to import.", file=out)
    return stats


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import legacy S3 agent reports into Pjs Midnight Labs V2.")
    parser.add_argument("--account-id", required=True, help="Destination account (acct_...). Must already exist.")
    parser.add_argument("--expected-email", help="Abort unless the account's email matches (safety check).")
    parser.add_argument("--bucket", default="pjsmidnightlabs")
    parser.add_argument("--prefix", default="agents/")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION"))
    parser.add_argument("--environment", default="prod", help="Stack environment (table suffix for non-prod).")
    parser.add_argument("--apply", action="store_true", help="Actually write to DynamoDB (default: dry run).")
    parser.add_argument("--limit", type=int, default=0, help="Process at most N reports (0 = all).")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    suffix = "" if args.environment == "prod" else f"-{args.environment}"
    for var, base in (
        ("ACCOUNTS_TABLE", "pml-accounts"),
        ("API_KEYS_TABLE", "pml-api-keys"),
        ("AGENTS_TABLE", "pml-agents"),
        ("MESSAGES_TABLE", "pml-messages"),
    ):
        os.environ.setdefault(var, base + suffix)
    return args


if __name__ == "__main__":
    run(parse_args())
