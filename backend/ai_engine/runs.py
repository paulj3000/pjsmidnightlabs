"""AI run records: enqueue (idempotent, concurrency-capped), read, list, finalize, stale-run sweeping.

Storage (``pk = ACCT#<account_id>#AIRUN``):

==================  ===============================================================================================
sk                  item
==================  ===============================================================================================
RUN#<run_id>        durable run record: feature, project, status, route, provider/model, simulated, prompt version,
                    validated output, usage, cost, provenance (context refs), links, error (TTL: run retention).
                    The validated output is stored as ``output_json``: a canonical JSON string, so it round-trips
                    exactly (DynamoDB maps drop ``null`` members and turn numbers into Decimals). Runs stored
                    before v0.6 fixes keep a legacy ``output`` map, which is still read
BODY#<run_id>       prompt and response bodies (redacted) for owner review (TTL: prompt retention, default 30 days).
                    Never logged; never returned by list endpoints
IDEM#<sha256>       idempotency key -> run id (24 h)
INFLIGHT            number of queued + running runs (per-account concurrency cap)
==================  ===============================================================================================

Status machine: ``queued -> running -> succeeded | failed`` (every transition conditional on the previous status, so
redelivered SQS messages and concurrent workers cannot run a run twice).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

from ai_api.config import get_ai_settings
from ai_engine import budgets, features, store
from ai_engine.errors import AiEngineError, concurrency_limit, feature_unknown, input_invalid
from ai_engine.schema import validate
from ai_engine.settings import ensure_ready, plain
from shared import db
from shared.config import get_settings as platform_settings
from shared.errors import ApiError, bad_request, not_found, unavailable
from shared.ids import is_ulid, ulid
from shared.logs import get_logger, log
from shared.pagination import decode_cursor, encode_cursor
from shared.timeutil import iso, now, parse_iso

logger = get_logger("ai_engine.runs")
RUN_ID_RE = re.compile(r"^airun_[0-9a-z]{26}$")
PROJECT_RE = re.compile(r"^prj_[0-9a-z]{26}$")
TERMINAL = ("succeeded", "failed")
ACTIVE = ("queued", "running")
TRIGGERS = ("user", "scheduled", "evaluation", "system")
IDEM_TTL_SECONDS = 86400
QUEUED_TIMEOUT = timedelta(minutes=30)
LEASE_SECONDS = 900
MAX_IDEM_KEY = 128
SWEEP_SCAN = 500
LIST_FIELDS = (
    "run_id",
    "feature",
    "project_id",
    "status",
    "trigger",
    "simulated",
    "label",
    "provider",
    "model",
    "route",
    "prompt",
    "usage",
    "cost",
    "error",
    "links",
    "created_at",
    "created_by",
    "started_at",
    "finished_at",
)


def partition(account_id: str) -> str:
    return f"ACCT#{account_id}#AIRUN"


def run_key(account_id: str, run_id: str) -> dict[str, str]:
    return {"pk": partition(account_id), "sk": f"RUN#{run_id}"}


def inflight_key(account_id: str) -> dict[str, str]:
    return {"pk": partition(account_id), "sk": "INFLIGHT"}


def encode_output(output: Any) -> str:
    """Canonical JSON of a validated output (stored verbatim; key order kept, nulls kept)."""
    return json.dumps(output, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def stored_output(item: dict[str, Any]) -> Any:
    """The run's output as validated: ``output_json`` (exact) or, for older runs, the legacy ``output`` map."""
    raw = item.get("output_json")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            logger.warning("ai run output_json unreadable", extra={"fields": {"run_id": item.get("run_id")}})
    return plain(item.get("output"))


def public_run(item: dict[str, Any], *, full: bool = True) -> dict[str, Any]:
    fields = LIST_FIELDS + (("output", "validation", "provenance", "context", "input", "attempts") if full else ())
    out = {k: plain(item.get(k)) for k in fields if k in item}
    if full and ("output_json" in item or "output" in item):
        out["output"] = stored_output(item)
    out["simulated"] = bool(item.get("simulated"))
    out["label"] = "Simulated" if out["simulated"] else item.get("label") or None
    if out.get("status") != "succeeded":
        out["output"] = None if full else out.get("output")
    return out


def get_item(account_id: str, run_id: str) -> dict[str, Any] | None:
    if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id):
        return None
    item = store.get(partition(account_id), f"RUN#{run_id}")
    if not item or item.get("account_id") != account_id:
        return None
    return item


def get_run(account_id: str, run_id: str) -> dict[str, Any]:
    item = get_item(account_id, run_id)
    if item is None:
        raise not_found("AI run not found.")
    return public_run(item)


def get_body(account_id: str, run_id: str) -> dict[str, Any]:
    if get_item(account_id, run_id) is None:
        raise not_found("AI run not found.")
    body = store.get(partition(account_id), f"BODY#{run_id}") or {}
    if body.get("account_id") not in (None, account_id):
        raise not_found("AI run not found.")
    if body and int(body.get("expires_at") or 0) < int(now().timestamp()):
        body = {}  # past the prompt retention period (DynamoDB TTL deletes it later)
    return {
        "run_id": run_id,
        "available": bool(body),
        "note": "Prompt and response bodies are kept only for the account's prompt retention period.",
        "system": body.get("system"),
        "messages": body.get("messages") or [],
        "responses": body.get("responses") or [],
    }


def list_runs(account_id: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from shared.pagination import parse_limit

    limit = parse_limit(params.get("limit"), 25, 50)
    position = decode_cursor(params.get("cursor"), "airun")
    if position is not None and (not isinstance(position, str) or not is_ulid(position.upper())):
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    feature = params.get("feature")
    status = params.get("status")
    project_id = params.get("project_id")
    if status and status not in (*ACTIVE, *TERMINAL):
        raise bad_request("Unknown status filter.", "invalid_filter")
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(partition(account_id)) & Key("sk").begins_with("RUN#"),
        "ScanIndexForward": False,
        "Limit": 100,
    }
    if position:
        # The cursor carries only a run ULID; the key is rebuilt from the authenticated account (no tenant hop).
        kwargs["ExclusiveStartKey"] = {"pk": partition(account_id), "sk": f"RUN#airun_{position.lower()}"}
    out: list[dict[str, Any]] = []
    last = None
    for _ in range(5):  # bounded scanning when filters are used
        resp = db.platform_table().query(**kwargs)
        for item in resp.get("Items", []):
            if item.get("account_id") != account_id:
                continue
            last = item
            if (feature and item.get("feature") != feature) or (status and item.get("status") != status):
                continue
            if project_id and item.get("project_id") != project_id:
                continue
            out.append(public_run(item, full=False))
            if len(out) >= limit:
                break
        if len(out) >= limit or not resp.get("LastEvaluatedKey"):
            more = bool(resp.get("LastEvaluatedKey")) or len(out) >= limit
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    else:
        more = True
    cursor = encode_cursor("airun", last["run_id"][6:]) if more and last else None
    return out, {"limit": limit, "next_cursor": cursor}


# ---------------------------------------------------------------- enqueue


def _idem_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _validate_input(feature: features.FeatureSpec, run_input: Any) -> dict[str, Any]:
    if run_input is None:
        run_input = {}
    if not isinstance(run_input, dict):
        raise input_invalid([{"path": "$", "message": "input must be an object"}])
    if len(json.dumps(run_input, default=str)) > features.MAX_INPUT_BYTES:
        raise input_invalid([{"path": "$", "message": "input is larger than 16 KB"}])
    errors = validate(run_input, feature.input_schema)
    if errors:
        raise input_invalid(errors)
    return run_input


def _project(account_id: str, feature: features.FeatureSpec, project_id: Any) -> str | None:
    if project_id is None or project_id == "":
        if feature.requires_project:
            raise AiEngineError(422, "ai_project_required", "This AI feature needs a project_id.")
        return None
    if not isinstance(project_id, str) or not PROJECT_RE.match(project_id):
        raise not_found("Project not found.")
    from projects.service import get_project

    get_project(account_id, project_id)  # 404 for unknown and foreign projects alike
    return project_id


def _precheck_route(account_id: str, feature: features.FeatureSpec, project_id: str | None, run_input: dict) -> None:
    """Refuse early (nothing queued) when no route exists or a paid route has no budget."""
    from ai_engine import pricing, routing

    if feature.name == "engine.provider_test":
        return
    est = feature.max_context_tokens + len(json.dumps(run_input)) // 3 + 2000
    route = routing.resolve(
        account_id,
        feature_name=feature.name,
        declared_class=feature.route_class,
        project_id=project_id,
        estimated_input_tokens=est,
        max_output_tokens=feature.max_output_tokens,
    )
    first = route.candidates[0]
    budgets.check_request(
        account_id,
        paid=not first.simulated,
        estimated_input_tokens=est,
        max_output_tokens=first.max_output_tokens,
        amount=pricing.reservation_amount(first.price if not first.simulated else None, est, first.max_output_tokens),
    )


def enqueue_run(
    account_id: str,
    *,
    actor: str,
    feature: str,
    input: dict[str, Any] | None = None,
    project_id: str | None = None,
    idempotency_key: str | None = None,
    trigger: str = "user",
    execute_inline: bool | None = None,
) -> dict[str, Any]:
    """Validate, record and queue one AI run. Returns the public run (``status: queued``), or the existing run for a
    repeated ``idempotency_key`` (``idempotent_replay: true``). Raises ``AiEngineError``/``ApiError``; nothing is
    queued on any error."""
    settings = ensure_ready(account_id)
    spec = features.get_feature(feature) if isinstance(feature, str) else None
    if spec is None:
        raise feature_unknown(str(feature))
    if trigger not in TRIGGERS:
        raise bad_request("Unknown trigger.")
    if trigger == "scheduled" and not (settings.get("scheduled_enabled") and spec.scheduled_allowed):
        raise AiEngineError(409, "ai_scheduled_disabled", "Scheduled AI runs are disabled for this account or feature.")
    run_input = _validate_input(spec, input)
    pid = _project(account_id, spec, project_id)
    if idempotency_key is not None:
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= MAX_IDEM_KEY:
            raise bad_request(f"idempotency_key must be 1-{MAX_IDEM_KEY} characters.", "invalid_idempotency_key")
        existing = _idempotent(account_id, idempotency_key)
        if existing is not None:
            return public_run(existing) | {"idempotent_replay": True}
    _precheck_route(account_id, spec, pid, run_input)
    at = now()
    run_id = "airun_" + ulid(at).lower()
    from ai_engine.prompts import redacted_input

    item: dict[str, Any] = {
        **run_key(account_id, run_id),
        "item_type": "ai_run",
        "account_id": account_id,
        "run_id": run_id,
        "feature": spec.name,
        "subsystem": spec.subsystem,
        "project_id": pid,
        "status": "queued",
        "trigger": trigger,
        "input": redacted_input(run_input),
        "prompt": {"template_id": spec.prompt.template_id, "version": spec.prompt.version},
        "created_at": iso(at),
        "created_by": str(actor)[:200],
        "mode": settings.get("mode", "advisory"),
        "worker_attempt": 0,
        "expires_at": int(at.timestamp()) + int(settings.get("run_retention_days") or 90) * 86400,
    }
    cap = int(settings.get("max_concurrent_runs") or 3)
    items = [store.put(item)]
    if idempotency_key is not None:
        items.append(
            store.put(
                {
                    "pk": partition(account_id),
                    "sk": f"IDEM#{_idem_hash(idempotency_key)}",
                    "account_id": account_id,
                    "run_id": run_id,
                    "expires_at": int(at.timestamp()) + IDEM_TTL_SECONDS,
                }
            )
        )
    items.append(
        store.update(
            inflight_key(account_id),
            "SET account_id = :a ADD #c :one",
            names={"#c": "count"},
            values={":a": account_id, ":one": 1, ":cap": cap},
            condition="attribute_not_exists(#c) OR #c < :cap",
        )
    )
    for retry in range(2):
        try:
            store.transact(items)
            break
        except ClientError as exc:
            if not store.is_cancelled(exc):
                raise
            codes = store.cancellation_codes(exc)
            if idempotency_key is not None and len(codes) > 1 and codes[1] == "ConditionalCheckFailed":
                existing = _idempotent(account_id, idempotency_key)
                if existing is not None:
                    return public_run(existing) | {"idempotent_replay": True}
            if codes and codes[-1] == "ConditionalCheckFailed" and retry == 0 and sweep_stale(account_id):
                continue  # stale runs freed slots; try once more
            if codes and codes[-1] == "ConditionalCheckFailed":
                raise concurrency_limit(cap) from exc
            raise
    from activity.service import record_audit

    record_audit(
        account_id,
        actor,
        "ai.run.requested",
        "ai_run",
        run_id,
        {"feature": spec.name, "project_id": pid, "trigger": trigger},
    )
    log(logger, logging.INFO, "ai run queued", run_id=run_id, feature=spec.name, trigger=trigger)
    return _dispatch(account_id, run_id, execute_inline)


def _dispatch(account_id: str, run_id: str, execute_inline: bool | None) -> dict[str, Any]:
    queue_url = get_ai_settings().queue_url
    inline = execute_inline if execute_inline is not None else (not queue_url and platform_settings().is_local)
    if inline:
        from ai_engine.engine import execute_run

        return execute_run(account_id, run_id)
    if not queue_url:
        finalize(
            account_id,
            run_id,
            "queued",
            "failed",
            {"error": _err("ai_queue_unavailable", "The AI queue is not configured.")},
        )
        raise unavailable("The AI request queue is not configured. No AI request was queued.")
    message = {
        "version": 1,
        "account_id": account_id,
        "request_id": run_id,
        "kind": "ai.run",
        "created_at": iso(now()),
        "payload": {"run_id": run_id},
    }
    try:
        db.sqs_client().send_message(QueueUrl=queue_url, MessageBody=json.dumps(message, separators=(",", ":")))
    except (ClientError, BotoCoreError) as exc:
        finalize(
            account_id,
            run_id,
            "queued",
            "failed",
            {"error": _err("ai_queue_unavailable", "The AI queue refused the run.")},
        )
        raise unavailable("The AI request could not be queued. Retry later.") from exc
    return get_run(account_id, run_id)


def _idempotent(account_id: str, key: str) -> dict[str, Any] | None:
    guard = store.get(partition(account_id), f"IDEM#{_idem_hash(key)}")
    if not guard or guard.get("account_id") != account_id:
        return None
    if int(guard.get("expires_at") or 0) < int(now().timestamp()):
        return None
    return get_item(account_id, str(guard.get("run_id")))


def _err(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message[:500]}


# ---------------------------------------------------------------- transitions


def start(account_id: str, run_id: str) -> dict[str, Any] | None:
    """queued -> running with a lease. Returns the updated item, or None when another worker owns/finished it."""
    at = now()
    try:
        resp = db.platform_table().update_item(
            Key=run_key(account_id, run_id),
            UpdateExpression="SET #s = :running, started_at = :at, lease_until = :lease ADD worker_attempt :one",
            ConditionExpression="#s = :queued AND account_id = :a",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":running": "running",
                ":queued": "queued",
                ":at": iso(at),
                ":lease": iso(at + timedelta(seconds=LEASE_SECONDS)),
                ":one": 1,
                ":a": account_id,
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise
    return resp["Attributes"]


def finalize(
    account_id: str,
    run_id: str,
    from_status: str,
    to_status: str,
    fields: dict[str, Any],
    *,
    body: dict[str, Any] | None = None,
    worker_attempt: int | None = None,
) -> bool:
    """Terminal transition + in-flight decrement (+ body record) in one transaction. False if already final."""
    sets = {"finished_at": iso(now()), **fields}
    if "output" in sets:  # exact round trip: never let DynamoDB drop nulls of a validated output
        output = sets.pop("output")
        if output is not None:
            sets["output_json"] = encode_output(output)
    names = {"#s": "status"}
    values: dict[str, Any] = {":to": to_status, ":from": from_status}
    parts = ["#s = :to"]
    for idx, (key, value) in enumerate(sets.items()):
        names[f"#k{idx}"] = key
        values[f":v{idx}"] = store.dynamo(value)
        parts.append(f"#k{idx} = :v{idx}")
    condition = "#s = :from"
    if worker_attempt is not None:
        names["#wa"] = "worker_attempt"
        values[":wa"] = worker_attempt
        condition += " AND #wa = :wa"
    items = [
        store.update(
            run_key(account_id, run_id), "SET " + ", ".join(parts), names=names, values=values, condition=condition
        ),
        store.update(inflight_key(account_id), "ADD #c :minus", names={"#c": "count"}, values={":minus": -1}),
    ]
    if body is not None:
        items.append(store.put(body, condition=None))
    try:
        store.transact(items)
    except ClientError as exc:
        if store.is_cancelled(exc):
            return False
        raise
    return True


def inflight(account_id: str) -> int:
    item = store.get(partition(account_id), "INFLIGHT") or {}
    return max(0, int(item.get("count") or 0))


def is_expired(item: dict[str, Any]) -> bool:
    try:
        return item.get("status") == "queued" and parse_iso(item["created_at"]) + QUEUED_TIMEOUT < now()
    except (KeyError, TypeError, ValueError):
        return False


def sweep_stale(account_id: str) -> int:
    """Fail runs stuck in ``queued`` (lost message) or ``running`` past their lease (worker died). Returns how many
    were closed. Interrupted runs settle open reservations conservatively and are never re-run automatically."""
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(partition(account_id)) & Key("sk").begins_with("RUN#"),
        ScanIndexForward=False,
        Limit=SWEEP_SCAN,
        ProjectionExpression="run_id, account_id, #s, created_at, lease_until, worker_attempt",
        ExpressionAttributeNames={"#s": "status"},
    )
    closed = 0
    at = now()
    for item in resp.get("Items", []):
        if item.get("account_id") != account_id or item.get("status") not in ACTIVE:
            continue
        try:
            if is_expired(item):
                closed += finalize(
                    account_id,
                    item["run_id"],
                    "queued",
                    "failed",
                    {"error": _err("ai_expired", "The run was never picked up by the AI worker.")},
                )
            elif item["status"] == "running" and item.get("lease_until") and parse_iso(item["lease_until"]) < at:
                closed += interrupt(account_id, item["run_id"], int(item.get("worker_attempt") or 0))
        except (ValueError, TypeError, KeyError):
            continue
    return closed


def interrupt(account_id: str, run_id: str, worker_attempt: int) -> bool:
    """A worker stopped mid-run: settle open reservations at their (conservative) amount, fail the run."""
    for res in budgets.active_reservations(account_id, run_id):
        budgets.settle(account_id, res, price=None, usage=None, outcome_detail="worker interrupted")
    return finalize(
        account_id,
        run_id,
        "running",
        "failed",
        {
            "error": _err(
                "ai_interrupted",
                "The AI worker stopped before finishing. Any provider cost already incurred was counted; the run was "
                "not retried automatically.",
            )
        },
        worker_attempt=worker_attempt,
    )


__all__ = ["ApiError"]
