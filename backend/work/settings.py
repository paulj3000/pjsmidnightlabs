"""Task Manager: per-project workflow policy (``SETTINGS`` item in the work partition).

``GET`` returns the stored policy or the defaults when nothing was saved yet (a
virtual ``version`` of 1). ``PUT`` validates, applies optimistic concurrency and
is audited. A policy may only *remove* edges of the default workflow
(``disabled_transitions``) or relax the completion rule; it can never add edges.
Other modules read the effective policy through :func:`get_work_settings`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from shared import db
from shared.errors import conflict
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .keys import SETTINGS_SK, work_partition

MAX_DISABLED = 100
MAX_CATALOG = 100
MAX_WIP = 10000
BOOL_FIELDS = (
    "require_verification_before_completion",
    "allow_dependency_override",
    "require_acceptance_criteria_for_qa",
)
READ_ONLY_FIELDS = {"project_id", "version", "updated_at", "updated_by"}
WRITABLE_FIELDS = {*BOOL_FIELDS, "disabled_transitions", "wip_limits", "subsystems", "components", "expected_version"}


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


def default_settings(project_id: str) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "version": 1,
        "require_verification_before_completion": True,
        "allow_dependency_override": False,
        "disabled_transitions": [],
        "require_acceptance_criteria_for_qa": True,
        "wip_limits": {},
        "subsystems": [],
        "components": [],
        "updated_at": None,
        "updated_by": None,
    }


def _public(item: dict[str, Any], project_id: str) -> dict[str, Any]:
    out = default_settings(project_id)
    for key in (*BOOL_FIELDS, "disabled_transitions", "wip_limits", "subsystems", "components"):
        if key in item:
            out[key] = plain(item[key])
    out["disabled_transitions"] = [list(pair) for pair in out["disabled_transitions"]]
    out["updated_at"] = item.get("updated_at")
    out["updated_by"] = item.get("updated_by")
    out["version"] = int(item.get("version", 1))
    return out


def get_work_settings(account_id: str, project_id: str) -> dict[str, Any]:
    """Effective workflow policy of a project (defaults when none is stored). Caller checks the project."""
    item = c.get_item(work_partition(account_id, project_id), SETTINGS_SK, consistent=True)
    if not item or item.get("account_id") != account_id:
        return default_settings(project_id)
    return _public(item, project_id)


def disabled_edges(policy: dict[str, Any]) -> set[tuple[str, str]]:
    return {(str(p[0]), str(p[1])) for p in policy.get("disabled_transitions") or [] if len(p) == 2}


def edge_allowed(policy: dict[str, Any], current: str, target: str) -> bool:
    """True when ``current -> target`` is a workflow edge under this policy (role checks are separate)."""
    if (current, target) in disabled_edges(policy):
        return False
    if c.can_transition(current, target):
        return True
    # Relaxed completion: without required verification, ready_for_qa may complete directly.
    return (
        current == "ready_for_qa"
        and target == "completed"
        and not policy.get("require_verification_before_completion", True)
    )


def _validate(payload: dict[str, Any], issues: c.Issues) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key in payload:
        if key not in WRITABLE_FIELDS and key not in READ_ONLY_FIELDS:
            issues.add(key, "unknown field")
    for name in BOOL_FIELDS:
        if name in payload:
            if not isinstance(payload[name], bool):
                issues.add(name, "must be a boolean")
            else:
                changes[name] = payload[name]
    if "disabled_transitions" in payload:
        raw = payload["disabled_transitions"]
        if not isinstance(raw, list) or len(raw) > MAX_DISABLED:
            issues.add("disabled_transitions", f"must be a list of at most {MAX_DISABLED} [from, to] pairs")
        else:
            pairs: list[list[str]] = []
            for idx, pair in enumerate(raw):
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or not all(isinstance(s, str) for s in pair)
                    or not c.can_transition(pair[0], pair[1])
                ):
                    issues.add(f"disabled_transitions[{idx}]", "must be an existing [from, to] workflow transition")
                    continue
                if pair not in pairs:
                    pairs.append([pair[0], pair[1]])
            changes["disabled_transitions"] = pairs
    if "wip_limits" in payload:
        raw = payload["wip_limits"]
        if not isinstance(raw, dict) or len(raw) > len(c.TASK_STATUSES):
            issues.add("wip_limits", "must be an object of status -> limit")
        else:
            limits: dict[str, int] = {}
            for status, limit in raw.items():
                if status not in c.TASK_STATUSES:
                    issues.add(f"wip_limits.{str(status)[:32]}", "unknown status")
                elif isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_WIP:
                    issues.add(f"wip_limits.{status}", f"must be an integer between 1 and {MAX_WIP}")
                else:
                    limits[status] = limit
            changes["wip_limits"] = limits
    for name in ("subsystems", "components"):
        if name in payload:
            if payload[name] is None:
                changes[name] = []
                continue
            parsed = c.string_list(payload, name, issues, max_items=MAX_CATALOG, max_length=100, pattern=c.LABEL_RE)
            if parsed is not None:
                changes[name] = parsed
    return changes


def update_settings(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    issues = c.Issues()
    expected = c.expected_version(payload, issues)
    changes = _validate(payload, issues)
    issues.raise_if_any()

    stored = c.get_item(pk, SETTINGS_SK, consistent=True)
    current = _public(stored, project_id) if stored else default_settings(project_id)
    version = c.check_expected(current, expected, "workflow settings")
    changes = {k: v for k, v in changes.items() if current.get(k) != v}
    if not changes:
        return current
    at = now_iso()
    if stored:
        c.versioned_update(
            pk,
            SETTINGS_SK,
            current_version=version,
            sets={**changes, "updated_at": at, "updated_by": actor[:200]},
            label="workflow settings",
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
            db.platform_table().put_item(
                Item={k: v for k, v in item.items() if v is not None}, ConditionExpression="attribute_not_exists(sk)"
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise conflict(
                    "The workflow settings were changed by someone else. Reload and try again.", "version_conflict"
                ) from exc
            raise
    record_audit(account_id, actor, "work.settings_updated", "work_settings", project_id, {"fields": sorted(changes)})
    record_activity(
        account_id,
        type="work.settings_updated",
        title="Task workflow settings updated",
        project_ids=[project_id],
        actor=actor,
        details={"fields": sorted(changes)},
    )
    return get_work_settings(account_id, project_id)


def get_settings_route(ctx):
    c.require_project(ctx.account_id, ctx.path("projectId"))
    return ok(get_work_settings(ctx.account_id, ctx.path("projectId")))


def put_settings_route(ctx):
    ctx.require_active()
    return ok(update_settings(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "GET /v1/projects/{projectId}/work/settings": get_settings_route,
    "PUT /v1/projects/{projectId}/work/settings": put_settings_route,
}

__all__ = ["ROUTES", "default_settings", "edge_allowed", "get_work_settings", "plain"]
