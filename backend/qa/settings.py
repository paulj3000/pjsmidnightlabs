"""QA Manager: per-project QA settings (``SETTINGS`` item).

``GET`` returns the stored settings or the defaults when nothing was saved yet
(a virtual ``version`` of 1). ``PUT`` validates, applies optimistic concurrency
and is audited. Other modules read the effective policy through
:func:`get_qa_settings`.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_audit
from shared import db
from shared.config import get_settings
from shared.errors import conflict
from shared.ids import ulid
from shared.responses import ok
from shared.timeutil import now_iso

from . import common
from .common import Issues
from .keys import SETTINGS_SK, qa_partition

MAX_GATES = 30
GATE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
GATE_LABELS = {
    "manual_plans": "Manual test plans",
    "automated_suites": "Automated test suites",
    "github_checks": "GitHub checks",
    "code_review": "Code review",
    "defect_threshold": "Defect threshold",
    "regression": "Regression suite",
    "security": "Security testing",
    "performance": "Performance testing",
    "owner_approval": "Owner approval",
}
# Allowed config keys per gate type: name -> kind ("ids:<kind>", "strings", "int", "id:<kind>").
GATE_CONFIG: dict[str, dict[str, str]] = {
    "manual_plans": {"plan_ids": "ids:plan"},
    "automated_suites": {"suites": "strings"},
    "github_checks": {"check_names": "strings"},
    "code_review": {"min_approvals": "int:0:20"},
    "defect_threshold": {
        "max_critical": "int:0:10000",
        "max_high": "int:0:10000",
        "max_medium": "int:0:10000",
        "max_low": "int:0:10000",
    },
    "regression": {"recommendation_id": "id:recommendation"},
    "security": {"suites": "strings", "plan_ids": "ids:plan"},
    "performance": {"suites": "strings", "plan_ids": "ids:plan"},
    "owner_approval": {},
}
READ_ONLY_FIELDS = {"project_id", "version", "updated_at"}
WRITABLE_FIELDS = {"require_verification_to_close", "default_gates", "evidence_retention_days", "expected_version"}


def plain(value: Any) -> Any:
    """Convert DynamoDB Decimals (recursively) into ints/floats."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, set):
        return sorted(plain(v) for v in value)
    return value


def default_gates() -> list[dict[str, Any]]:
    def gate(kind: str, config: dict[str, Any]) -> dict[str, Any]:
        return {
            "gate_id": f"default_{kind}",
            "type": kind,
            "label": GATE_LABELS[kind],
            "required": True,
            "config": config,
        }

    return [
        gate("manual_plans", {"plan_ids": []}),
        gate("automated_suites", {"suites": []}),
        gate("github_checks", {"check_names": []}),
        gate("code_review", {"min_approvals": 1}),
        gate("defect_threshold", {"max_critical": 0, "max_high": 0}),
        gate("owner_approval", {}),
    ]


def default_settings(project_id: str) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "require_verification_to_close": True,
        "default_gates": default_gates(),
        "evidence_retention_days": get_settings().qa_evidence_retention_days,
        "version": 1,
    }


def _public(item: dict[str, Any], project_id: str) -> dict[str, Any]:
    out = default_settings(project_id)
    for key in ("require_verification_to_close", "default_gates", "evidence_retention_days", "updated_at"):
        if key in item:
            out[key] = plain(item[key])
    out["version"] = int(item.get("version", 1))
    return out


def get_qa_settings(account_id: str, project_id: str) -> dict[str, Any]:
    """Effective QA settings of a project (defaults when none are stored)."""
    item = common.get_item(qa_partition(account_id, project_id), SETTINGS_SK, consistent=True)
    if not item or item.get("account_id") != account_id:
        return default_settings(project_id)
    return _public(item, project_id)


def validate_gates(value: Any, issues: Issues, name: str = "default_gates") -> list[dict[str, Any]] | None:
    """Validate a QualityGate list (also usable by the readiness module)."""
    if not isinstance(value, list) or len(value) > MAX_GATES:
        issues.add(name, f"must be a list of at most {MAX_GATES} gates")
        return None
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, gate in enumerate(value):
        field = f"{name}[{idx}]"
        if not isinstance(gate, dict):
            issues.add(field, "must be an object")
            continue
        unknown = set(gate) - {"gate_id", "type", "label", "required", "config"}
        if unknown:
            issues.add(f"{field}.{sorted(unknown)[0]}", "unknown field")
            continue
        kind = gate.get("type")
        if kind not in common.GATE_TYPES:
            issues.add(f"{field}.type", "must be one of: " + ", ".join(common.GATE_TYPES))
            continue
        gate_id = gate.get("gate_id") or f"gate_{ulid().lower()}"
        if not isinstance(gate_id, str) or not GATE_ID_RE.match(gate_id):
            issues.add(f"{field}.gate_id", "must be 1-64 of A-Z a-z 0-9 _ -")
            continue
        if gate_id in seen:
            issues.add(f"{field}.gate_id", "must be unique")
            continue
        seen.add(gate_id)
        local = Issues()
        label = common.text(gate, "label", 200, local) or GATE_LABELS[kind]
        required = gate.get("required", True)
        if not isinstance(required, bool):
            local.add("required", "must be a boolean")
        config = _validate_config(kind, gate.get("config"), local)
        for entry in local:
            issues.add(f"{field}.{entry['field']}", entry["issue"])
        if local:
            continue
        out.append({"gate_id": gate_id, "type": kind, "label": label, "required": required, "config": config})
    return out


def _validate_config(kind: str, value: Any, issues: Issues) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        issues.add("config", "must be an object")
        return {}
    allowed = GATE_CONFIG[kind]
    out: dict[str, Any] = {}
    for key, raw in value.items():
        spec = allowed.get(key)
        if spec is None:
            issues.add(f"config.{str(key)[:32]}", f"is not a valid setting for a {kind} gate")
            continue
        if spec.startswith("ids:"):
            id_kind = spec.split(":", 1)[1]
            if not isinstance(raw, list) or len(raw) > 50 or not all(common.is_id(id_kind, v) for v in raw):
                issues.add(f"config.{key}", f"must be a list of at most 50 {id_kind} ids")
                continue
            out[key] = list(dict.fromkeys(raw))
        elif spec == "strings":
            parsed = common.string_list({key: raw}, key, issues, max_items=50, max_length=200)
            if parsed is not None:
                out[key] = parsed
        elif spec.startswith("int:"):
            _, low, high = spec.split(":")
            if isinstance(raw, bool) or not isinstance(raw, int) or not int(low) <= raw <= int(high):
                issues.add(f"config.{key}", f"must be an integer between {low} and {high}")
                continue
            out[key] = raw
        elif spec.startswith("id:"):
            id_kind = spec.split(":", 1)[1]
            if raw is None:
                continue
            if not common.is_id(id_kind, raw):
                issues.add(f"config.{key}", f"must be a {id_kind} id")
                continue
            out[key] = raw
    return out


def update_settings(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    payload = common.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in WRITABLE_FIELDS and key not in READ_ONLY_FIELDS:
            issues.add(key, "unknown field")
    expected = common.expected_version(payload, issues)
    changes: dict[str, Any] = {}
    if "require_verification_to_close" in payload:
        value = payload["require_verification_to_close"]
        if not isinstance(value, bool):
            issues.add("require_verification_to_close", "must be a boolean")
        else:
            changes["require_verification_to_close"] = value
    if "default_gates" in payload:
        gates = validate_gates(payload["default_gates"], issues)
        if gates is not None:
            changes["default_gates"] = gates
    if "evidence_retention_days" in payload:
        maximum = get_settings().qa_evidence_retention_days
        days = common.integer(payload, "evidence_retention_days", issues, minimum=1, maximum=maximum)
        if payload["evidence_retention_days"] is None:
            issues.add("evidence_retention_days", f"must be an integer between 1 and {maximum}")
        elif days is not None:
            changes["evidence_retention_days"] = days
    issues.raise_if_any()

    stored = common.get_item(pk, SETTINGS_SK, consistent=True)
    current = _public(stored, project_id) if stored else default_settings(project_id)
    version = common.check_expected(current, expected, "QA settings")
    if not changes:
        return current
    at = now_iso()
    if stored:
        common.versioned_update(
            pk,
            SETTINGS_SK,
            current_version=version,
            sets={**changes, "updated_at": at, "updated_by": actor[:200]},
            label="QA settings",
        )
    else:
        item = {
            **current,
            **changes,
            "pk": pk,
            "sk": SETTINGS_SK,
            "account_id": account_id,
            "project_id": project_id,
            "version": version + 1,
            "updated_at": at,
            "updated_by": actor[:200],
        }
        try:
            db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise conflict(
                    "The QA settings were changed by someone else. Reload and try again.", "version_conflict"
                ) from exc
            raise
    record_audit(account_id, actor, "qa.settings_updated", "qa_settings", project_id, {"fields": sorted(changes)})
    return get_qa_settings(account_id, project_id)


def get_settings_route(ctx):
    common.require_project(ctx.account_id, ctx.path("projectId"))
    return ok(get_qa_settings(ctx.account_id, ctx.path("projectId")))


def put_settings_route(ctx):
    ctx.require_active()
    return ok(update_settings(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "GET /v1/qa/projects/{projectId}/settings": get_settings_route,
    "PUT /v1/qa/projects/{projectId}/settings": put_settings_route,
}
