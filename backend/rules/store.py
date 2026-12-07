"""Persistence of workflow rules, their execution history and recommendations.

Keys (``backend/execution/keys.py``), account control-plane partition ``ACCT#<a>#ORCH``:

* ``RULE#<rule_id>``                  WorkflowRule (versioned)
* ``RULECOUNT``                       rule counter ``n`` (create = conditional increment + put in one transaction)
* ``RULEEXEC#<rule_id>#<event_id>``   durable WorkflowExecution (state machine, see ``runner``; TTL 90 days).
                                      The key is deterministic, so the conditional put is the idempotency guard.
* ``RULEOBX#<event_id>``              rule outbox entry written with the activity event (see ``runner``)
* ``RULEKEY#<sha256(rule_id|event_id)>`` v0.5 idempotency guard (no longer written; kept for older items)
* ``REC#<recommendation_id>``         recommendation (pending -> applied | dismissed; TTL 90 days)
"""

from __future__ import annotations

import hashlib
from typing import Any

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from activity.service import record_audit
from execution.common import check_id, new_id
from execution.keys import REC, RULE, RULEEXEC, orch_partition
from processor.store import _cancellation_codes
from qa.common import require_project
from shared import db
from shared.config import get_settings
from shared.errors import ApiError, conflict, not_found, validation_error
from shared.pagination import decode_offset_cursor, encode_cursor
from shared.timeutil import now, now_iso

from . import catalogue

MAX_RULES = 50
EXEC_TTL_DAYS = 90
REC_TTL_DAYS = 90
MAX_RECS_LOADED = 1000
RULEKEY = "RULEKEY#"
RULECOUNT_SK = "RULECOUNT"
MAX_LOADED_EXECUTIONS = 1000
RULE_FIELDS = {
    "name",
    "description",
    "project_id",
    "trigger",
    "conditions",
    "action",
    "parameters",
    "mode",
    "enabled",
    "expected_version",
}
REC_STATUSES = ("pending", "applied", "dismissed", "all")
STALE_APPLYING_SECONDS = 300


def _strip(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if item is None:
        return None
    return {k: v for k, v in item.items() if k not in {"pk", "sk", "account_id", "expires_at", "gsi1pk", "gsi1sk"}}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- rules


def public_rule(item: dict[str, Any]) -> dict[str, Any]:
    out = _strip(item) or {}
    out["version"] = _int(out.get("version"), 1)
    out["execution_count"] = _int(out.get("execution_count"), 0)
    out.setdefault("project_id", None)
    out.setdefault("conditions", {})
    out.setdefault("parameters", {})
    return out


def load_rules(account_id: str) -> list[dict[str, Any]]:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(orch_partition(account_id)) & Key("sk").begins_with(RULE),
        Limit=MAX_RULES + 10,
    )
    return [i for i in resp.get("Items", []) if i.get("account_id") == account_id][: MAX_RULES + 10]


def get_rule_item(account_id: str, rule_id: str, *, consistent: bool = False) -> dict[str, Any]:
    check_id("rule", rule_id, "Rule")
    item = (
        db.platform_table()
        .get_item(Key={"pk": orch_partition(account_id), "sk": RULE + rule_id}, ConsistentRead=consistent)
        .get("Item")
    )
    if not item or item.get("account_id") != account_id:
        raise not_found("Rule not found.")
    return item


def _validate(account_id: str, payload: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    for key in payload:
        if key not in RULE_FIELDS:
            # Includes any attempt to submit code, scripts or expressions: there is no such field.
            issues.append({"field": str(key)[:64], "issue": "unknown field"})
    merged = {**(current or {}), **{k: v for k, v in payload.items() if k in RULE_FIELDS}}
    name = merged.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        issues.append({"field": "name", "issue": "required, at most 120 characters"})
    elif any(ord(c) < 32 for c in name):
        issues.append({"field": "name", "issue": "must not contain control characters"})
    description = merged.get("description")
    if description is not None and (not isinstance(description, str) or len(description) > 1000):
        issues.append({"field": "description", "issue": "must be a string of at most 1000 characters"})
    trigger, action = merged.get("trigger"), merged.get("action")
    mode = merged.get("mode") or "recommend"
    catalogue.check_combination(trigger, action, mode, issues)
    conditions = catalogue.validate_conditions(trigger, merged.get("conditions"), issues) if trigger else {}
    parameters = catalogue.validate_parameters(action, merged.get("parameters"), issues) if action else {}
    enabled = merged.get("enabled", True)
    if not isinstance(enabled, bool):
        issues.append({"field": "enabled", "issue": "must be a boolean"})
    project_id = merged.get("project_id")
    if project_id is not None and not isinstance(project_id, str):
        issues.append({"field": "project_id", "issue": "must be a project id or null"})
    expected = payload.get("expected_version")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int) or expected < 1):
        issues.append({"field": "expected_version", "issue": "must be a positive integer"})
    if issues:
        raise validation_error(issues[:50])
    if project_id:
        require_project(account_id, project_id)  # other accounts' projects -> 404
    return {
        "name": name.strip(),
        "description": description.strip() if isinstance(description, str) and description.strip() else None,
        "project_id": project_id or None,
        "trigger": trigger,
        "conditions": conditions,
        "action": action,
        "parameters": parameters,
        "mode": mode,
        "enabled": enabled,
    }


def _count_key(account_id: str) -> dict[str, str]:
    return {"pk": orch_partition(account_id), "sk": RULECOUNT_SK}


def rule_count(account_id: str) -> int | None:
    item = db.platform_table().get_item(Key=_count_key(account_id), ConsistentRead=True).get("Item")
    return _int(item.get("n"), 0) if item else None


def _ensure_counter(account_id: str) -> None:
    """Accounts created before the counter existed: initialise it once from the stored rules.

    The initialising put is conditional, so concurrent first creates agree on one starting value; every
    create after that goes through the conditional increment in ``create_rule``.
    """
    if rule_count(account_id) is not None:
        return
    try:
        db.platform_table().put_item(
            Item={**_count_key(account_id), "account_id": account_id, "n": len(load_rules(account_id))},
            ConditionExpression="attribute_not_exists(sk)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def has_rules(account_id: str) -> bool:
    """Cheap check (one key-only query of at most one item) used before writing a rule outbox entry."""
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(orch_partition(account_id)) & Key("sk").begins_with(RULE),
        ProjectionExpression="sk",
        Limit=1,
    )
    return bool(resp.get("Items"))


def create_rule(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    if "expected_version" in payload:
        raise validation_error([{"field": "expected_version", "issue": "not allowed on create"}])
    fields = _validate(account_id, payload, None)
    rule_id = new_id("rule")
    at = now_iso()
    item = {
        "pk": orch_partition(account_id),
        "sk": RULE + rule_id,
        "account_id": account_id,
        "rule_id": rule_id,
        **{k: v for k, v in fields.items() if v is not None},
        "created_at": at,
        "created_by": actor[:200],
        "updated_at": at,
        "updated_by": actor[:200],
        "execution_count": 0,
        "version": 1,
    }
    _ensure_counter(account_id)
    # The limit is enforced atomically: the counter increment (conditional on ``n < MAX_RULES``) and the
    # rule put commit together or not at all, so concurrent creates can never exceed the limit.
    table = get_settings().platform_table
    try:
        db.dynamodb_client().transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": table,
                        "Key": _attr(_count_key(account_id)),
                        "UpdateExpression": "SET n = n + :one, account_id = :a",
                        "ConditionExpression": "attribute_exists(n) AND n < :max",
                        "ExpressionAttributeValues": _attr({":one": 1, ":max": MAX_RULES, ":a": account_id}),
                    }
                },
                {"Put": {"TableName": table, "Item": _attr(item), "ConditionExpression": "attribute_not_exists(sk)"}},
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            codes = _cancellation_codes(exc)
            if codes and codes[0] == "ConditionalCheckFailed":
                raise ApiError(409, "rule_limit_reached", f"An account can have at most {MAX_RULES} rules.") from exc
        raise
    record_audit(
        account_id,
        actor,
        "rule.created",
        "rule",
        rule_id,
        {
            "trigger": fields["trigger"],
            "action": fields["action"],
            "mode": fields["mode"],
            "enabled": fields["enabled"],
        },
    )
    return public_rule(item)


_ser = TypeSerializer()


def _attr(values: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in values.items() if v is not None}


def update_rule(account_id: str, rule_id: str, payload: Any, actor: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    current = get_rule_item(account_id, rule_id, consistent=True)
    version = _int(current.get("version"), 1)
    expected = payload.get("expected_version")
    fields = _validate(account_id, payload, public_rule(current))
    if expected is not None and expected != version:
        raise conflict("The rule was changed by someone else. Reload and try again.", "version_conflict")
    sets = {**fields, "updated_at": now_iso(), "updated_by": actor[:200]}
    removes = [k for k, v in sets.items() if v is None]
    sets = {k: v for k, v in sets.items() if v is not None}
    names = {f"#s{i}": k for i, k in enumerate(sets)}
    vals: dict[str, Any] = {f":s{i}": v for i, v in enumerate(sets.values())}
    vals.update({":v": version, ":next": version + 1})
    expression = "SET version = :next, " + ", ".join(f"#s{i} = :s{i}" for i in range(len(sets)))
    if removes:
        names.update({f"#r{i}": k for i, k in enumerate(removes)})
        expression += " REMOVE " + ", ".join(f"#r{i}" for i in range(len(removes)))
    try:
        db.platform_table().update_item(
            Key={"pk": orch_partition(account_id), "sk": RULE + rule_id},
            UpdateExpression=expression,
            ConditionExpression="attribute_exists(sk) AND version = :v",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=vals,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict("The rule was changed by someone else. Reload and try again.", "version_conflict") from exc
        raise
    changed = sorted(k for k in fields if public_rule(current).get(k) != fields[k])
    record_audit(account_id, actor, "rule.updated", "rule", rule_id, {"fields": changed})
    if current.get("enabled", True) != fields["enabled"]:
        record_audit(account_id, actor, "rule.enabled" if fields["enabled"] else "rule.disabled", "rule", rule_id)
    return public_rule(get_rule_item(account_id, rule_id, consistent=True))


def list_rules(account_id: str, params: dict[str, str]) -> list[dict[str, Any]]:
    project_id = (params.get("project_id") or "").strip() or None
    trigger = (params.get("trigger") or "").strip() or None
    enabled = (params.get("enabled") or "").strip()
    out = []
    for item in load_rules(account_id):
        rule = public_rule(item)
        if project_id and rule.get("project_id") != project_id:
            continue
        if trigger and rule.get("trigger") != trigger:
            continue
        if enabled in ("true", "false") and rule.get("enabled") != (enabled == "true"):
            continue
        out.append(rule)
    out.sort(key=lambda r: r.get("created_at") or "")
    return out


def touch_rule(account_id: str, rule_id: str) -> None:
    """Statistics only; does not change ``version`` (no conflict with user edits)."""
    try:
        db.platform_table().update_item(
            Key={"pk": orch_partition(account_id), "sk": RULE + rule_id},
            UpdateExpression="SET last_triggered_at = :at ADD execution_count :one",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeValues={":at": now_iso(), ":one": 1},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


# ---------------------------------------------------------------- executions / idempotency


def idempotency_key(rule_id: str, event_id: str) -> str:
    return RULEKEY + hashlib.sha256(f"{rule_id}|{event_id}".encode()).hexdigest()[:48]


def claim_execution(account_id: str, rule_id: str, event_id: str) -> bool:
    """v0.5 guard (conditional put of ``RULEKEY#``). Kept for compatibility; the durable execution record
    (``runner.create_execution``) is now the idempotency guard."""
    at = int(now().timestamp())
    try:
        db.platform_table().put_item(
            Item={
                "pk": orch_partition(account_id),
                "sk": idempotency_key(rule_id, event_id),
                "account_id": account_id,
                "rule_id": rule_id,
                "event_id": event_id,
                "expires_at": at + EXEC_TTL_DAYS * 86400,
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


EXEC_HIDDEN = {"event_json", "facts_json", "lease_id"}


def public_execution(item: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in (_strip(item) or {}).items() if k not in EXEC_HIDDEN}
    # Records written before v0.5.1 have no state: they were written once the outcome was known.
    out["state"] = out.get("state") or "completed"
    for key in ("attempts", "max_attempts", "retry_count"):
        if key in out:
            out[key] = _int(out[key])
    out.setdefault("attempts", 1 if out["state"] == "completed" else 0)
    out["retryable"] = out["state"] in ("failed", "dead_letter")
    return out


def list_executions(account_id: str, rule_id: str, limit: int, cursor: str | None):
    get_rule_item(account_id, rule_id)
    prefix = f"{RULEEXEC}{rule_id}#"
    from qa.common import query_page

    items, next_cursor = query_page(
        orch_partition(account_id), prefix, limit=limit, cursor=cursor, kind="rux", forward=False
    )
    return [public_execution(i) for i in items if i.get("account_id") == account_id], next_cursor


EXEC_STATES = ("pending", "processing", "completed", "failed", "dead_letter")


def list_all_executions(account_id: str, params: dict[str, str], limit: int) -> dict[str, Any]:
    """Executions of every rule (bounded: newest ``MAX_LOADED_EXECUTIONS`` by key), filtered by state/rule."""
    state = (params.get("state") or "").strip() or None
    if state and state not in EXEC_STATES:
        raise validation_error([{"field": "state", "issue": "must be one of: " + ", ".join(EXEC_STATES)}])
    rule_id = (params.get("rule_id") or "").strip() or None
    offset = decode_offset_cursor(params.get("cursor"), MAX_LOADED_EXECUTIONS)
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(orch_partition(account_id)) & Key("sk").begins_with(RULEEXEC),
        "ScanIndexForward": False,
    }
    loaded: list[dict[str, Any]] = []
    while len(loaded) < MAX_LOADED_EXECUTIONS:
        resp = table.query(**kwargs)
        loaded.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    counts = dict.fromkeys(EXEC_STATES, 0)
    out = []
    for item in loaded[:MAX_LOADED_EXECUTIONS]:
        public = public_execution(item)
        if rule_id and public.get("rule_id") != rule_id:
            continue
        counts[public["state"]] = counts.get(public["state"], 0) + 1
        if state and public["state"] != state:
            continue
        out.append(public)
    out.sort(key=lambda e: e.get("at") or "", reverse=True)
    page = out[offset : offset + limit]
    next_cursor = encode_cursor("off", offset + len(page)) if offset + len(page) < len(out) else None
    return {"items": page, "counts": counts, "next_cursor": next_cursor}


# ---------------------------------------------------------------- recommendations


def public_recommendation(item: dict[str, Any]) -> dict[str, Any]:
    out = _strip(item) or {}
    out["version"] = _int(out.get("version"), 1)
    if out.get("status") == "applying":
        out["status"] = "pending"
        out["applying"] = True
    return out


def create_recommendation(
    account_id: str, plan: dict[str, Any], event: dict[str, Any], rec_id: str | None = None
) -> dict[str, Any]:
    """Store a recommendation. With ``rec_id`` (reserved on the execution record before this call) a retry
    after a crash finds the recommendation it already created instead of creating a second one."""
    rec_id = rec_id or new_id("recommendation")
    at = now()
    item: dict[str, Any] = {
        "pk": orch_partition(account_id),
        "sk": REC + rec_id,
        "account_id": account_id,
        "recommendation_id": rec_id,
        "rule_id": plan["rule_id"],
        "rule_name": plan.get("rule_name"),
        "project_id": plan.get("project_id"),
        "kind": plan["action"],
        "trigger": plan.get("trigger"),
        "event_id": event.get("event_id"),
        "event_type": event.get("type"),
        "title": plan["title"][:300],
        "description": (plan.get("description") or None) and plan["description"][:2000],
        "target": plan.get("target"),
        "parameters": plan.get("parameters") or {},
        "link": plan.get("link"),
        "status": "pending",
        "created_at": now_iso(),
        "version": 1,
        "expires_at": int(at.timestamp()) + REC_TTL_DAYS * 86400,
    }
    item = {k: v for k, v in item.items() if v is not None}
    try:
        db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        return public_recommendation(get_recommendation_item(account_id, rec_id, consistent=True))
    return public_recommendation(item)


def get_recommendation_item(account_id: str, rec_id: str, *, consistent: bool = False) -> dict[str, Any]:
    check_id("recommendation", rec_id, "Recommendation")
    item = (
        db.platform_table()
        .get_item(Key={"pk": orch_partition(account_id), "sk": REC + rec_id}, ConsistentRead=consistent)
        .get("Item")
    )
    if not item or item.get("account_id") != account_id:
        raise not_found("Recommendation not found.")
    return item


def list_recommendations(account_id: str, params: dict[str, str], limit: int):
    status = (params.get("status") or "pending").strip()
    if status not in REC_STATUSES:
        raise validation_error([{"field": "status", "issue": "must be one of: " + ", ".join(REC_STATUSES)}])
    project_id = (params.get("project_id") or "").strip() or None
    rule_id = (params.get("rule_id") or "").strip() or None
    offset = decode_offset_cursor(params.get("cursor"), MAX_RECS_LOADED)
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(orch_partition(account_id)) & Key("sk").begins_with(REC),
        "ScanIndexForward": False,
    }
    loaded: list[dict[str, Any]] = []
    while len(loaded) < MAX_RECS_LOADED:
        resp = table.query(**kwargs)
        loaded.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    cutoff = int(now().timestamp())
    out = []
    for item in loaded[:MAX_RECS_LOADED]:
        if _int(item.get("expires_at"), cutoff + 1) <= cutoff:
            continue
        rec = public_recommendation(item)
        if status != "all" and rec.get("status") != status:
            continue
        if project_id and rec.get("project_id") != project_id:
            continue
        if rule_id and rec.get("rule_id") != rule_id:
            continue
        out.append(rec)
    page = out[offset : offset + limit]
    next_cursor = encode_cursor("off", offset + len(page)) if offset + len(page) < len(out) else None
    return page, next_cursor


def set_recommendation_status(
    account_id: str, rec_id: str, *, from_statuses: tuple[str, ...], version: int, sets: dict[str, Any]
) -> None:
    names = {f"#s{i}": k for i, k in enumerate(sets)}
    vals: dict[str, Any] = {f":s{i}": v for i, v in enumerate(sets.values())}
    vals.update({":v": version, ":next": version + 1})
    status_names = []
    for idx, status in enumerate(from_statuses):
        vals[f":f{idx}"] = status
        status_names.append(f":f{idx}")
    names["#st"] = "status"
    try:
        db.platform_table().update_item(
            Key={"pk": orch_partition(account_id), "sk": REC + rec_id},
            UpdateExpression="SET version = :next, " + ", ".join(f"#s{i} = :s{i}" for i in range(len(sets))),
            ConditionExpression=f"attribute_exists(sk) AND version = :v AND #st IN ({', '.join(status_names)})",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=vals,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                "The recommendation was already handled or changed. Reload and try again.", "recommendation_resolved"
            ) from exc
        raise
