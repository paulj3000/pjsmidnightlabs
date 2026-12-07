"""SQS consumer for automated QA reports (``kind: "qa_report"`` envelopes from ``qa.ingest``).

* Partial batch responses: only transiently failed records are returned in
  ``batchItemFailures``; permanently invalid ones (validation, bad XML, missing
  upload, unknown project) go to the QA dead-letter queue with ``failure_reason``.
* Idempotent: the report id comes from the envelope and the ``AREPORT#`` item is
  written last with ``attribute_not_exists``; a redelivery is a no-op.
* Account isolation: the account id comes only from the envelope (set by
  ingestion from the API key); the project is re-checked against that account,
  and an uploaded object must live under that account/project's S3 prefix.
* The test outcome is derived from the results only, never from the CI
  workflow conclusion.
"""

from __future__ import annotations

import contextlib
import json
import logging
from decimal import Decimal
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from accounts.service import get_account
from activity.service import record_activity
from projects.service import project_exists
from shared import db
from shared.config import Settings, get_settings
from shared.logs import get_logger, log
from shared.timeutil import iso, parse_iso

from .common import Issues, is_id
from .ingest import upload_prefix
from .junit import JUnitError, parse_junit
from .keys import AREPORT, ARESULT, ASUITE, qa_partition
from .report_model import (
    META_FIELDS,
    count,
    outcome,
    pass_rate,
    to_plain,
    validate_json_content,
    validate_meta,
)

logger = get_logger("qa.processor")


class PermanentError(Exception):
    """The message can never be processed (dead-lettered, not retried)."""


def _load_upload(env: dict[str, Any], settings: Settings) -> bytes:
    upload = env.get("upload") or {}
    key = upload.get("s3_key")
    if not isinstance(key, str) or not key.startswith(upload_prefix(env["account_id"], env["project_id"])):
        raise PermanentError("upload key does not belong to the account/project")
    if ".." in key:
        raise PermanentError("invalid upload key")
    try:
        obj = db.s3_client().get_object(Bucket=settings.qa_evidence_bucket, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404", "NotFound"}:
            raise PermanentError("uploaded report not found") from exc
        raise
    if int(obj.get("ContentLength", 0)) > settings.qa_report_upload_max_bytes:
        raise PermanentError("uploaded report is too large")
    data = obj["Body"].read(settings.qa_report_upload_max_bytes + 1)
    if len(data) > settings.qa_report_upload_max_bytes:
        raise PermanentError("uploaded report is too large")
    return data


def _json_doc(data: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(data.decode("utf-8"), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise PermanentError("uploaded report is not valid JSON") from exc
    if not isinstance(doc, dict):
        raise PermanentError("uploaded report must be a JSON object")
    return doc


def _raise_issues(issues: Issues) -> None:
    if issues:
        detail = "; ".join(f"{i['field']}: {i['issue']}" for i in issues[:3])
        raise PermanentError(f"validation failed: {detail}")


def normalize(env: dict[str, Any], settings: Settings) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return (report meta, suites with full result lists) for an envelope. Raises PermanentError."""
    fmt = env.get("format")
    if fmt not in ("json", "junit"):
        raise PermanentError("unknown report format")
    payload = env.get("payload")
    upload = env.get("upload")
    if upload and upload.get("inline_spill"):
        payload = _json_doc(_load_upload(env, settings))
        upload = None
    if not isinstance(payload, dict):
        payload = {}
    if upload:
        data = _load_upload(env, settings)
        if fmt == "json":
            doc = _json_doc(data)
            unknown = set(doc) - META_FIELDS - {"suites", "results"}
            if unknown:
                raise PermanentError("uploaded report has unknown fields")
            # Request fields win over fields inside the uploaded document.
            payload = {**doc, **{k: v for k, v in payload.items() if v is not None}}
        else:
            try:
                xml = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise PermanentError("uploaded JUnit XML is not UTF-8") from exc
            payload = {**payload, "junit_xml": xml}

    issues = Issues()
    meta = validate_meta({k: v for k, v in payload.items() if k in META_FIELDS}, issues)
    _raise_issues(issues)
    if fmt == "junit":
        try:
            parsed = parse_junit(payload.get("junit_xml"), max_bytes=settings.qa_report_upload_max_bytes)
        except JUnitError as exc:
            raise PermanentError(f"invalid JUnit XML: {exc}") from exc
        suites = parsed["suites"]
        meta.setdefault("duration_ms", parsed.get("duration_ms"))
        if "started_at" not in meta and parsed.get("started_at"):
            with contextlib.suppress(ValueError):
                meta["started_at"] = iso(parse_iso(parsed["started_at"]))
    else:
        suites = validate_json_content(payload, issues, meta.get("suite"))
        _raise_issues(issues)
    return {k: v for k, v in meta.items() if v is not None}, suites


def build_items(env: dict[str, Any], meta: dict[str, Any], suites: list[dict[str, Any]], settings: Settings):
    account_id, project_id, report_id = env["account_id"], env["project_id"], env["report_id"]
    pk = qa_partition(account_id, project_id)
    received = parse_iso(env["received_at"])
    expires_at = int(received.timestamp()) + settings.qa_report_retention_days * 86400
    all_results = [r for s in suites for r in s["results"]]
    client_totals = meta.pop("client_totals", None)
    if all_results:
        totals = count(all_results)
        mismatch = client_totals is not None and client_totals != totals
    else:
        totals = client_totals or {"total": 0, "passed": 0, "failed": 0, "skipped": 0, "errors": 0}
        mismatch = False
    cap = settings.qa_results_per_report_max
    truncated = len(all_results) > cap or len(suites) > 1000
    base = {
        "pk": pk,
        "account_id": account_id,
        "project_id": project_id,
        "report_id": report_id,
        "expires_at": expires_at,
    }
    suite_items: list[dict[str, Any]] = []
    result_items: list[dict[str, Any]] = []
    index = 0
    for sidx, suite in enumerate(suites[:1000]):
        item = {
            **base,
            "sk": f"{ASUITE}{report_id}#{sidx:04d}",
            "index": sidx,
            "name": suite["name"],
            "totals": count(suite["results"]),
        }
        if suite.get("duration_ms") is not None:
            item["duration_ms"] = suite["duration_ms"]
        suite_items.append(item)
        for result in suite["results"]:
            if index >= cap:
                break
            result_items.append(
                {**base, "sk": f"{ARESULT}{report_id}#{index:06d}", "index": index, "suite": suite["name"], **result}
            )
            index += 1
    report = {
        **base,
        "sk": AREPORT + report_id,
        **meta,
        "source_format": env["format"],
        "totals": totals,
        "pass_rate": pass_rate(totals),
        "outcome": outcome(totals),
        "received_at": env["received_at"],
        "artifacts": meta.get("artifacts", []),
        "results_truncated": truncated,
        "totals_mismatch": mismatch,
        "suite_count": len(suite_items),
        "result_count": len(result_items),
        "api_key_id": env.get("api_key_id"),
    }
    if isinstance(report.get("pass_rate"), float):
        report["pass_rate"] = Decimal(str(report["pass_rate"]))
    return report, suite_items, result_items


def _verify(env: dict[str, Any]) -> None:
    required = ("report_id", "account_id", "project_id", "received_at", "api_key_id")
    if env.get("kind") != "qa_report" or env.get("schema_version") != 1:
        raise PermanentError("unsupported envelope")
    for name in required:
        if not isinstance(env.get(name), str) or not env[name]:
            raise PermanentError(f"envelope missing {name}")
    if not is_id("report", env["report_id"]):
        raise PermanentError("invalid report id")
    try:
        parse_iso(env["received_at"])
    except ValueError as exc:
        raise PermanentError("invalid received_at") from exc
    account = get_account(env["account_id"])
    if not account:
        raise PermanentError("account does not exist")
    key = (
        db.api_keys_table()
        .get_item(Key={"key_id": env["api_key_id"]}, ProjectionExpression="key_id, account_id, project_id")
        .get("Item")
    )
    if not key or key.get("account_id") != env["account_id"]:
        raise PermanentError("api key does not belong to account")
    if key.get("project_id") and key["project_id"] != env["project_id"]:
        raise PermanentError("api key is scoped to another project")
    if not project_exists(env["account_id"], env["project_id"]):
        raise PermanentError("project does not exist in the account")


def _delete_upload(env: dict[str, Any], settings: Settings) -> None:
    upload = env.get("upload") or {}
    key = upload.get("s3_key")
    if isinstance(key, str) and key.startswith(upload_prefix(env["account_id"], env["project_id"])):
        try:
            db.s3_client().delete_object(Bucket=settings.qa_evidence_bucket, Key=key)
        except (ClientError, BotoCoreError):
            log(logger, logging.WARNING, "upload cleanup failed", report_id=env.get("report_id"))


def _activity(env: dict[str, Any], report: dict[str, Any]) -> None:
    totals = report["totals"]
    out = report["outcome"]
    label = {"passed": "passed", "failed": "failed", "no_tests": "ran no tests"}[out]
    summary = (
        f"{totals['passed']}/{totals['total']} passed, {totals['failed']} failed, "
        f"{totals['errors']} errors, {totals['skipped']} skipped"
    )
    if report.get("branch"):
        summary += f" on {report['branch']}"
    if report.get("commit_sha"):
        summary += f" @ {report['commit_sha'][:12]}"
    record_activity(
        env["account_id"],
        type="qa.automated_received",
        title=f"Automated tests {label}: {report.get('suite') or 'tests'}",
        severity="warning" if out == "failed" else "info",
        summary=summary,
        project_ids=[env["project_id"]],
        repo_name=report.get("repository"),
        actor=f"api-key:{env['api_key_id']}",
        url=report.get("build_url"),
        details={
            "report_id": env["report_id"],
            "outcome": out,
            "totals": totals,
            "branch": report.get("branch"),
            "commit_sha": report.get("commit_sha"),
            "workflow_conclusion": report.get("workflow_conclusion"),
        },
        occurred_at=parse_iso(env["received_at"]),
        dedupe_key=f"qa.automated_received:{env['report_id']}",
    )


def process(env: dict[str, Any], settings: Settings) -> bool:
    """Store one report. Returns False when it was already stored (redelivery)."""
    _verify(env)
    pk = qa_partition(env["account_id"], env["project_id"])
    table = db.platform_table()
    existing = table.get_item(Key={"pk": pk, "sk": AREPORT + env["report_id"]}, ConsistentRead=True).get("Item")
    if existing:
        _activity(env, to_plain(existing))
        _delete_upload(env, settings)
        return False
    meta, suites = normalize(env, settings)
    report, suite_items, result_items = build_items(env, meta, suites, settings)
    with table.batch_writer() as batch:
        for item in suite_items + result_items:
            batch.put_item(Item=item)
    try:
        table.put_item(Item=report, ConditionExpression="attribute_not_exists(sk)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        _delete_upload(env, settings)
        return False
    _activity(env, report)
    _delete_upload(env, settings)
    return True


def _dead_letter(record: dict[str, Any], reason: str, settings: Settings) -> bool:
    if not settings.qa_dlq_url:
        return False
    try:
        db.sqs_client().send_message(
            QueueUrl=settings.qa_dlq_url,
            MessageBody=record.get("body", "") or "{}",
            MessageAttributes={
                "failure_reason": {"DataType": "String", "StringValue": reason[:256]},
                "source_message_id": {"DataType": "String", "StringValue": record.get("messageId", "unknown")},
            },
        )
        return True
    except (ClientError, BotoCoreError):
        return False


def handler(event, context):
    settings = get_settings()
    failures: list[dict[str, str]] = []
    stats = {"stored": 0, "duplicates": 0, "dead_lettered": 0, "retry": 0}
    for record in (event or {}).get("Records", []):
        sqs_id = record.get("messageId", "")
        try:
            try:
                env = json.loads(record.get("body") or "")
            except ValueError as exc:
                raise PermanentError("body is not JSON") from exc
            if not isinstance(env, dict):
                raise PermanentError("body is not an object")
            if process(env, settings):
                stats["stored"] += 1
            else:
                stats["duplicates"] += 1
        except PermanentError as exc:
            if _dead_letter(record, str(exc), settings):
                stats["dead_lettered"] += 1
                log(logger, logging.WARNING, "qa report dead-lettered", sqs_message_id=sqs_id, reason=str(exc)[:256])
            else:
                failures.append({"itemIdentifier": sqs_id})
                stats["retry"] += 1
        except (ClientError, BotoCoreError) as exc:
            failures.append({"itemIdentifier": sqs_id})
            stats["retry"] += 1
            log(logger, logging.WARNING, "qa report will be retried", sqs_message_id=sqs_id, error=type(exc).__name__)
        except Exception:
            failures.append({"itemIdentifier": sqs_id})
            stats["retry"] += 1
            logger.exception("unexpected qa processing failure", extra={"fields": {"sqs_message_id": sqs_id}})
    log(logger, logging.INFO, "qa batch processed", **stats)
    return {"batchItemFailures": failures}


__all__ = ["PermanentError", "handler", "normalize", "process"]
