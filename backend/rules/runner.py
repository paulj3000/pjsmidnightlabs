"""Durable workflow-rule execution: transactional outbox, execution state machine, retries and reconciliation.

Delivery guarantee: **at-least-once processing with idempotent actions**. Nothing here claims exactly-once
across systems; instead every action is made safe to repeat (see "Idempotency" below).

Flow
----
1. ``activity.service.record_activity`` writes the activity event **and** a ``RULEOBX#<event_id>`` outbox entry
   in one DynamoDB transaction when the event can fire a rule (catalogue pre-check, the account has rules,
   the event is not rule-caused). The event can therefore never be stored without its rule work.
2. Right after the commit the same request calls :func:`dispatch` (inline fast path): it matches the account's
   rules and creates one durable execution record per matching rule
   (``RULEEXEC#<rule_id>#<event_id>``, conditional put, so a redelivered event never creates a second one),
   deletes the outbox entry and processes each record.
3. Processing (:func:`process`) claims a record with a conditional write
   (``pending``/``failed`` and due, or ``processing`` with an expired lease) -> ``processing`` with a lease,
   runs the action, then writes ``completed`` (outcome ``applied``/``recommended``/``skipped``) conditioned on
   the lease it holds. A failed attempt becomes ``failed`` with ``next_attempt_at`` (exponential backoff) until
   ``max_attempts``; then ``dead_letter`` and a ``rule.failed`` notification. Permanent errors (4xx validation
   or "not allowed" errors) are dead-lettered at once.
4. The every-minute maintenance schedule calls :func:`run_due`: it reads the sparse ``gsi1`` partition
   ``RULEDUE#<shard>`` (sorted by due time) and replays outbox entries older than ``OUTBOX_GRACE_SECONDS``
   (the request crashed before step 2 finished), retries due ``failed``/``pending`` records and reclaims
   ``processing`` records whose lease expired (the worker crashed mid-action: reconciliation).

State machine::

    pending -> processing -> completed
                         \\-> failed -> (backoff) -> processing ... -> dead_letter
    failed | dead_letter -> pending        (user retry, audited)

Idempotency of actions (a record may be processed more than once after a crash)
------------------------------------------------------------------------------
* ``notify``: the notification is written with an idempotency key derived from the execution, in one
  transaction with a permanent guard item: a repeat returns the existing notification.
* recommendations: the recommendation id is reserved on the execution record (conditioned on the lease)
  *before* the recommendation is written with ``attribute_not_exists``: a repeat finds the same one.
* ``flag_jobs``: setting the investigation flag is idempotent; its activity event and notification carry
  dedupe/idempotency keys.
* ``reevaluate_blocked``: read-only apart from notifications with per-execution idempotency keys.
* task transitions only happen when a user applies a recommendation; a task already in the target status
  is treated as done. External writes are never performed by a rule (``recommend_external_update`` only
  links to the integration actions page), so they can never be repeated.

Loop prevention: everything recorded while a rule runs carries ``origin="rule"`` or happens inside the
rule context (``engine._IN_RULE``), and neither writes an outbox entry nor triggers rules.
"""

from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from execution.common import check_id
from execution.keys import RULEEXEC, orch_partition, shard_of
from notifications import store as notifications
from shared import db
from shared.errors import ApiError, conflict, not_found
from shared.ids import is_ulid
from shared.logs import get_logger, log
from shared.timeutil import iso
from shared.timeutil import now as _clock

from . import catalogue, store

logger = get_logger("rules.runner")

MAX_ATTEMPTS = 5
LEASE_SECONDS = 120
BACKOFF_BASE_SECONDS = 30
BACKOFF_MAX_SECONDS = 900
OUTBOX_GRACE_SECONDS = 60
DUE_SHARDS = 4
MAX_ATTEMPT_LOG = 10
MAX_EVENT_JSON = 16384
OBX = "RULEOBX#"
SYSTEM_ACTOR = "system:rules"
OFFSET = timedelta()  # test seam: move this module's clock


def _now() -> datetime:
    return _clock() + OFFSET


def _iso(at: datetime | None = None) -> str:
    return iso(at or _now())


def due_gsi(account_id: str) -> str:
    return f"RULEDUE#{shard_of(account_id, DUE_SHARDS)}"


def _due_sk(at: str, account_id: str, kind: str, *parts: str) -> str:
    return "#".join((at, account_id, kind, *parts))


def exec_key(account_id: str, rule_id: str, event_id: str) -> dict[str, str]:
    return {"pk": orch_partition(account_id), "sk": f"{RULEEXEC}{rule_id}#{event_id}"}


def execution_id_for(event_id: str) -> str:
    return "rux_" + event_id.lower()


def backoff_seconds(attempts: int) -> int:
    return int(min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * (2 ** max(0, attempts - 1))))


def _is_conditional(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def _ttl(at: datetime) -> int:
    return int(at.timestamp()) + store.EXEC_TTL_DAYS * 86400


def _event_json(event: dict[str, Any]) -> str:
    text = json.dumps(event, separators=(",", ":"), ensure_ascii=False, default=str)
    if len(text.encode("utf-8")) > MAX_EVENT_JSON:
        text = json.dumps({**event, "details": {}, "truncated": True}, separators=(",", ":"), default=str)
    return text


# ---------------------------------------------------------------- outbox (written by activity.service)


def needs_outbox(account_id: str, item: dict[str, Any]) -> bool:
    """Whether an activity event must carry a rule outbox entry. Never raises (False only when certain)."""
    from . import engine

    if not account_id or item.get("origin") == "rule" or engine.in_rule_context():
        return False
    if not catalogue.maps_to_trigger(item.get("type")):
        return False
    try:
        return store.has_rules(account_id)
    except Exception:  # unknown: write the entry (the processor simply finds no rule)
        return True


def outbox_item(account_id: str, item: dict[str, Any]) -> dict[str, Any]:
    at = _now()
    event = catalogue.normalize_event(item)
    due = _iso(at + timedelta(seconds=OUTBOX_GRACE_SECONDS))
    return {
        "pk": orch_partition(account_id),
        "sk": OBX + event["event_id"],
        "account_id": account_id,
        "event_id": event["event_id"],
        "event_json": _event_json(event),
        "recorded_at": _iso(at),
        "gsi1pk": due_gsi(account_id),
        "gsi1sk": _due_sk(due, account_id, "O", event["event_id"]),
        "expires_at": _ttl(at),
    }


def _delete_outbox(account_id: str, event_id: str) -> None:
    db.platform_table().delete_item(Key={"pk": orch_partition(account_id), "sk": OBX + event_id})


# ---------------------------------------------------------------- fan-out


def create_execution(
    account_id: str, rule: dict[str, Any], event: dict[str, Any], trigger: str, facts: dict[str, Any]
) -> bool:
    """Durable ``pending`` record for one (rule, event). False when it already exists (redelivery)."""
    at = _now()
    at_iso = _iso(at)
    event_id = event["event_id"]
    item = {
        **exec_key(account_id, rule["rule_id"], event_id),
        "account_id": account_id,
        "execution_id": execution_id_for(event_id),
        "rule_id": rule["rule_id"],
        "rule_name": rule.get("name"),
        "event_id": event_id,
        "event_type": event.get("type"),
        "event_title": (event.get("title") or "")[:300] or None,
        "event_json": _event_json(event),
        "facts_json": json.dumps(facts, separators=(",", ":"), default=str)[:MAX_EVENT_JSON],
        "trigger": trigger,
        "action": rule.get("action"),
        "mode": rule.get("mode"),
        "idempotency_key": store.idempotency_key(rule["rule_id"], event_id),
        "state": "pending",
        "attempts": 0,
        "max_attempts": MAX_ATTEMPTS,
        "retry_count": 0,
        "at": at_iso,
        "updated_at": at_iso,
        "next_attempt_at": at_iso,
        "gsi1pk": due_gsi(account_id),
        "gsi1sk": _due_sk(at_iso, account_id, "X", rule["rule_id"], event_id),
        "expires_at": _ttl(at),
    }
    try:
        db.platform_table().put_item(
            Item={k: v for k, v in item.items() if v is not None}, ConditionExpression="attribute_not_exists(sk)"
        )
    except ClientError as exc:
        if _is_conditional(exc):
            return False
        raise
    store.touch_rule(account_id, rule["rule_id"])
    return True


def fan_out(account_id: str, event: dict[str, Any], *, recorded_at: str | None = None) -> list[tuple[str, str]]:
    """Create the execution records of every matching rule, then drop the outbox entry. Idempotent."""
    from . import engine

    rules = [store.public_rule(r) for r in store.load_rules(account_id)]
    if recorded_at:
        # A replayed outbox entry only runs the rules that existed when the event was recorded.
        rules = [r for r in rules if (r.get("created_at") or "") <= recorded_at]
    keys: list[tuple[str, str]] = []
    for rule, trigger, facts in engine.matching(rules, event):
        create_execution(account_id, rule, event, trigger, facts)
        keys.append((rule["rule_id"], event["event_id"]))
    _delete_outbox(account_id, event["event_id"])
    return keys


def dispatch(account_id: str, event: dict[str, Any], *, recorded_at: str | None = None) -> list[dict[str, Any]]:
    """Fan out one event and process its executions inline. Returns the processed execution records."""
    from . import engine

    token = engine._IN_RULE.set(True)
    try:
        keys = fan_out(account_id, event, recorded_at=recorded_at)
        results = []
        for rule_id, event_id in keys:
            result = process(account_id, rule_id, event_id)
            if result:
                results.append(result)
        return results
    finally:
        engine._IN_RULE.reset(token)


# ---------------------------------------------------------------- processing


def claim(account_id: str, rule_id: str, event_id: str) -> dict[str, Any] | None:
    """Conditional claim: due ``pending``/``failed`` or ``processing`` with an expired lease -> ``processing``."""
    at = _now()
    at_iso = _iso(at)
    expires = _iso(at + timedelta(seconds=LEASE_SECONDS))
    try:
        resp = db.platform_table().update_item(
            Key=exec_key(account_id, rule_id, event_id),
            UpdateExpression=(
                "SET #st = :processing, lease_id = :lid, lease_expires_at = :exp, started_at = :now, "
                "updated_at = :now, gsi1pk = :g, gsi1sk = :gs, attempts = if_not_exists(attempts, :zero) + :one "
                "REMOVE next_attempt_at"
            ),
            ConditionExpression=(
                "account_id = :a AND ((#st IN (:pending, :failed) AND next_attempt_at <= :now) "
                "OR (#st = :processing AND lease_expires_at <= :now))"
            ),
            ExpressionAttributeNames={"#st": "state"},
            ExpressionAttributeValues={
                ":a": account_id,
                ":processing": "processing",
                ":pending": "pending",
                ":failed": "failed",
                ":lid": secrets.token_hex(8),
                ":exp": expires,
                ":now": at_iso,
                ":g": due_gsi(account_id),
                ":gs": _due_sk(expires, account_id, "X", rule_id, event_id),
                ":zero": 0,
                ":one": 1,
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if _is_conditional(exc):
            return None
        raise
    return resp.get("Attributes")


def _attempt_log(item: dict[str, Any], entry: dict[str, Any]) -> list[dict[str, Any]]:
    log_ = [e for e in (item.get("attempt_log") or []) if isinstance(e, dict)]
    return [*log_, entry][-MAX_ATTEMPT_LOG:]


def _finish(item: dict[str, Any], sets: dict[str, Any], *, keep_due: bool = False) -> bool:
    """Write the end of an attempt, conditioned on the lease this worker holds. False when the lease was lost."""
    names = {"#st": "state"}
    values: dict[str, Any] = {":l": item["lease_id"], ":processing": "processing"}
    parts = []
    for idx, (key, value) in enumerate(sets.items()):
        names[f"#s{idx}"] = key
        values[f":s{idx}"] = value
        parts.append(f"#s{idx} = :s{idx}")
    removes = ["lease_id", "lease_expires_at"] + ([] if keep_due else ["gsi1pk", "gsi1sk", "next_attempt_at"])
    try:
        db.platform_table().update_item(
            Key={"pk": item["pk"], "sk": item["sk"]},
            UpdateExpression="SET " + ", ".join(parts) + " REMOVE " + ", ".join(removes),
            ConditionExpression="lease_id = :l AND #st = :processing",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
    except ClientError as exc:
        if _is_conditional(exc):
            log(logger, logging.WARNING, "rule execution lease lost", rule_id=item.get("rule_id"))
            return False
        raise
    return True


def _complete(item: dict[str, Any], outcome: str, details: str | None, **extra: Any) -> dict[str, Any]:
    at = _iso()
    sets: dict[str, Any] = {
        "state": "completed",
        "outcome": outcome,
        "completed_at": at,
        "updated_at": at,
        "attempt_log": _attempt_log(item, {"attempt": int(item.get("attempts", 1)), "at": at, "result": outcome}),
    }
    if details:
        sets["details"] = details[:500]
    sets.update({k: v for k, v in extra.items() if v is not None})
    _finish(item, sets)
    return store.public_execution({**item, **sets})


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, ApiError):
        return f"{exc.code}: {exc.message}"[:300]
    return f"error: {type(exc).__name__}"  # never the message: it may carry data from another system


def _permanent(exc: BaseException) -> bool:
    return isinstance(exc, ApiError) and 400 <= exc.status < 500 and exc.status not in (408, 429)


def _fail(account_id: str, item: dict[str, Any], exc: BaseException) -> dict[str, Any]:
    at = _now()
    at_iso = _iso(at)
    attempts = int(item.get("attempts", 1))
    error = _error_text(exc)
    entry = {"attempt": attempts, "at": at_iso, "result": "error", "error": error}
    if _permanent(exc) or attempts >= int(item.get("max_attempts", MAX_ATTEMPTS)):
        return _dead_letter(account_id, item, error, entry, permanent=_permanent(exc))
    next_at = _iso(at + timedelta(seconds=backoff_seconds(attempts)))
    sets = {
        "state": "failed",
        "outcome": "failed",
        "last_error": error,
        "details": error,
        "updated_at": at_iso,
        "next_attempt_at": next_at,
        "gsi1pk": due_gsi(account_id),
        "gsi1sk": _due_sk(next_at, account_id, "X", item["rule_id"], item["event_id"]),
        "attempt_log": _attempt_log(item, entry),
    }
    _finish(item, sets, keep_due=True)
    log(logger, logging.WARNING, "rule execution failed; retry scheduled", rule_id=item.get("rule_id"), error=error)
    return store.public_execution({**item, **sets})


def _dead_letter(
    account_id: str, item: dict[str, Any], error: str, entry: dict[str, Any], *, permanent: bool = False
) -> dict[str, Any]:
    at_iso = _iso()
    sets = {
        "state": "dead_letter",
        "outcome": "failed",
        "last_error": error,
        "details": error,
        "updated_at": at_iso,
        "dead_lettered_at": at_iso,
        "dead_letter_reason": "permanent_error" if permanent else "max_attempts",
        "attempt_log": _attempt_log(item, entry),
    }
    if not _finish(item, sets):
        return store.public_execution(item)
    rule_id, attempts = item["rule_id"], int(item.get("attempts", 1))
    name = item.get("rule_name") or rule_id
    retry = int(item.get("retry_count", 0))
    notifications.notify(
        account_id,
        "rule.failed",
        "warning",
        f"Workflow rule '{name}' failed after {attempts} attempt(s)",
        body=f"{error}. Review the execution and retry it from the rule's page.",
        link=f"/orchestrator/rules/{rule_id}",
        idempotency_key=f"rule-dead-letter:{item['sk']}:{retry}",
        origin="rule",
    )
    record_activity(
        account_id,
        type="system.rule_execution_dead_lettered",
        title=f"Workflow rule '{name}' execution dead-lettered",
        summary=error,
        severity="warning",
        actor=SYSTEM_ACTOR,
        details={"rule_id": rule_id, "execution_id": item.get("execution_id"), "attempts": attempts},
        dedupe_key=f"rule-dead-letter:{item['sk']}:{retry}",
        origin="rule",
    )
    log(logger, logging.ERROR, "rule execution dead-lettered", rule_id=rule_id, error=error)
    return store.public_execution({**item, **sets})


def _reserve_recommendation_id(item: dict[str, Any]) -> str:
    """Persist the recommendation id on the record (lease-conditioned) before the recommendation is written."""
    if item.get("recommendation_id"):
        return item["recommendation_id"]
    from execution.common import new_id

    rec_id = new_id("recommendation")
    try:
        db.platform_table().update_item(
            Key={"pk": item["pk"], "sk": item["sk"]},
            UpdateExpression="SET recommendation_id = :r",
            ConditionExpression="lease_id = :l AND #st = :processing AND attribute_not_exists(recommendation_id)",
            ExpressionAttributeNames={"#st": "state"},
            ExpressionAttributeValues={":r": rec_id, ":l": item["lease_id"], ":processing": "processing"},
        )
    except ClientError as exc:
        if _is_conditional(exc):
            raise ApiError(409, "lease_lost", "Another worker took over this execution.") from exc
        raise
    item["recommendation_id"] = rec_id
    return rec_id


def process(account_id: str, rule_id: str, event_id: str) -> dict[str, Any] | None:
    """Claim and run one execution. None when it is not due or another worker holds it."""
    from . import engine

    item = claim(account_id, rule_id, event_id)
    if item is None:
        return None
    token = engine._IN_RULE.set(True)
    try:
        if int(item.get("attempts", 1)) > int(item.get("max_attempts", MAX_ATTEMPTS)):
            # Claimed again after the lease of the last allowed attempt expired (the worker kept crashing).
            error = "lease_expired: the worker stopped before finishing the last attempt"
            entry = {"attempt": int(item["attempts"]), "at": _iso(), "result": "error", "error": error}
            return _dead_letter(account_id, item, error, entry)
        try:
            return _run(account_id, item)
        except Exception as exc:
            return _fail(account_id, item, exc)
    finally:
        engine._IN_RULE.reset(token)


def _run(account_id: str, item: dict[str, Any]) -> dict[str, Any]:
    from . import engine

    try:
        rule = store.public_rule(store.get_rule_item(account_id, item["rule_id"], consistent=True))
    except ApiError as exc:
        if exc.status == 404:
            return _complete(item, "skipped", "the rule no longer exists")
        raise
    if not rule.get("enabled", True):
        return _complete(item, "skipped", "the rule was disabled before it ran")
    event = json.loads(item.get("event_json") or "{}")
    facts = json.loads(item.get("facts_json") or "{}")
    plan = engine.plan_action(account_id, rule, event, item["trigger"], facts)
    if plan.get("skip"):
        return _complete(item, "skipped", plan["skip"])
    plan["idempotency_key"] = item.get("idempotency_key") or item["sk"]
    if plan["automatic"]:
        result = engine.perform(account_id, plan, actor=f"rule:{rule['rule_id']}", by_user=False)
        return _complete(item, "applied", plan["title"], result=result)
    rec_id = _reserve_recommendation_id(item)
    rec = store.create_recommendation(account_id, plan, event, rec_id=rec_id)
    return _complete(item, "recommended", plan["title"], recommendation_id=rec["recommendation_id"])


# ---------------------------------------------------------------- scheduled processor / reconciliation


def run_due(limit: int = 100) -> dict[str, Any]:
    """Replay stale outbox entries, retry due executions and reclaim expired leases (every minute)."""
    at = _iso()
    counts = {"outbox_replayed": 0, "processed": 0, "skipped": 0, "errors": 0}
    for shard in range(DUE_SHARDS):
        resp = db.platform_table().query(
            IndexName="gsi1",
            KeyConditionExpression=Key("gsi1pk").eq(f"RULEDUE#{shard}") & Key("gsi1sk").lt(at),
            ScanIndexForward=True,
            Limit=limit,
        )
        for entry in resp.get("Items", []):
            parts = str(entry.get("gsi1sk", "")).split("#")
            if len(parts) < 4 or entry.get("account_id") != parts[1]:
                continue
            account_id, kind = parts[1], parts[2]
            try:
                if kind == "O" and len(parts) == 4:
                    _replay_outbox(account_id, parts[3])
                    counts["outbox_replayed"] += 1
                elif kind == "X" and len(parts) == 5:
                    from . import engine

                    token = engine._IN_RULE.set(True)
                    try:
                        result = process(account_id, parts[3], parts[4])
                    finally:
                        engine._IN_RULE.reset(token)
                    counts["processed" if result else "skipped"] += 1
            except Exception as exc:  # one bad item must not stop the processor
                counts["errors"] += 1
                log(logger, logging.WARNING, "rule processor item failed", kind=kind, error=type(exc).__name__)
    return counts


def _replay_outbox(account_id: str, event_id: str) -> None:
    item = (
        db.platform_table()
        .get_item(Key={"pk": orch_partition(account_id), "sk": OBX + event_id}, ConsistentRead=True)
        .get("Item")
    )
    if not item or item.get("account_id") != account_id:
        return
    event = json.loads(item.get("event_json") or "{}")
    if not event.get("event_id"):
        _delete_outbox(account_id, event_id)
        return
    dispatch(account_id, event, recorded_at=item.get("recorded_at"))


# ---------------------------------------------------------------- user retry


def get_execution_item(account_id: str, rule_id: str, execution_id: str) -> dict[str, Any]:
    store.get_rule_item(account_id, rule_id)  # foreign / malformed rule -> 404
    check_id("rule_execution", execution_id, "Execution")
    event_id = execution_id[4:].upper()
    if not is_ulid(event_id):
        raise not_found("Execution not found.")
    item = db.platform_table().get_item(Key=exec_key(account_id, rule_id, event_id), ConsistentRead=True).get("Item")
    if not item or item.get("account_id") != account_id:
        raise not_found("Execution not found.")
    return item


def retry_execution(account_id: str, rule_id: str, execution_id: str, actor: str) -> dict[str, Any]:
    """User action: put a ``failed`` or ``dead_letter`` execution back to ``pending`` and run it now."""
    item = get_execution_item(account_id, rule_id, execution_id)
    state = item.get("state")
    if state not in ("failed", "dead_letter"):
        raise conflict("Only failed or dead-lettered executions can be retried.", "execution_not_retryable")
    at_iso = _iso()
    attempts = int(item.get("attempts", 0))
    try:
        db.platform_table().update_item(
            Key={"pk": item["pk"], "sk": item["sk"]},
            UpdateExpression=(
                "SET #st = :pending, next_attempt_at = :now, updated_at = :now, max_attempts = :max, "
                "retry_count = if_not_exists(retry_count, :zero) + :one, retried_at = :now, retried_by = :by, "
                "gsi1pk = :g, gsi1sk = :gs"
            ),
            ConditionExpression="#st = :seen AND attempts = :att",
            ExpressionAttributeNames={"#st": "state"},
            ExpressionAttributeValues={
                ":pending": "pending",
                ":now": at_iso,
                ":max": attempts + MAX_ATTEMPTS,
                ":zero": 0,
                ":one": 1,
                ":by": actor[:200],
                ":g": due_gsi(account_id),
                ":gs": _due_sk(at_iso, account_id, "X", rule_id, item["event_id"]),
                ":seen": state,
                ":att": attempts,
            },
        )
    except ClientError as exc:
        if _is_conditional(exc):
            raise conflict("The execution changed meanwhile. Reload and try again.", "execution_changed") from exc
        raise
    record_audit(
        account_id,
        actor,
        "rule.execution_retried",
        "rule_execution",
        execution_id,
        {"rule_id": rule_id, "from_state": state, "attempts": attempts},
    )
    result = process(account_id, rule_id, item["event_id"])
    if result is None:  # picked up by the processor at the same moment
        result = store.public_execution(get_execution_item(account_id, rule_id, execution_id))
    return result
