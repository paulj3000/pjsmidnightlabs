"""AI Recommendation store (v0.6, spec section 25): create / get / list / decide / approve / reject / dismiss / apply /
expire / supersede, with a status machine, approval-hash binding, target-version re-checks and an audit entry for
every transition. Owned by PML03; feature modules (PML02, PML03, v0.7) only call ``create``.

Storage (platform table, ``pk = ACCT#<account_id>#AIREC``):

==============  ===================================================================================================
sk              item
==============  ===================================================================================================
REC#<rec_id>    one recommendation (``rec_id = airec_<ulid>``): kind, action, targets (with the versions seen when it
                was proposed), evidence, risks, costs, impact, status, approval and execution history
==============  ===================================================================================================

Status machine (``TRANSITIONS``; every write is conditional on the stored status and version)::

    draft -> proposed | awaiting_approval | rejected | expired | superseded
    proposed -> awaiting_approval | approved | rejected | expired | superseded
    awaiting_approval -> approved | rejected | expired | superseded
    approved -> executing | rejected | expired | superseded
    executing -> executed | failed
    executed, failed, rejected, expired, superseded: terminal

Approval binds to ``approval_hash`` = sha256 over the canonical JSON of (kind, action, targets incl. versions, scope =
project, impact, limits = costs). ``approve`` must send the hash it reviewed; ``apply`` recomputes the hash and
re-reads every versioned target: any difference marks the recommendation ``superseded`` (approval invalidated) and
nothing is applied. High and irreversible recommendations need an explicit confirmation phrase on approval.

Operating modes are enforced by ``ai_features.modes`` (advisory: no approval/apply at all). Applying runs a per-kind
executor (``ai_features.executors``) that calls the platform's existing code paths with the approving user as the
actor; it never approves or dispatches execution jobs and never touches Orchestrator settings.

Text fields are stored verbatim (control characters removed) and must be rendered as plain text by every consumer.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from shared import db
from shared.errors import ApiError, bad_request, conflict, not_found, validation_error
from shared.ids import is_ulid, ulid
from shared.pagination import decode_cursor, encode_cursor, parse_limit
from shared.platform_keys import TTL_ATTRIBUTE
from shared.timeutil import iso, now, now_iso, parse_iso

KINDS = (
    "task",
    "requirement",
    "priority_change",
    "agent_assignment",
    "execution_job",
    "qa_plan",
    "defect",
    "regression_tests",
    "external_sync",
    "project_status",
    "cancellation",
    "report",
)
IMPACTS = ("low", "medium", "high", "irreversible")
IMPACT_RANK = {name: idx for idx, name in enumerate(IMPACTS)}
# A model (or a feature) cannot under-declare risk: these kinds have a minimum impact.
KIND_MIN_IMPACT = {
    "execution_job": "high",
    "cancellation": "high",
    "external_sync": "high",
    "project_status": "medium",
    "agent_assignment": "medium",
    "priority_change": "low",
}
CONFIRM_IMPACTS = ("high", "irreversible")
CONFIRMATION_PHRASE = "APPROVE HIGH-IMPACT ACTION"
STATUSES = (
    "draft",
    "proposed",
    "awaiting_approval",
    "approved",
    "rejected",
    "executing",
    "executed",
    "failed",
    "expired",
    "superseded",
)
CREATE_STATUSES = ("draft", "proposed", "awaiting_approval")
OPEN_STATUSES = ("draft", "proposed", "awaiting_approval", "approved")
TERMINAL = ("rejected", "executed", "failed", "expired", "superseded")
TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"proposed", "awaiting_approval", "rejected", "expired", "superseded"}),
    "proposed": frozenset({"awaiting_approval", "approved", "rejected", "expired", "superseded"}),
    "awaiting_approval": frozenset({"approved", "rejected", "expired", "superseded"}),
    "approved": frozenset({"executing", "rejected", "expired", "superseded"}),
    "executing": frozenset({"executed", "failed"}),
    "executed": frozenset(),
    "failed": frozenset(),
    "rejected": frozenset(),
    "expired": frozenset(),
    "superseded": frozenset(),
}
TARGET_TYPES = (
    "task",
    "project",
    "requirement",
    "job",
    "agent_profile",
    "agent",
    "host",
    "defect",
    "qa_plan",
    "qa_case",
    "milestone",
    "integration",
    "repository",
)
REC_ID_RE = re.compile(r"^airec_[0-9a-z]{26}$")
PROJECT_RE = re.compile(r"^prj_[0-9a-z]{26}$")
FEATURE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
ACTION_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
TARGET_ID_RE = re.compile(r"^[A-Za-z0-9_.:/#@-]{1,200}$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
DEFAULT_TTL = timedelta(days=14)
MAX_TTL = timedelta(days=90)
MAX_ITEM_BYTES = 48 * 1024
MAX_TARGETS = 50
MAX_EVIDENCE = 50
MAX_RISKS = 20
MAX_HISTORY = 40
# Retention: the platform table's TTL attribute (``shared.platform_keys.TTL_ATTRIBUTE``, a NUMBER epoch) is set to
# business expiry + RETENTION_DAYS at create and to now + RETENTION_DAYS on every terminal transition. The business
# expiry (ISO) lives in ``business_expires_at``; items stored before the v0.6 fixes keep it as an ISO string in
# ``expires_at`` (read through ``business_expiry``) and gain the numeric TTL on their next terminal transition.
RETENTION_DAYS = 180
LIST_PAGES = 5


def partition(account_id: str) -> str:
    return f"ACCT#{account_id}#AIREC"


def rec_key(account_id: str, rec_id: str) -> dict[str, str]:
    return {"pk": partition(account_id), "sk": f"REC#{rec_id}"}


# ---------------------------------------------------------------- helpers


def _clean(value: Any, limit: int) -> str:
    return CONTROL_RE.sub("", str(value or "")).strip()[:limit]


def plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def _dynamo(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {str(k): _dynamo(v) for k, v in value.items() if v is not None}
    if isinstance(value, list | tuple):
        return [_dynamo(v) for v in value]
    return value


def _json_value(value: Any, path: str, issues: list[dict[str, str]], depth: int = 0) -> Any:
    """Bounded JSON (no NaN/inf, bounded depth, strings cleaned). Action params are data, never code."""
    if depth > 6:
        issues.append({"field": path, "issue": "nested too deeply"})
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            issues.append({"field": path, "issue": "must be a finite number"})
            return None
        return value
    if isinstance(value, Decimal):
        return value
    if isinstance(value, str):
        return CONTROL_RE.sub("", value)[:20000]
    if isinstance(value, list):
        if len(value) > 200:
            issues.append({"field": path, "issue": "too many items"})
            return None
        return [_json_value(v, f"{path}[{i}]", issues, depth + 1) for i, v in enumerate(value)]
    if isinstance(value, dict):
        if len(value) > 100:
            issues.append({"field": path, "issue": "too many keys"})
            return None
        out = {}
        for key, val in value.items():
            if not isinstance(key, str) or not key or len(key) > 64:
                issues.append({"field": path, "issue": "keys must be short strings"})
                continue
            out[key] = _json_value(val, f"{path}.{key}", issues, depth + 1)
        return out
    issues.append({"field": path, "issue": "unsupported value"})
    return None


def _canon(value: Any) -> Any:
    """The one normal form used for hashing: exactly what survives a DynamoDB round trip. Dict entries whose value is
    None are dropped (``_dynamo`` never stores them), and every number (int, float, Decimal) becomes an int when
    integral and a float otherwise, so ``2.0`` (create) and ``Decimal("2")`` (read back) hash the same."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, Decimal | float | int):
        number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
        return int(number) if number == number.to_integral_value() else float(number)
    if isinstance(value, dict):
        return {str(k): _canon(v) for k, v in value.items() if v is not None}
    if isinstance(value, list | tuple):
        return [_canon(v) for v in value]
    return value


def canonical(value: Any) -> str:
    return json.dumps(_canon(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def approval_hash(item: dict[str, Any]) -> str:
    """sha256 over exactly what an approval authorizes: the action, the targets with their versions, the scope and
    the limits/costs. Changing any of them after approval invalidates the approval. The material is canonicalised by
    ``canonical`` (None dropped, numbers normalised), so the in-memory item at create and the stored item at approve
    and apply hash identically."""
    material = {
        "rec": item.get("recommendation_id"),
        "kind": item.get("kind"),
        "action": item.get("action") or {},
        "targets": item.get("targets") or [],
        "scope": {"project_id": item.get("project_id")},
        "impact": item.get("impact"),
        "limits": item.get("costs") or {},
    }
    return hashlib.sha256(canonical(material).encode("utf-8")).hexdigest()


def requires_confirmation(item: dict[str, Any]) -> bool:
    return item.get("impact") in CONFIRM_IMPACTS


def _effective_impact(kind: str, impact: str) -> str:
    floor = KIND_MIN_IMPACT.get(kind)
    if floor and IMPACT_RANK[floor] > IMPACT_RANK[impact]:
        return floor
    return impact


def business_expiry(item: dict[str, Any]) -> str | None:
    """The recommendation's business expiry (ISO): ``business_expires_at``, or the legacy ISO ``expires_at``."""
    value = item.get("business_expires_at")
    if isinstance(value, str) and value:
        return value
    legacy = item.get(TTL_ATTRIBUTE)
    return legacy if isinstance(legacy, str) and legacy else None


def _retention_epoch(start: datetime) -> int:
    return int(start.timestamp()) + RETENTION_DAYS * 86400


def _is_expired(item: dict[str, Any]) -> bool:
    if item.get("status") not in OPEN_STATUSES:
        return False
    raw = business_expiry(item)
    if not raw:
        return False
    try:
        return parse_iso(str(raw)) <= now()
    except ValueError:
        return False


def public(item: dict[str, Any]) -> dict[str, Any]:
    status = item.get("status")
    if _is_expired(item):
        status = "expired"  # past its expiry: shown (and treated) as expired; persisted on the next write
    out = {
        "recommendation_id": item.get("recommendation_id"),
        "kind": item.get("kind"),
        "title": item.get("title"),
        "summary": item.get("summary"),
        "action": plain(item.get("action") or {}),
        "targets": plain(item.get("targets") or []),
        "evidence": plain(item.get("evidence") or []),
        "risks": list(item.get("risks") or []),
        "costs": plain(item.get("costs")) if item.get("costs") is not None else None,
        "expected_outcome": item.get("expected_outcome"),
        "impact": item.get("impact"),
        "declared_impact": item.get("declared_impact"),
        "requires_confirmation": requires_confirmation(item),
        "informational": item.get("kind") == "report",
        "project_id": item.get("project_id"),
        "source_run_id": item.get("source_run_id"),
        "feature": item.get("feature"),
        "status": status,
        "expires_at": business_expiry(item),  # API field: the business expiry (never the TTL epoch)
        "approval_hash": item.get("approval_hash"),
        "approval": plain(item.get("approval")) if item.get("approval") else None,
        "result": plain(item.get("result")) if item.get("result") else None,
        "error": plain(item.get("error")) if item.get("error") else None,
        "superseded_by": item.get("superseded_by"),
        "history": plain(item.get("history") or []),
        "simulated": bool(item.get("simulated")),
        "label": "Simulated" if item.get("simulated") else None,
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
        "updated_at": item.get("updated_at"),
        "version": int(item.get("version") or 1),
    }
    return out


def _audit(account_id: str, actor: str, action: str, item: dict[str, Any], extra: dict[str, Any] | None = None) -> None:
    from activity.service import record_audit

    details = {
        "kind": item.get("kind"),
        "impact": item.get("impact"),
        "project_id": item.get("project_id"),
        "feature": item.get("feature"),
        "source_run_id": item.get("source_run_id"),
        "approval_hash": (item.get("approval_hash") or "")[:16] or None,
        **(extra or {}),
    }
    record_audit(
        account_id,
        actor,
        action,
        "ai_recommendation",
        item.get("recommendation_id"),
        {k: v for k, v in details.items() if v is not None},
    )


# ---------------------------------------------------------------- validation


def _validate_targets(value: Any, issues: list[dict[str, str]]) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_TARGETS:
        issues.append({"field": "targets", "issue": f"must be a list of at most {MAX_TARGETS} targets"})
        return []
    out = []
    for idx, target in enumerate(value):
        path = f"targets[{idx}]"
        if not isinstance(target, dict) or set(target) - {"type", "id", "version", "project_id", "label"}:
            issues.append({"field": path, "issue": "must be {type, id, version?, project_id?, label?}"})
            continue
        ttype, tid, version = target.get("type"), target.get("id"), target.get("version")
        if ttype not in TARGET_TYPES:
            issues.append({"field": f"{path}.type", "issue": "unknown target type"})
            continue
        if not isinstance(tid, str) or not TARGET_ID_RE.match(tid):
            issues.append({"field": f"{path}.id", "issue": "must be an identifier"})
            continue
        if version is not None and (not isinstance(version, int) or isinstance(version, bool) or version < 0):
            issues.append({"field": f"{path}.version", "issue": "must be a non-negative integer or null"})
            continue
        entry: dict[str, Any] = {"type": ttype, "id": tid, "version": version}
        pid = target.get("project_id")
        if pid is not None:
            if not isinstance(pid, str) or not PROJECT_RE.match(pid):
                issues.append({"field": f"{path}.project_id", "issue": "must be a project id"})
                continue
            entry["project_id"] = pid
        if target.get("label") is not None:
            entry["label"] = _clean(target.get("label"), 200)
        out.append(entry)
    return out


def _validate_evidence(value: Any, issues: list[dict[str, str]]) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_EVIDENCE:
        issues.append({"field": "evidence", "issue": f"must be a list of at most {MAX_EVIDENCE} entries"})
        return []
    out = []
    for idx, entry in enumerate(value):
        if isinstance(entry, str):
            entry = {"ref": entry}
        if not isinstance(entry, dict) or not isinstance(entry.get("ref"), str) or not entry["ref"]:
            issues.append({"field": f"evidence[{idx}]", "issue": "must be {ref, note?}"})
            continue
        clean = {"ref": _clean(entry["ref"], 200)}
        if entry.get("note") is not None:
            clean["note"] = _clean(entry.get("note"), 1000)
        if entry.get("source") is not None:
            clean["source"] = _clean(entry.get("source"), 100)
        out.append(clean)
    return out


def _validate_costs(value: Any, issues: list[dict[str, str]]) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.append({"field": "costs", "issue": "must be an object or null"})
        return None
    return _json_value(value, "costs", issues)


def _derive_simulated(account_id: str, source_run_id: str | None) -> bool:
    if not source_run_id:
        return False
    try:
        from ai_engine import runs

        run = runs.get_item(account_id, source_run_id)
    except Exception:
        return False
    return bool(run and run.get("simulated"))


# ---------------------------------------------------------------- create / read


def create(
    account_id: str,
    *,
    kind: str,
    title: str,
    summary: str,
    action: dict,
    targets: list[dict],
    evidence: list[dict],
    risks: list[str],
    costs: dict | None,
    expected_outcome: str,
    impact: str,
    project_id: str | None,
    source_run_id: str | None,
    feature: str,
    status: str = "proposed",
    expires_at: str | None = None,
    actor: str = "ai",
    simulated: bool | None = None,
) -> dict:
    """Store a pending recommendation for ``account_id`` (the authenticated / run account, never a model value).

    ``simulated``: pass it explicitly from ``on_result`` (``outcome.simulated``): the run record is not final while
    ``on_result`` runs. ``None`` falls back to reading it from the ``source_run_id`` run record.

    Raises ``ApiError`` 422 ``validation_error`` on invalid input. Never executes anything.
    """
    issues: list[dict[str, str]] = []
    if kind not in KINDS:
        issues.append({"field": "kind", "issue": "must be one of: " + ", ".join(KINDS)})
    if impact not in IMPACTS:
        issues.append({"field": "impact", "issue": "must be one of: " + ", ".join(IMPACTS)})
    if status not in CREATE_STATUSES:
        issues.append({"field": "status", "issue": "a new recommendation must be draft, proposed or awaiting_approval"})
    clean_title = _clean(title, 200)
    if not clean_title:
        issues.append({"field": "title", "issue": "required"})
    if not isinstance(action, dict) or set(action) - {"type", "params"}:
        issues.append({"field": "action", "issue": "must be {type, params}"})
        action = {}
    op = action.get("type")
    if action and (not isinstance(op, str) or not ACTION_TYPE_RE.match(op)):
        issues.append({"field": "action.type", "issue": "must be a lower-case operation name"})
    params = action.get("params") if action else {}
    if params is None:
        params = {}
    if not isinstance(params, dict):
        issues.append({"field": "action.params", "issue": "must be an object"})
        params = {}
    clean_params = _json_value(params, "action.params", issues)
    clean_targets = _validate_targets(targets, issues)
    clean_evidence = _validate_evidence(evidence, issues)
    if risks is None:
        risks = []
    if not isinstance(risks, list) or len(risks) > MAX_RISKS:
        issues.append({"field": "risks", "issue": f"must be a list of at most {MAX_RISKS} strings"})
        risks = []
    clean_risks = [_clean(r, 500) for r in risks if isinstance(r, str) and r.strip()]
    clean_costs = _validate_costs(costs, issues)
    if not isinstance(feature, str) or not FEATURE_RE.match(feature) or len(feature) > 80:
        issues.append({"field": "feature", "issue": "must be a feature name"})
    if project_id is not None and (not isinstance(project_id, str) or not PROJECT_RE.match(project_id)):
        issues.append({"field": "project_id", "issue": "must be a project id"})
    if source_run_id is not None and (not isinstance(source_run_id, str) or len(source_run_id) > 64):
        issues.append({"field": "source_run_id", "issue": "must be a run id"})
    at = now()
    if expires_at is None:
        expiry = at + DEFAULT_TTL
    else:
        try:
            expiry = parse_iso(str(expires_at))
        except ValueError:
            issues.append({"field": "expires_at", "issue": "must be an ISO-8601 time"})
            expiry = at + DEFAULT_TTL
        if expiry <= at or expiry > at + MAX_TTL:
            issues.append({"field": "expires_at", "issue": "must be in the future and at most 90 days ahead"})
    if issues:
        raise validation_error(issues[:20])
    if project_id is not None:
        from projects.service import project_exists

        if not project_exists(account_id, project_id):
            raise not_found("Project not found.")
    for target in clean_targets:
        if target.get("project_id") and target["project_id"] != project_id:
            issue = "targets must belong to the recommendation's project"
            raise validation_error([{"field": "targets", "issue": issue}])
    rec_id = f"airec_{ulid(at).lower()}"
    effective = _effective_impact(kind, impact)
    item: dict[str, Any] = {
        **rec_key(account_id, rec_id),
        "account_id": account_id,
        "recommendation_id": rec_id,
        "kind": kind,
        "title": clean_title,
        "summary": _clean(summary, 4000),
        "action": {"type": op, "params": clean_params or {}},
        "targets": clean_targets,
        "evidence": clean_evidence,
        "risks": clean_risks,
        "costs": clean_costs,
        "expected_outcome": _clean(expected_outcome, 2000),
        "impact": effective,
        "declared_impact": impact if effective != impact else None,
        "project_id": project_id,
        "source_run_id": source_run_id,
        "feature": feature,
        "status": status,
        "business_expires_at": iso(expiry),
        TTL_ATTRIBUTE: _retention_epoch(expiry),  # never deleted before its business expiry + retention
        "simulated": bool(simulated) if simulated is not None else _derive_simulated(account_id, source_run_id),
        "created_at": iso(at),
        "created_by": _clean(actor, 200) or "ai",
        "updated_at": iso(at),
        "version": 1,
    }
    item["approval_hash"] = approval_hash(item)
    item["history"] = [{"at": iso(at), "actor": item["created_by"], "to": status, "event": "created"}]
    stored = _dynamo({k: v for k, v in item.items() if v is not None})
    if len(canonical(stored).encode("utf-8")) > MAX_ITEM_BYTES:
        raise validation_error([{"field": "$", "issue": "recommendation is too large"}])
    db.platform_table().put_item(Item=stored, ConditionExpression="attribute_not_exists(sk)")
    _audit(account_id, item["created_by"], "ai.recommendation.created", item, {"status": status})
    return public(stored)


def get_item(account_id: str, rec_id: str, *, consistent: bool = True) -> dict[str, Any] | None:
    if not isinstance(rec_id, str) or not REC_ID_RE.match(rec_id):
        return None
    item = db.platform_table().get_item(Key=rec_key(account_id, rec_id), ConsistentRead=consistent).get("Item")
    if not item or item.get("account_id") != account_id:
        return None
    return item


def _must(account_id: str, rec_id: str) -> dict[str, Any]:
    item = get_item(account_id, rec_id)
    if item is None:
        raise not_found("Recommendation not found.")
    return item


def get(account_id: str, rec_id: str) -> dict[str, Any]:
    return public(_must(account_id, rec_id))


def _csv(raw: str | None, allowed: tuple[str, ...], name: str) -> set[str]:
    if not raw:
        return set()
    values = {v.strip() for v in raw.split(",") if v.strip()}
    if not values <= set(allowed):
        raise bad_request(f"Unknown {name} filter.", "invalid_filter")
    return values


def list_recommendations(account_id: str, params: dict[str, str] | None = None) -> tuple[list[dict], dict]:
    """Newest first. Filters: status (csv), kind (csv), project_id, feature, source_run_id. The cursor carries only a
    recommendation ULID; the key is rebuilt from the authenticated account, so it can never reach another tenant."""
    params = params or {}
    limit = parse_limit(params.get("limit"), 25, 100)
    position = decode_cursor(params.get("cursor"), "airec")
    if position is not None and (not isinstance(position, str) or not is_ulid(position.upper())):
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    statuses = _csv(params.get("status"), STATUSES, "status")
    kinds = _csv(params.get("kind"), KINDS, "kind")
    project_id = params.get("project_id") or None
    if project_id is not None and not PROJECT_RE.match(project_id):
        raise bad_request("Invalid project filter.", "invalid_filter")
    feature = params.get("feature") or None
    run_id = params.get("source_run_id") or None
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(partition(account_id)) & Key("sk").begins_with("REC#"),
        "ScanIndexForward": False,
        "Limit": 100,
    }
    if position:
        kwargs["ExclusiveStartKey"] = rec_key(account_id, f"airec_{position.lower()}")
    out: list[dict] = []
    last = None
    more = False
    for _ in range(LIST_PAGES):  # bounded scanning when filters are used
        resp = db.platform_table().query(**kwargs)
        items = resp.get("Items", [])
        for idx, item in enumerate(items):
            if item.get("account_id") != account_id:
                continue
            last = item
            view = public(item)
            if statuses and view["status"] not in statuses:
                continue
            if kinds and view["kind"] not in kinds:
                continue
            if project_id and view["project_id"] != project_id:
                continue
            if feature and view["feature"] != feature:
                continue
            if run_id and view["source_run_id"] != run_id:
                continue
            out.append(view)
            if len(out) >= limit:
                more = idx < len(items) - 1 or bool(resp.get("LastEvaluatedKey"))
                break
        if len(out) >= limit:
            break
        if not resp.get("LastEvaluatedKey"):
            more = False
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    else:
        more = True
    cursor = encode_cursor("airec", last["recommendation_id"][6:]) if more and last else None
    return out, {"limit": limit, "next_cursor": cursor}


# ---------------------------------------------------------------- transitions


def _transition(
    account_id: str,
    item: dict[str, Any],
    to: str,
    actor: str,
    *,
    event: str,
    sets: dict[str, Any] | None = None,
    audit_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    current = item.get("status")
    if to not in TRANSITIONS.get(current, frozenset()):
        raise conflict(f"A {current} recommendation cannot become {to}.", "invalid_transition")
    version = int(item.get("version") or 1)
    at = now_iso()
    entry = {"at": at, "actor": _clean(actor, 200), "from": current, "to": to, "event": event}
    if audit_extra and audit_extra.get("reason"):
        entry["reason"] = _clean(audit_extra["reason"], 500)
    history = [*list(item.get("history") or []), entry][-MAX_HISTORY:]
    values = {"status": to, "updated_at": at, "version": version + 1, "history": history, **(sets or {})}
    if to in TERMINAL:
        legacy = business_expiry(item)
        if legacy and not item.get("business_expires_at"):
            values["business_expires_at"] = legacy  # keep a pre-fix item's business expiry before replacing it
        values[TTL_ATTRIBUTE] = _retention_epoch(now())
    names = {f"#k{i}": k for i, k in enumerate(values)}
    expr = "SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(values)))
    attr_values = {f":v{i}": _dynamo(v) for i, v in enumerate(values.values())}
    attr_values.update({":from": current, ":ver": version, ":acct": account_id})
    try:
        db.platform_table().update_item(
            Key=rec_key(account_id, item["recommendation_id"]),
            UpdateExpression=expr,
            ConditionExpression="#status = :from AND #version = :ver AND account_id = :acct",
            ExpressionAttributeNames={**names, "#status": "status", "#version": "version"},
            ExpressionAttributeValues=attr_values,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                "The recommendation was changed concurrently. Reload and retry.", "recommendation_conflict"
            ) from exc
        raise
    updated = {**item, **values}
    _audit(account_id, actor, f"ai.recommendation.{event}", updated, {"from": current, "to": to, **(audit_extra or {})})
    return updated


def _expire_if_due(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    if _is_expired(item):
        _transition(account_id, item, "expired", actor, event="expired", audit_extra={"reason": "expiry passed"})
        raise conflict("This recommendation has expired.", "recommendation_expired")
    return item


def supersede(
    account_id: str,
    rec_id: str,
    actor: str,
    *,
    reason: str,
    superseded_by: str | None = None,
) -> dict[str, Any]:
    item = _must(account_id, rec_id)
    return public(_supersede_item(account_id, item, actor, reason=reason, superseded_by=superseded_by))


def _supersede_item(
    account_id: str, item: dict[str, Any], actor: str, *, reason: str, superseded_by: str | None = None
) -> dict[str, Any]:
    sets: dict[str, Any] = {"approval": None}
    if item.get("approval"):
        sets["approval"] = {**dict(item["approval"]), "invalidated": True, "invalidated_reason": _clean(reason, 300)}
    if superseded_by:
        if not REC_ID_RE.match(superseded_by):
            raise bad_request("superseded_by must be a recommendation id.")
        sets["superseded_by"] = superseded_by
    return _transition(
        account_id, item, "superseded", actor, event="superseded", sets=sets, audit_extra={"reason": reason}
    )


def target_drift(account_id: str, item: dict[str, Any]) -> list[dict[str, Any]]:
    """Targets whose current version differs from the version captured at proposal time (or that are gone).

    Targets without a captured version are not compared. A versioned target of a type this platform cannot re-read
    counts as drifted (fail closed)."""
    from ai_features import targets as target_store

    drift = []
    for target in item.get("targets") or []:
        expected = target.get("version")
        if expected is None:
            continue
        current = target_store.current_version(account_id, item.get("project_id"), target)
        if current is None or int(current) != int(expected):
            drift.append(
                {"type": target.get("type"), "id": target.get("id"), "expected": int(expected), "current": current}
            )
    return drift


def approve(
    account_id: str,
    rec_id: str,
    actor: str,
    *,
    expected_hash: str | None,
    confirmation: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    from ai_features import executors, modes

    item = _must(account_id, rec_id)
    modes.require_approve(account_id, item)
    if item.get("status") not in ("proposed", "awaiting_approval"):
        raise conflict(f"A {item.get('status')} recommendation cannot be approved.", "invalid_transition")
    _expire_if_due(account_id, item, actor)
    stored_hash = item.get("approval_hash")
    if not expected_hash or expected_hash != stored_hash or approval_hash(item) != stored_hash:
        raise conflict(
            "The recommendation changed since you reviewed it (approval hash mismatch). Reload and review it again.",
            "approval_hash_mismatch",
        )
    if requires_confirmation(item) and confirmation != CONFIRMATION_PHRASE:
        raise ApiError(
            422,
            "confirmation_required",
            f"This is a {item.get('impact')}-impact recommendation. Type {CONFIRMATION_PHRASE!r} to approve it.",
        )
    executors.check_supported(item)
    drift = target_drift(account_id, item)
    if drift:
        _supersede_item(account_id, item, actor, reason="target changed before approval")
        raise conflict(
            "A resource this recommendation acts on has changed since it was proposed; it was marked superseded.",
            "recommendation_stale",
        )
    approval = {
        "approved_by": _clean(actor, 200),
        "approved_at": now_iso(),
        "hash": stored_hash,
        "confirmed": bool(requires_confirmation(item)),
        "note": _clean(note, 500) or None,
        "target_versions": [{"type": t["type"], "id": t["id"], "version": t.get("version")} for t in item["targets"]],
    }
    updated = _transition(
        account_id, item, "approved", actor, event="approved", sets={"approval": approval}, audit_extra={"note": note}
    )
    return public(updated)


def reject(account_id: str, rec_id: str, actor: str, *, reason: str | None = None, dismiss: bool = False) -> dict:
    """Reject (or dismiss) a recommendation. Allowed in every mode: it changes nothing outside the recommendation."""
    item = _must(account_id, rec_id)
    if item.get("status") not in ("draft", "proposed", "awaiting_approval", "approved"):
        raise conflict(f"A {item.get('status')} recommendation cannot be rejected.", "invalid_transition")
    event = "dismissed" if dismiss else "rejected"
    sets = {"decision": event}
    if item.get("approval"):
        sets["approval"] = {**dict(item["approval"]), "invalidated": True, "invalidated_reason": event}
    updated = _transition(account_id, item, "rejected", actor, event=event, sets=sets, audit_extra={"reason": reason})
    return public(updated)


def expire(account_id: str, rec_id: str, actor: str, *, reason: str | None = None) -> dict[str, Any]:
    item = _must(account_id, rec_id)
    if item.get("status") not in OPEN_STATUSES:
        raise conflict(f"A {item.get('status')} recommendation cannot expire.", "invalid_transition")
    updated = _transition(
        account_id, item, "expired", actor, event="expired", audit_extra={"reason": reason or "expired by user"}
    )
    return public(updated)


def submit(account_id: str, rec_id: str, actor: str) -> dict[str, Any]:
    """draft/proposed -> awaiting_approval (a person asks for a decision)."""
    item = _must(account_id, rec_id)
    _expire_if_due(account_id, item, actor)
    return public(_transition(account_id, item, "awaiting_approval", actor, event="submitted"))


def apply(
    account_id: str,
    rec_id: str,
    actor: str,
    *,
    expected_hash: str | None = None,
    auto_rule: str | None = None,
) -> dict[str, Any]:
    """Apply an approved recommendation through its executor (existing platform code, ``actor`` as the user).

    ``auto_rule`` is set only by ``auto_apply`` (policy mode); it records the policy rule as the approval."""
    from ai_features import executors, modes

    item = _must(account_id, rec_id)
    modes.require_apply(account_id, item)
    if item.get("status") != "approved":
        raise conflict("Only an approved recommendation can be applied.", "not_approved")
    _expire_if_due(account_id, item, actor)
    approval = item.get("approval") or {}
    current_hash = approval_hash(item)
    if (
        not approval.get("hash")
        or approval.get("hash") != current_hash
        or item.get("approval_hash") != current_hash
        or (expected_hash is not None and expected_hash != current_hash)
    ):
        _supersede_item(account_id, item, actor, reason="approval no longer matches the action")
        raise conflict(
            "The approved action no longer matches this recommendation; the approval was invalidated.",
            "approval_invalidated",
        )
    drift = target_drift(account_id, item)
    if drift:
        _supersede_item(account_id, item, actor, reason="target changed after approval")
        raise conflict(
            "A resource this recommendation acts on changed after approval; the approval was invalidated and "
            "nothing was applied.",
            "recommendation_stale",
        )
    refusal = executors.preflight(account_id, item)
    if refusal is not None:
        _audit(account_id, actor, "ai.recommendation.apply_refused", item, {"code": refusal.code})
        raise refusal
    item = _transition(account_id, item, "executing", actor, event="executing", audit_extra={"auto_rule": auto_rule})
    try:
        result = executors.execute(account_id, item, actor)
    except ApiError as err:
        failed = _transition(
            account_id,
            item,
            "failed",
            actor,
            event="failed",
            sets={"error": {"code": err.code, "message": _clean(err.message, 500)}},
            audit_extra={"code": err.code},
        )
        return public(failed)
    except Exception as exc:  # never leave a recommendation executing
        failed = _transition(
            account_id,
            item,
            "failed",
            actor,
            event="failed",
            sets={"error": {"code": "executor_error", "message": "The action failed unexpectedly."}},
            audit_extra={"code": type(exc).__name__},
        )
        return public(failed)
    done = _transition(
        account_id, item, "executed", actor, event="executed", sets={"result": result}, audit_extra={"result": result}
    )
    return public(done)


def auto_apply(account_id: str, rec_id: str) -> dict[str, Any] | None:
    """Policy mode only: approve + apply a low-impact recommendation covered by an owner-enabled rule. Returns the
    applied recommendation, or None when no policy covers it (it then simply waits for a person)."""
    from ai_features import modes

    item = get_item(account_id, rec_id)
    if item is None or item.get("status") not in ("proposed", "awaiting_approval"):
        return None
    allowed, rule = modes.auto_apply_allowed(account_id, item)
    if not allowed or requires_confirmation(item):
        return None
    approval = {
        "approved_by": modes.POLICY_ACTOR,
        "approved_at": now_iso(),
        "hash": item["approval_hash"],
        "confirmed": False,
        "policy_rule": rule,
        "target_versions": [],
    }
    item = _transition(
        account_id,
        item,
        "approved",
        modes.POLICY_ACTOR,
        event="approved",
        sets={"approval": approval},
        audit_extra={"policy_rule": rule},
    )
    return apply(account_id, rec_id, modes.POLICY_ACTOR, auto_rule=rule)


DECISIONS = ("approve", "reject", "dismiss", "expire", "submit", "apply")


def decide(account_id: str, rec_id: str, decision: str, payload: dict[str, Any] | None, actor: str) -> dict:
    """One entry point for the API: approve | reject | dismiss | expire | submit | apply."""
    payload = payload or {}
    if not isinstance(payload, dict):
        raise bad_request("The request body must be a JSON object.")
    if decision == "approve":
        _only(payload, {"approval_hash", "confirmation", "note"})
        return approve(
            account_id,
            rec_id,
            actor,
            expected_hash=_opt_str(payload, "approval_hash"),
            confirmation=_opt_str(payload, "confirmation"),
            note=_opt_str(payload, "note"),
        )
    if decision in ("reject", "dismiss"):
        _only(payload, {"reason"})
        return reject(account_id, rec_id, actor, reason=_opt_str(payload, "reason"), dismiss=decision == "dismiss")
    if decision == "expire":
        _only(payload, {"reason"})
        return expire(account_id, rec_id, actor, reason=_opt_str(payload, "reason"))
    if decision == "submit":
        _only(payload, set())
        return submit(account_id, rec_id, actor)
    if decision == "apply":
        _only(payload, {"approval_hash"})
        return apply(account_id, rec_id, actor, expected_hash=_opt_str(payload, "approval_hash"))
    raise bad_request("Unknown decision.", "invalid_decision")


def _only(payload: dict[str, Any], allowed: set[str]) -> None:
    extra = set(payload) - allowed
    if extra:
        raise bad_request("Unknown field(s): " + ", ".join(sorted(str(k)[:40] for k in extra)[:5]))


def _opt_str(payload: dict[str, Any], name: str) -> str | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 2000:
        raise bad_request(f"{name} must be a string.")
    return value
