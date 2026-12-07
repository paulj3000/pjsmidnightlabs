"""Host Manager: host records, computed status/eligibility, configuration and dashboard routes.

Storage (``ACCT#<a>#ORCH``): ``HOST#<host_id>`` (versioned for user edits; heartbeat fields are
written without bumping ``version``), ``HOSTAUDIT#<host_id>#<ulid>`` (host audit trail),
``WTREE#<host_id>#<worktree_id>`` (reported worktrees). Status is computed at read time.

Interface for the jobs workstream::

    get_host(account_id, host_id) -> dict            # raw item; 404 for malformed/foreign ids
    host_status(host, settings) -> str               # one of HOST_STATUSES
    host_eligibility(host, settings, project_id=None) -> list[str]   # empty = eligible
    effective_max_concurrent(host) -> int
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key

from activity.service import record_activity, record_audit
from execution import settings as exec_settings
from execution.common import ENABLE_CONFIRMATION, check_id
from execution.keys import HOST, HOSTAUDIT, WTREE, job_queue_gsi, orch_partition
from qa import common as qc
from qa.common import TAG_RE, Issues
from qa.settings import plain
from shared import db
from shared.config import get_settings as platform_settings
from shared.errors import conflict, not_found
from shared.ids import ulid
from shared.pagination import parse_limit
from shared.responses import ok
from shared.timeutil import iso, now, now_iso, parse_iso

from . import credentials
from .facts import MAX_CONCURRENT_LIMIT, MAX_TAGS, MIN_ORCHESTRATOR_VERSION, version_compatible

MAX_HOSTS = 200
MAX_SUPPORTED_PROJECTS = 50
MAX_WORKTREES_LISTED = 500
QUEUE_COUNT_LIMIT = 1000
THRESHOLD_KEYS = ("cpu_warning_percent", "memory_warning_percent", "disk_warning_percent")
PATCH_FIELDS = {
    "display_name",
    "tags",
    "maintenance",
    "enabled",
    "execution_enabled",
    "max_concurrent",
    "supported_project_ids",
    "thresholds",
    "confirm",
    "expected_version",
}
READ_ONLY_FIELDS = {"host_id", "status", "version", "registered_at", "last_heartbeat_at"}


# ---------------------------------------------------------------- reads


def get_host(account_id: str, host_id: str, *, consistent: bool = True) -> dict[str, Any]:
    check_id("host", host_id, "Host")
    item = qc.get_item(orch_partition(account_id), f"{HOST}{host_id}", consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Host not found.")
    return item


def load_hosts(account_id: str) -> list[dict[str, Any]]:
    items = qc.load_all(orch_partition(account_id), HOST, maximum=MAX_HOSTS)
    return [i for i in items if i.get("account_id") == account_id and str(i.get("sk", "")).startswith(HOST)]


def host_count(account_id: str) -> int:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(orch_partition(account_id)) & Key("sk").begins_with(HOST),
        Select="COUNT",
        Limit=MAX_HOSTS + 1,
    )
    return int(resp.get("Count", 0))


def queued_jobs(account_id: str, host_id: str) -> int:
    """Number of jobs queued for a host (sparse gsi1, bounded)."""
    resp = db.platform_table().query(
        IndexName="gsi1",
        KeyConditionExpression=Key("gsi1pk").eq(job_queue_gsi(account_id, host_id)),
        Select="COUNT",
        Limit=QUEUE_COUNT_LIMIT,
    )
    return int(resp.get("Count", 0))


# ---------------------------------------------------------------- computed state


def effective_max_concurrent(host: dict[str, Any]) -> int:
    configured = int(host.get("max_concurrent") or 1)
    reported = host.get("reported_max_concurrent")
    return max(0, min(configured, int(reported))) if reported is not None else configured


def running_count(host: dict[str, Any]) -> int:
    return int(host.get("running_jobs") or 0)


def heartbeat_age(host: dict[str, Any], at=None) -> float | None:
    last = host.get("last_heartbeat_at")
    if not last:
        return None
    try:
        return ((at or now()) - parse_iso(str(last))).total_seconds()
    except ValueError:
        return None


def host_status(host: dict[str, Any], settings: dict[str, Any], at=None) -> str:
    """disabled > maintenance > unknown (never seen) > offline > delayed > busy > online."""
    if not host.get("enabled", True) or host.get("deregistered_at"):
        return "disabled"
    if host.get("maintenance"):
        return "maintenance"
    age = heartbeat_age(host, at)
    if age is None:
        return "unknown"
    if age > int(settings.get("offline_after_seconds", 600)):
        return "offline"
    if age > int(settings.get("delayed_after_seconds", 180)):
        return "delayed"
    if running_count(host) >= effective_max_concurrent(host):
        return "busy"
    return "online"


def host_eligibility(
    host: dict[str, Any], settings: dict[str, Any], project_id: str | None = None, at=None
) -> list[str]:
    """Reasons why a host may not take a new job now (empty list = eligible)."""
    reasons = exec_settings.settings_reasons(settings)
    if host.get("deregistered_at"):
        reasons.append("host_deregistered")
    elif not host.get("enabled", True):
        reasons.append("host_disabled")
    if host.get("maintenance"):
        reasons.append("host_maintenance")
    if not host.get("execution_enabled"):
        reasons.append("host_execution_disabled")
    if not host.get("local_execution_enabled"):
        reasons.append("local_execution_disabled")
    if not version_compatible(host.get("orchestrator_version")):
        reasons.append("version_incompatible")
    status = host_status(host, settings, at)
    if status in ("unknown", "offline", "delayed"):
        reasons.append(f"host_{status}")
    if running_count(host) >= effective_max_concurrent(host):
        reasons.append("host_busy")
    supported = list(host.get("supported_project_ids") or [])
    if project_id is not None and supported and project_id not in supported:
        reasons.append("project_not_supported")
    return reasons


def thresholds(host: dict[str, Any], settings: dict[str, Any]) -> dict[str, int]:
    own = plain(host.get("thresholds") or {})
    return {k: int(own.get(k, settings.get(k, 90))) for k in THRESHOLD_KEYS}


def host_warnings(host: dict[str, Any], settings: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    if host.get("orchestrator_version") and not version_compatible(host.get("orchestrator_version")):
        warnings.append(
            f"Orchestrator {host.get('orchestrator_version')} is older than the minimum {MIN_ORCHESTRATOR_VERSION}."
        )
    if host.get("execution_enabled") and not host.get("local_execution_enabled"):
        warnings.append("Execution is enabled here but disabled in the host's local configuration.")
    limits = thresholds(host, settings)
    for key, label in (("cpu", "CPU"), ("memory", "Memory"), ("disk", "Disk")):
        value = host.get(f"{key}_percent")
        if value is not None and float(value) >= limits[f"{key}_warning_percent"]:
            warnings.append(f"{label} utilization {float(value):.0f}% is above the warning threshold.")
    if host.get("conflicts"):
        warnings.append("The host reported conflicting sessions or processes.")
    for provider in host.get("providers") or []:
        if provider.get("available") and provider.get("authenticated") is False:
            warnings.append(f"Provider {provider.get('provider')} is not authenticated on this host.")
    return warnings


def public_host(item: dict[str, Any], settings: dict[str, Any], *, queued: int | None = None) -> dict[str, Any]:
    slots = effective_max_concurrent(item)
    running = running_count(item)
    status = host_status(item, settings)
    out = {
        "host_id": item["host_id"],
        "display_name": item.get("display_name") or item.get("hostname"),
        "hostname": item.get("hostname"),
        "os": item.get("os"),
        "os_version": item.get("os_version"),
        "architecture": item.get("architecture"),
        "cpu_count": item.get("cpu_count"),
        "memory_mb": item.get("memory_mb"),
        "disk_total_mb": item.get("disk_total_mb"),
        "disk_free_mb": item.get("disk_free_mb"),
        "orchestrator_version": item.get("orchestrator_version"),
        "version_compatible": version_compatible(item.get("orchestrator_version")),
        "registered_at": item.get("registered_at"),
        "last_heartbeat_at": item.get("last_heartbeat_at"),
        "status": status,
        "enabled": bool(item.get("enabled", True)),
        "execution_enabled": bool(item.get("execution_enabled", False)),
        "local_execution_enabled": bool(item.get("local_execution_enabled", False)),
        "maintenance": bool(item.get("maintenance", False)),
        "operation_mode": item.get("operation_mode", "monitoring"),
        "max_concurrent": int(item.get("max_concurrent") or 1),
        "reported_max_concurrent": item.get("reported_max_concurrent"),
        "running_jobs": running,
        "available_slots": max(0, slots - running) if status in ("online", "busy") else 0,
        "queued_jobs": int(queued or 0),
        "providers": plain(item.get("providers") or []),
        "supported_project_ids": list(item.get("supported_project_ids") or []),
        "enrollment_project_ids": list(item.get("enrollment_project_ids") or []),
        "tags": list(item.get("tags") or []),
        "thresholds": thresholds(item, settings),
        "utilization": {
            "cpu_percent": item.get("cpu_percent"),
            "memory_percent": item.get("memory_percent"),
            "disk_percent": item.get("disk_percent"),
        },
        "agents": plain(item.get("agents") or []),
        "resource_enforcement": plain(item.get("resource_enforcement") or {}),
        "isolation": item.get("isolation"),
        "warnings": host_warnings(item, settings),
        "recent_errors": plain(item.get("recent_errors") or []),
        "conflicts": plain(item.get("conflicts") or []),
        "deregistered_at": item.get("deregistered_at"),
        "version": int(item.get("version", 1)),
        "updated_at": item.get("updated_at"),
    }
    return plain(out)


def host_config(host: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """HostConfig: what the Orchestrator needs to know. ``config_version`` changes when any of it does."""
    gate = [
        r
        for r in host_eligibility(host, settings)
        if r not in ("host_busy", "host_unknown", "host_offline", "host_delayed", "local_execution_disabled")
    ]
    config = {
        "host_id": host["host_id"],
        "display_name": host.get("display_name") or host.get("hostname"),
        "enabled": bool(host.get("enabled", True)),
        "execution_enabled": bool(host.get("execution_enabled", False)),
        "maintenance": bool(host.get("maintenance", False)),
        "remote_execution_enabled": bool(settings.get("remote_execution_enabled")),
        "emergency_stop": bool(settings.get("emergency_stop")),
        "execution_allowed": not gate,
        "blocked_reasons": gate,
        "max_concurrent": int(host.get("max_concurrent") or 1),
        "heartbeat_interval_seconds": int(settings.get("heartbeat_interval_seconds", 60)),
        "lease_seconds": int(settings.get("lease_seconds", 300)),
        "supported_project_ids": list(host.get("supported_project_ids") or []),
        "min_orchestrator_version": MIN_ORCHESTRATOR_VERSION,
        "version_compatible": version_compatible(host.get("orchestrator_version")),
    }
    digest = hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return {**config, "config_version": digest, "server_time": now_iso()}


# ---------------------------------------------------------------- audit trail


def audit_host(account_id: str, host_id: str, action: str, actor: str, details: dict[str, Any] | None = None) -> None:
    at = now()
    item = {
        "pk": orch_partition(account_id),
        "sk": f"{HOSTAUDIT}{host_id}#{ulid(at)}",
        "account_id": account_id,
        "host_id": host_id,
        "at": iso(at),
        "action": action[:100],
        "actor": actor[:200],
        "expires_at": int(at.timestamp()) + platform_settings().audit_retention_days * 86400,
    }
    if details:
        item["details_json"] = json.dumps(details, separators=(",", ":"), default=str)[:4000]
    db.platform_table().put_item(Item=item)


def public_audit(item: dict[str, Any]) -> dict[str, Any]:
    details = None
    if item.get("details_json"):
        try:
            details = json.loads(item["details_json"])
        except ValueError:
            details = None
    return {"at": item.get("at"), "action": item.get("action"), "actor": item.get("actor"), "details": details}


# ---------------------------------------------------------------- jobs hooks


def jobs_hook(name: str, *args: Any) -> Any:
    """Call ``execution.jobs.<name>(*args)`` if the jobs workstream defines it (failures are logged)."""
    return exec_settings._jobs_hook(name, *args)


# ---------------------------------------------------------------- updates


def _project_ids(account_id: str, payload: dict[str, Any], issues: Issues) -> list[str] | None:
    value = payload.get("supported_project_ids")
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > MAX_SUPPORTED_PROJECTS:
        issues.add("supported_project_ids", f"must be a list of at most {MAX_SUPPORTED_PROJECTS} project ids")
        return None
    out: list[str] = []
    for idx, project_id in enumerate(value):
        try:
            qc.require_project(account_id, project_id)
        except Exception:
            issues.add(f"supported_project_ids[{idx}]", "project not found")
            return None
        if project_id not in out:
            out.append(project_id)
    return out


def update_host(account_id: str, host_id: str, payload: Any, actor: str) -> dict[str, Any]:
    host = get_host(account_id, host_id)
    payload = qc.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in PATCH_FIELDS and key not in READ_ONLY_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    expected = qc.expected_version(payload, issues)
    changes: dict[str, Any] = {}
    if "display_name" in payload:
        name = qc.text(payload, "display_name", 100, issues, required=True)
        if name:
            changes["display_name"] = name
    if "tags" in payload:
        tags = qc.string_list(payload, "tags", issues, max_items=MAX_TAGS, max_length=64, pattern=TAG_RE)
        if payload["tags"] is None:
            issues.add("tags", "must be a list")
        elif tags is not None:
            changes["tags"] = tags
    for key in ("maintenance", "enabled", "execution_enabled"):
        if key in payload:
            if not isinstance(payload[key], bool):
                issues.add(key, "must be a boolean")
            else:
                changes[key] = payload[key]
    if "max_concurrent" in payload:
        value = qc.integer(payload, "max_concurrent", issues, minimum=1, maximum=MAX_CONCURRENT_LIMIT)
        if payload["max_concurrent"] is None:
            issues.add("max_concurrent", f"must be an integer between 1 and {MAX_CONCURRENT_LIMIT}")
        elif value is not None:
            changes["max_concurrent"] = value
    if "supported_project_ids" in payload:
        projects = _project_ids(account_id, payload, issues)
        restriction = list(host.get("enrollment_project_ids") or [])
        if projects is not None and restriction:
            outside = [p for p in projects if p not in restriction]
            if outside or not projects:
                issues.add("supported_project_ids", "must be a non-empty subset of the projects allowed at enrollment")
                projects = None
        if projects is not None:
            changes["supported_project_ids"] = projects
    if "thresholds" in payload:
        value = payload["thresholds"]
        if not isinstance(value, dict) or set(value) - set(THRESHOLD_KEYS):
            issues.add("thresholds", "must be an object with " + ", ".join(THRESHOLD_KEYS))
        else:
            out: dict[str, int] = {}
            for key in THRESHOLD_KEYS:
                if key in value:
                    number = qc.integer(value, key, issues, minimum=1, maximum=100)
                    if number is None:
                        issues.add(f"thresholds.{key}", "must be an integer between 1 and 100")
                    else:
                        out[key] = number
            changes["thresholds"] = out
    issues.raise_if_any()

    version = qc.check_expected(host, expected, "host")
    changes = {k: v for k, v in changes.items() if plain(host.get(k)) != v}
    if changes.get("execution_enabled") is True and payload.get("confirm") != ENABLE_CONFIRMATION:
        raise exec_settings.confirmation_required("execution on this host")
    if changes.get("enabled") is True and host.get("deregistered_at"):
        raise conflict("This host was deregistered. Enroll it again with a new token.", "host_deregistered")
    if not changes:
        return public_host(host, exec_settings.get_settings(account_id), queued=queued_jobs(account_id, host_id))
    qc.versioned_update(
        orch_partition(account_id),
        f"{HOST}{host_id}",
        current_version=version,
        sets={**changes, "updated_at": now_iso(), "updated_by": actor[:200]},
        label="host",
    )
    audit_host(account_id, host_id, "host.updated", actor, {"changes": changes})
    security = {k: changes[k] for k in ("enabled", "execution_enabled", "maintenance") if k in changes}
    if security:
        record_audit(account_id, actor, "host.updated", "host", host_id, security)
        record_activity(
            account_id,
            type="host.updated",
            title=f"Host {host.get('display_name') or host.get('hostname')} updated",
            severity="warning" if security.get("execution_enabled") else "info",
            actor=actor,
            details={"host_id": host_id, **security},
        )
    return get_public(account_id, host_id)


def get_public(account_id: str, host_id: str) -> dict[str, Any]:
    host = get_host(account_id, host_id)
    return public_host(host, exec_settings.get_settings(account_id), queued=queued_jobs(account_id, host_id))


def revoke_credentials(account_id: str, host_id: str, actor: str) -> dict[str, Any]:
    host = get_host(account_id, host_id)
    revoked = credentials.revoke_all(account_id, host_id)
    audit_host(account_id, host_id, "host.credentials_revoked", actor, {"revoked": revoked})
    record_audit(account_id, actor, "host.credentials_revoked", "host", host_id, {"revoked": revoked})
    record_activity(
        account_id,
        type="host.credentials_revoked",
        title=f"Credentials of host {host.get('display_name') or host.get('hostname')} revoked",
        severity="warning",
        actor=actor,
        details={"host_id": host_id, "revoked": revoked},
    )
    return get_public(account_id, host_id)


def deregister(account_id: str, host_id: str, actor: str, *, by_host: bool = False) -> dict[str, Any]:
    """Revoke every credential, disable the host, cancel its leased jobs. Idempotent."""
    host = get_host(account_id, host_id)
    revoked = credentials.revoke_all(account_id, host_id)
    at = now_iso()
    db.platform_table().update_item(
        Key={"pk": orch_partition(account_id), "sk": f"{HOST}{host_id}"},
        UpdateExpression="SET enabled = :f, execution_enabled = :f, updated_at = :at, version = version + :one,"
        " deregistered_at = if_not_exists(deregistered_at, :at) REMOVE gsi1pk, gsi1sk",
        ConditionExpression="attribute_exists(sk) AND account_id = :a",
        ExpressionAttributeValues={":f": False, ":at": at, ":one": 1, ":a": account_id},
    )
    cancelled = jobs_hook("on_host_deregistered", account_id, host_id, actor)
    action = "host.unregistered" if by_host else "host.deregistered"
    details = {"revoked": revoked, "cancel_requested_jobs": cancelled if isinstance(cancelled, int) else None}
    audit_host(account_id, host_id, action, actor, details)
    record_audit(account_id, actor, action, "host", host_id, details)
    record_activity(
        account_id,
        type=action,
        title=f"Host {host.get('display_name') or host.get('hostname')} deregistered",
        severity="warning",
        actor=actor,
        details={"host_id": host_id},
    )
    return get_public(account_id, host_id)


# ---------------------------------------------------------------- lists


def list_hosts(account_id: str) -> list[dict[str, Any]]:
    settings = exec_settings.get_settings(account_id)
    hosts = load_hosts(account_id)
    out = [public_host(h, settings, queued=queued_jobs(account_id, h["host_id"])) for h in hosts]
    out.sort(key=lambda h: (h["deregistered_at"] is not None, str(h["display_name"] or "").lower(), h["host_id"]))
    return out


def list_audit(account_id: str, host_id: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], dict]:
    get_host(account_id, host_id)
    limit = parse_limit(params.get("limit"), default=50, maximum=200)
    items, cursor = qc.query_page(
        orch_partition(account_id),
        f"{HOSTAUDIT}{host_id}#",
        limit=limit,
        cursor=params.get("cursor"),
        kind="hau",
        forward=False,
    )
    rows = [public_audit(i) for i in items if i.get("account_id") == account_id]
    return rows, {"limit": limit, "next_cursor": cursor}


def list_worktrees(account_id: str, host_id: str) -> list[dict[str, Any]]:
    get_host(account_id, host_id)
    items = qc.load_all(orch_partition(account_id), f"{WTREE}{host_id}#", maximum=MAX_WORKTREES_LISTED)
    cutoff = int(now().timestamp())
    out = []
    for item in items:
        if item.get("account_id") != account_id or int(item.get("expires_at") or cutoff + 1) <= cutoff:
            continue
        out.append(
            plain(
                {
                    "worktree_id": item.get("worktree_id"),
                    "repository_ref": item.get("repository_ref"),
                    "branch": item.get("branch"),
                    "head_sha": item.get("head_sha"),
                    "dirty": bool(item.get("dirty", False)),
                    "stale": bool(item.get("stale", False)),
                    "job_id": item.get("job_id"),
                    "owner": item.get("owner", "orchestrator"),
                    "reported_at": item.get("reported_at"),
                }
            )
        )
    out.sort(key=lambda w: (w["repository_ref"] or "", w["worktree_id"] or ""))
    return out


def since_seconds(seconds: int) -> str:
    return iso(now() - timedelta(seconds=seconds))


# ---------------------------------------------------------------- routes


def list_hosts_route(ctx):
    return ok({"items": list_hosts(ctx.account_id)})


def get_host_route(ctx):
    return ok(get_public(ctx.account_id, ctx.path("hostId")))


def patch_host_route(ctx):
    ctx.require_active()
    return ok(update_host(ctx.account_id, ctx.path("hostId"), ctx.json_body(), ctx.actor))


def revoke_credentials_route(ctx):
    # No require_active(): revocation must work for suspended accounts too.
    return ok(revoke_credentials(ctx.account_id, ctx.path("hostId"), ctx.actor))


def deregister_route(ctx):
    return ok(deregister(ctx.account_id, ctx.path("hostId"), ctx.actor))


def audit_route(ctx):
    items, pagination = list_audit(ctx.account_id, ctx.path("hostId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def worktrees_route(ctx):
    return ok({"items": list_worktrees(ctx.account_id, ctx.path("hostId"))})


ROUTES: dict = {
    "GET /v1/hosts": list_hosts_route,
    "GET /v1/hosts/{hostId}": get_host_route,
    "PATCH /v1/hosts/{hostId}": patch_host_route,
    "POST /v1/hosts/{hostId}/revoke-credentials": revoke_credentials_route,
    "POST /v1/hosts/{hostId}/deregister": deregister_route,
    "GET /v1/hosts/{hostId}/audit": audit_route,
    "GET /v1/hosts/{hostId}/worktrees": worktrees_route,
}
