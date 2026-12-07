"""Execution settings, the account emergency stop and project execution policies (v0.5).

Storage (``ACCT#<a>#ORCH``): ``SETTINGS`` (account execution settings, versioned) and
``PROJEXEC#<project_id>`` (project execution policy, versioned). When nothing is stored the
defaults from :mod:`execution.common` apply with a virtual ``version`` of 1, so remote execution,
automatic dispatch and project execution are OFF until a user explicitly enables them.

Enabling anything that allows remote execution requires ``confirm: "ENABLE REMOTE EXECUTION"``
and every change is audited. The emergency stop is a separate pair of routes; it cannot be set or
cleared through ``PUT /v1/execution/settings``.

Interface for other workstreams::

    get_settings(account_id) -> dict                   # effective settings (defaults when unset)
    get_project_policy(account_id, project_id) -> dict # effective policy (defaults when unset)
    execution_allowed(account_id, project_id) -> (bool, [reason, ...])

Hooks into the jobs workstream (called only when ``execution.jobs`` defines them; failures are
logged and never block the safety action): ``on_emergency_stop(account_id, actor)`` and
``on_project_kill_switch(account_id, project_id, actor)``.
"""

from __future__ import annotations

import logging
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from qa import common as qc
from qa.common import Issues
from qa.settings import plain
from shared import db
from shared.errors import ApiError, conflict, validation_error
from shared.logs import get_logger, log
from shared.responses import ok
from shared.timeutil import now_iso

from .common import DEFAULT_PROJECT_POLICY, DEFAULT_SETTINGS, ENABLE_CONFIRMATION, PROVIDERS
from .keys import PROJEXEC, SETTINGS_SK, orch_partition

logger = get_logger("execution.settings")

# Integer settings: name -> (minimum, maximum)
INT_SETTINGS: dict[str, tuple[int, int]] = {
    "heartbeat_interval_seconds": (15, 600),
    "delayed_after_seconds": (30, 3600),
    "offline_after_seconds": (60, 86400),
    "lease_seconds": (60, 3600),
    "max_attempts": (1, 10),
    "cpu_warning_percent": (1, 100),
    "memory_warning_percent": (1, 100),
    "disk_warning_percent": (1, 100),
    "log_retention_days": (1, 365),
}
BOOL_SETTINGS = (
    "remote_execution_enabled",
    "automatic_dispatch_enabled",
    "require_approval",
    "reapprove_on_prompt_change",
)
# Turning one of these on needs the confirmation string.
CONFIRM_SETTINGS = ("remote_execution_enabled", "automatic_dispatch_enabled")
SETTINGS_FIELDS = set(BOOL_SETTINGS) | set(INT_SETTINGS) | {"confirm", "expected_version"}
SETTINGS_READ_ONLY = {
    "emergency_stop",
    "emergency_stop_reason",
    "emergency_stop_at",
    "emergency_stop_by",
    "version",
    "updated_at",
    "updated_by",
}
EXTRA_SETTINGS = ("emergency_stop_reason", "emergency_stop_at", "emergency_stop_by")

POLICY_BOOLS = ("execution_enabled", "kill_switch", "automatic_dispatch_enabled", "require_approval")
POLICY_FIELDS = set(POLICY_BOOLS) | {"allowed_repositories", "allowed_providers", "confirm", "expected_version"}
POLICY_READ_ONLY = {"project_id", "version", "updated_at", "updated_by"}
MAX_ALLOWED_REPOSITORIES = 100
MAX_REASON = 500


# ---------------------------------------------------------------- helpers


def _confirmed(payload: dict[str, Any]) -> bool:
    return payload.get("confirm") == ENABLE_CONFIRMATION


def confirmation_required(what: str) -> ApiError:
    """The 422 raised when a safety-relevant enable lacks the confirmation string."""
    return ApiError(
        422,
        "confirmation_required",
        f'Enabling {what} requires confirm: "{ENABLE_CONFIRMATION}".',
        [{"field": "confirm", "issue": f'must be "{ENABLE_CONFIRMATION}"'}],
    )


def is_confirmed(payload: dict[str, Any]) -> bool:
    return _confirmed(payload)


def _save(
    account_id: str,
    sk: str,
    stored: dict[str, Any] | None,
    current: dict[str, Any],
    version: int,
    changes: dict[str, Any],
    actor: str,
    label: str,
    extra: dict[str, Any] | None = None,
) -> None:
    sets = {**changes, "updated_at": now_iso(), "updated_by": actor[:200]}
    if stored:
        qc.versioned_update(orch_partition(account_id), sk, current_version=version, sets=sets, label=label)
        return
    item = {
        **{k: v for k, v in current.items() if v is not None},
        **{k: v for k, v in sets.items() if v is not None},
        **(extra or {}),
        "pk": orch_partition(account_id),
        "sk": sk,
        "account_id": account_id,
        "version": version + 1,
    }
    try:
        db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                f"The {label} was changed by someone else. Reload and try again.", "version_conflict"
            ) from exc
        raise


def _jobs_hook(name: str, *args: Any) -> Any:
    """Call ``execution.jobs.<name>(*args)`` when the jobs workstream provides it (fail-safe)."""
    try:
        from . import jobs
    except Exception:  # pragma: no cover - defensive
        return None
    fn = getattr(jobs, name, None)
    if not callable(fn):
        return None
    try:
        return fn(*args)
    except Exception:
        log(logger, logging.ERROR, "jobs hook failed", hook=name)
        return None


# ---------------------------------------------------------------- account settings


def _public_settings(item: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = dict(DEFAULT_SETTINGS)
    out.update({k: None for k in EXTRA_SETTINGS})
    out.update({"updated_at": None, "updated_by": None, "version": 1})
    if item:
        for key in (*DEFAULT_SETTINGS, *EXTRA_SETTINGS):
            if key in item:
                out[key] = plain(item[key])
        out["updated_at"] = item.get("updated_at")
        out["updated_by"] = item.get("updated_by")
        out["version"] = int(item.get("version", 1))
    return out


def _stored_settings(account_id: str) -> dict[str, Any] | None:
    item = qc.get_item(orch_partition(account_id), SETTINGS_SK, consistent=True)
    if item and item.get("account_id") == account_id:
        return item
    return None


def get_settings(account_id: str) -> dict[str, Any]:
    """Effective execution settings of an account (defaults when nothing is stored)."""
    return _public_settings(_stored_settings(account_id))


def update_settings(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = qc.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in SETTINGS_FIELDS and key not in SETTINGS_READ_ONLY:
            issues.add(str(key)[:64], "unknown field")
    expected = qc.expected_version(payload, issues)
    changes: dict[str, Any] = {}
    for key in BOOL_SETTINGS:
        if key in payload:
            if not isinstance(payload[key], bool):
                issues.add(key, "must be a boolean")
            else:
                changes[key] = payload[key]
    for key, (low, high) in INT_SETTINGS.items():
        if key in payload:
            value = qc.integer(payload, key, issues, minimum=low, maximum=high)
            if payload[key] is None or payload[key] == "":
                issues.add(key, f"must be an integer between {low} and {high}")
            elif value is not None:
                changes[key] = value
    issues.raise_if_any()

    stored = _stored_settings(account_id)
    current = _public_settings(stored)
    version = qc.check_expected(current, expected, "execution settings")
    merged = {**current, **changes}
    if not merged["heartbeat_interval_seconds"] < merged["delayed_after_seconds"] < merged["offline_after_seconds"]:
        raise validation_error(
            [
                {
                    "field": "delayed_after_seconds",
                    "issue": "must satisfy heartbeat_interval_seconds < delayed_after_seconds < offline_after_seconds",
                }
            ]
        )
    changes = {k: v for k, v in changes.items() if current.get(k) != v}
    for key in CONFIRM_SETTINGS:
        if changes.get(key) is True and not _confirmed(payload):
            raise confirmation_required(key)
    if not changes:
        return current
    _save(account_id, SETTINGS_SK, stored, current, version, changes, actor, "execution settings")
    record_audit(account_id, actor, "execution.settings_updated", "execution_settings", None, {"changes": changes})
    toggled = [k for k in CONFIRM_SETTINGS if k in changes]
    if toggled:
        record_activity(
            account_id,
            type="execution.settings_changed",
            title="Remote execution settings changed",
            severity="warning" if any(changes[k] for k in toggled) else "info",
            actor=actor,
            details={k: changes[k] for k in toggled},
        )
    return get_settings(account_id)


def _only(payload: dict[str, Any], allowed: set[str], issues: Issues) -> None:
    for key in payload:
        if key not in allowed:
            issues.add(str(key)[:64], "unknown field")


def emergency_stop(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    """Account kill switch: no claims, cancel requested on every leased job, queued jobs held."""
    payload = qc.body_object(payload)
    issues = Issues()
    _only(payload, {"reason"}, issues)
    reason = qc.text(payload, "reason", MAX_REASON, issues, required=True, multiline=True)
    issues.raise_if_any()
    changes = {
        "emergency_stop": True,
        "emergency_stop_reason": reason,
        "emergency_stop_at": now_iso(),
        "emergency_stop_by": actor[:200],
    }
    # The stop must win over concurrent edits: re-read and retry on a version race.
    for attempt in range(3):
        stored = _stored_settings(account_id)
        current = _public_settings(stored)
        try:
            _save(account_id, SETTINGS_SK, stored, current, current["version"], changes, actor, "execution settings")
            break
        except ApiError as err:
            if err.code != "version_conflict" or attempt == 2:
                raise
    cancelled = _jobs_hook("on_emergency_stop", account_id, actor)
    record_audit(account_id, actor, "execution.emergency_stop", "execution_settings", None, {"reason": reason})
    record_activity(
        account_id,
        type="execution.emergency_stop",
        title="Emergency stop activated",
        severity="error",
        summary=reason,
        actor=actor,
        details={"cancel_requested_jobs": cancelled} if isinstance(cancelled, int) else None,
    )
    return get_settings(account_id)


def clear_emergency_stop(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = qc.body_object(payload)
    issues = Issues()
    _only(payload, {"reason", "confirm"}, issues)
    reason = qc.text(payload, "reason", MAX_REASON, issues, required=True, multiline=True)
    issues.raise_if_any()
    if not _confirmed(payload):
        raise confirmation_required("execution after an emergency stop")
    stored = _stored_settings(account_id)
    current = _public_settings(stored)
    if not current["emergency_stop"]:
        return current
    changes = {
        "emergency_stop": False,
        "emergency_stop_reason": None,
        "emergency_stop_cleared_at": now_iso(),
        "emergency_stop_cleared_by": actor[:200],
    }
    _save(account_id, SETTINGS_SK, stored, current, current["version"], changes, actor, "execution settings")
    record_audit(account_id, actor, "execution.emergency_stop_cleared", "execution_settings", None, {"reason": reason})
    record_activity(
        account_id,
        type="execution.emergency_stop_cleared",
        title="Emergency stop cleared",
        severity="warning",
        summary=reason,
        actor=actor,
    )
    return get_settings(account_id)


# ---------------------------------------------------------------- project policy


def _public_policy(item: dict[str, Any] | None, project_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {"project_id": project_id, **DEFAULT_PROJECT_POLICY}
    out["allowed_repositories"] = []
    out["allowed_providers"] = []
    out.update({"version": 1, "updated_at": None, "updated_by": None})
    if item:
        for key in DEFAULT_PROJECT_POLICY:
            if key in item:
                out[key] = plain(item[key])
        out["updated_at"] = item.get("updated_at")
        out["updated_by"] = item.get("updated_by")
        out["version"] = int(item.get("version", 1))
    return out


def _stored_policy(account_id: str, project_id: str) -> dict[str, Any] | None:
    item = qc.get_item(orch_partition(account_id), f"{PROJEXEC}{project_id}", consistent=True)
    if item and item.get("account_id") == account_id:
        return item
    return None


def get_project_policy(account_id: str, project_id: str) -> dict[str, Any]:
    """Effective execution policy of a project (defaults when nothing is stored). No ownership check."""
    return _public_policy(_stored_policy(account_id, project_id), project_id)


def update_project_policy(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    qc.require_project(account_id, project_id)
    payload = qc.body_object(payload)
    issues = Issues()
    _only(payload, POLICY_FIELDS | POLICY_READ_ONLY, issues)
    expected = qc.expected_version(payload, issues)
    changes: dict[str, Any] = {}
    for key in POLICY_BOOLS:
        if key in payload:
            if not isinstance(payload[key], bool):
                issues.add(key, "must be a boolean")
            else:
                changes[key] = payload[key]
    if "allowed_repositories" in payload:
        if not isinstance(payload["allowed_repositories"], list):
            issues.add("allowed_repositories", "must be a list of 'owner/name' strings")
        else:
            repos = qc.string_list(
                payload,
                "allowed_repositories",
                issues,
                max_items=MAX_ALLOWED_REPOSITORIES,
                max_length=201,
                pattern=qc.REPO_FULL_NAME_RE,
            )
            if repos is not None:
                changes["allowed_repositories"] = repos
    if "allowed_providers" in payload:
        value = payload["allowed_providers"]
        if not isinstance(value, list) or len(value) > len(PROVIDERS) or any(p not in PROVIDERS for p in value):
            issues.add("allowed_providers", "must be a list of: " + ", ".join(PROVIDERS))
        else:
            changes["allowed_providers"] = list(dict.fromkeys(value))
    issues.raise_if_any()

    stored = _stored_policy(account_id, project_id)
    current = _public_policy(stored, project_id)
    version = qc.check_expected(current, expected, "project execution policy")
    changes = {k: v for k, v in changes.items() if current.get(k) != v}
    for key in ("execution_enabled", "automatic_dispatch_enabled"):
        if changes.get(key) is True and not _confirmed(payload):
            raise confirmation_required(key)
    if changes.get("kill_switch") is False and not _confirmed(payload):
        raise confirmation_required("execution (clearing the project kill switch)")
    if not changes:
        return current
    sk = f"{PROJEXEC}{project_id}"
    _save(
        account_id, sk, stored, current, version, changes, actor, "project execution policy", {"project_id": project_id}
    )
    record_audit(
        account_id,
        actor,
        "execution.project_policy_updated",
        "project_execution_policy",
        project_id,
        {"changes": changes},
    )
    if changes.get("kill_switch") is True:
        _jobs_hook("on_project_kill_switch", account_id, project_id, actor)
    if {"execution_enabled", "kill_switch"} & set(changes):
        record_activity(
            account_id,
            type="execution.project_policy_changed",
            title="Project execution policy changed",
            severity="warning",
            project_ids=[project_id],
            actor=actor,
            details={k: changes[k] for k in ("execution_enabled", "kill_switch") if k in changes},
        )
    return get_project_policy(account_id, project_id)


# ---------------------------------------------------------------- gates


def settings_reasons(settings: dict[str, Any]) -> list[str]:
    """Account-level reasons that block execution (empty when allowed)."""
    reasons: list[str] = []
    if not settings.get("remote_execution_enabled"):
        reasons.append("remote_execution_disabled")
    if settings.get("emergency_stop"):
        reasons.append("emergency_stop")
    return reasons


def policy_reasons(policy: dict[str, Any]) -> list[str]:
    """Project-level reasons that block execution (empty when allowed)."""
    reasons: list[str] = []
    if not policy.get("execution_enabled"):
        reasons.append("project_execution_disabled")
    if policy.get("kill_switch"):
        reasons.append("project_kill_switch")
    return reasons


def execution_allowed(account_id: str, project_id: str) -> tuple[bool, list[str]]:
    """Account + project gates of remote execution. ``(True, [])`` only when every gate is open."""
    reasons = settings_reasons(get_settings(account_id)) + policy_reasons(get_project_policy(account_id, project_id))
    return (not reasons, reasons)


# ---------------------------------------------------------------- routes


def get_settings_route(ctx):
    return ok(get_settings(ctx.account_id))


def put_settings_route(ctx):
    ctx.require_active()
    return ok(update_settings(ctx.account_id, ctx.json_body(), ctx.actor))


def emergency_stop_route(ctx):
    # Deliberately no require_active(): a suspended account must still be able to stop execution.
    return ok(emergency_stop(ctx.account_id, ctx.json_body(), ctx.actor))


def clear_emergency_stop_route(ctx):
    ctx.require_active()
    return ok(clear_emergency_stop(ctx.account_id, ctx.json_body(), ctx.actor))


def get_policy_route(ctx):
    project_id = ctx.path("projectId")
    qc.require_project(ctx.account_id, project_id)
    return ok(get_project_policy(ctx.account_id, project_id))


def put_policy_route(ctx):
    ctx.require_active()
    return ok(update_project_policy(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "GET /v1/execution/settings": get_settings_route,
    "PUT /v1/execution/settings": put_settings_route,
    "POST /v1/execution/emergency-stop": emergency_stop_route,
    "POST /v1/execution/emergency-stop/clear": clear_emergency_stop_route,
    "GET /v1/projects/{projectId}/execution-policy": get_policy_route,
    "PUT /v1/projects/{projectId}/execution-policy": put_policy_route,
}
