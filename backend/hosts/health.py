"""Host health: heartbeats, heartbeat samples, the offline evaluator and the infrastructure overview.

Heartbeats update the host's machine-reported fields (never ``version``), set the sparse
``gsi1`` health index (``HOSTHEALTH#<shard>`` / ``<last_heartbeat_at>#<account_id>#<host_id>``)
and store a ``HOSTHB#`` sample at most every ``HEARTBEAT_SAMPLE_SECONDS`` (TTL 7 days).

:func:`evaluate_hosts` is the scheduled maintenance entry point: it pages the health index for
stale heartbeats, marks each online→offline transition exactly once (conditional update that also
removes the host from the index until its next heartbeat), and records a ``host.offline`` activity.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from activity.service import query_activity, record_activity
from execution import settings as exec_settings
from execution.common import HEARTBEAT_SAMPLE_SECONDS, LEASED_STATUSES, RETRYABLE_STATUSES, is_id
from execution.keys import HEALTH_SHARDS, HOST, HOSTHB, JOB, health_gsi, jobs_partition, orch_partition
from qa import common as qc
from qa.settings import plain
from shared import db
from shared.logs import get_logger, log
from shared.pagination import parse_limit
from shared.responses import ok
from shared.timeutil import iso, now, parse_iso

from . import hosts as host_mod
from .facts import validate_heartbeat, version_compatible

logger = get_logger("hosts.health")
SAMPLE_TTL_SECONDS = 7 * 86400
MAX_RECENT_ERRORS = 10
MIN_OFFLINE_SECONDS = 60  # smallest configurable offline_after_seconds
EVALUATE_PAGE = 200
EVALUATE_MAX_PER_SHARD = 2000
MAX_JOBS_COUNTED = 2000
FAILED_RECENT_HOURS = 24


# ---------------------------------------------------------------- job reads (monkeypatchable)


def load_jobs(account_id: str, job_ids: list[str]) -> list[dict[str, Any]]:
    """JOB items (``ACCT#<a>#JOBS`` / ``JOB#<id>``) for the given ids; unknown ids are skipped."""
    ids = [j for j in dict.fromkeys(job_ids) if is_id("job", j)][:100]
    if not ids:
        return []
    table_name = qc.table_name()
    resp = db.dynamodb().batch_get_item(
        RequestItems={
            table_name: {
                "Keys": [{"pk": jobs_partition(account_id), "sk": f"{JOB}{j}"} for j in ids],
                "ConsistentRead": True,
            }
        }
    )
    items = resp.get("Responses", {}).get(table_name, [])
    return [i for i in items if i.get("account_id", account_id) == account_id]


def cancel_job_ids(account_id: str, host_id: str, running: list[dict[str, Any]], emergency: bool) -> list[str]:
    """Reported jobs the host must stop: cancel requested or account emergency stop on a job leased to it, and
    jobs it no longer owns (leased to another host, no longer leased — e.g. lease expired → ``recovery_required``
    — or leased again under a different lease id). Unknown ids are left alone."""
    reported = {r["job_id"]: r for r in running}
    out = []
    for job in load_jobs(account_id, list(reported)):
        entry = reported.get(job.get("job_id"))
        if entry is None:
            continue
        if job.get("host_id") != host_id or job.get("status") not in LEASED_STATUSES:
            out.append(job["job_id"])
            continue
        if entry.get("lease_id") and job.get("lease_id") and entry["lease_id"] != job["lease_id"]:
            out.append(job["job_id"])
            continue
        if emergency or job.get("cancel_requested") or job.get("status") == "cancelling":
            out.append(job["job_id"])
    return sorted(out)


def _notify_jobs(account_id: str, host_id: str, running: list[dict[str, Any]]) -> None:
    """Let the jobs workstream reconcile leases (``execution.jobs.on_heartbeat``) when it exists."""
    try:
        from execution import jobs
    except Exception:  # pragma: no cover - defensive
        return
    fn = getattr(jobs, "on_heartbeat", None)
    if not callable(fn):
        return
    try:
        fn(account_id, host_id, running)
    except Exception:
        log(logger, logging.ERROR, "jobs heartbeat hook failed", host_id=host_id)


# ---------------------------------------------------------------- heartbeat


def record_heartbeat(account_id: str, host_id: str, payload: Any) -> dict[str, Any]:
    data = validate_heartbeat(payload)
    host = host_mod.get_host(account_id, host_id)
    at = now()
    at_iso = iso(at)
    running = data.pop("running_jobs", [])
    errors = data.pop("errors", None)
    reported_tags = data.pop("reported_tags", None)
    data.pop("display_name", None)  # user-editable in the dashboard; only taken at registration
    sets: dict[str, Any] = {
        **data,
        "last_heartbeat_at": at_iso,
        "running_jobs": len(running),
        "running_job_ids": [r["job_id"] for r in running],
        "gsi1pk": health_gsi(host_id),
        "gsi1sk": f"{at_iso}#{account_id}#{host_id}",
        "offline_notified": False,
    }
    if reported_tags is not None:
        sets["reported_tags"] = reported_tags
    if errors is not None:
        merged = (errors + plain(host.get("recent_errors") or []))[:MAX_RECENT_ERRORS]
        sets["recent_errors"] = sorted(merged, key=lambda e: e["at"], reverse=True)
    if host.get("deregistered_at"):
        # A deregistered host cannot authenticate; never re-add it to the health index.
        return {"status": "disabled", "config_version": "", "cancel_job_ids": [], "emergency_stop": False}
    names, values, parts = {}, {":a": account_id}, []
    for idx, (key, value) in enumerate(sets.items()):
        names[f"#f{idx}"] = key
        values[f":v{idx}"] = value
        parts.append(f"#f{idx} = :v{idx}")
    db.platform_table().update_item(
        Key={"pk": orch_partition(account_id), "sk": f"{HOST}{host_id}"},
        UpdateExpression="SET " + ", ".join(parts),
        ConditionExpression="attribute_exists(sk) AND account_id = :a AND attribute_not_exists(deregistered_at)",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )
    updated = {**host, **sets}
    _maybe_sample(account_id, host_id, host, updated, at)
    if host.get("offline_notified"):
        record_activity(
            account_id,
            type="host.online",
            title=f"Host {updated.get('display_name') or updated.get('hostname')} is back online",
            severity="success",
            actor=f"host:{host_id}",
            details={"host_id": host_id},
        )
    settings = exec_settings.get_settings(account_id)
    _notify_jobs(account_id, host_id, running)
    return {
        "status": host_mod.host_status(updated, settings, at),
        "config_version": host_mod.host_config(updated, settings)["config_version"],
        "cancel_job_ids": cancel_job_ids(account_id, host_id, running, bool(settings.get("emergency_stop"))),
        "emergency_stop": bool(settings.get("emergency_stop")),
    }


def _maybe_sample(account_id: str, host_id: str, before: dict, after: dict, at) -> None:
    threshold = iso(at - timedelta(seconds=HEARTBEAT_SAMPLE_SECONDS))
    try:
        db.platform_table().update_item(
            Key={"pk": orch_partition(account_id), "sk": f"{HOST}{host_id}"},
            UpdateExpression="SET last_sample_at = :now",
            ConditionExpression="attribute_not_exists(last_sample_at) OR last_sample_at <= :threshold",
            ExpressionAttributeValues={":now": iso(at), ":threshold": threshold},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return
        raise
    from shared.ids import ulid

    sample = {
        "pk": orch_partition(account_id),
        "sk": f"{HOSTHB}{host_id}#{ulid(at)}",
        "account_id": account_id,
        "host_id": host_id,
        "at": iso(at),
        "running_jobs": int(after.get("running_jobs") or 0),
        "expires_at": int(at.timestamp()) + SAMPLE_TTL_SECONDS,
    }
    for key in ("cpu_percent", "memory_percent", "disk_percent", "disk_free_mb"):
        if after.get(key) is not None:
            sample[key] = after[key]
    db.platform_table().put_item(Item=sample)


def list_heartbeats(account_id: str, host_id: str, params: dict[str, str]) -> list[dict[str, Any]]:
    host_mod.get_host(account_id, host_id)
    limit = parse_limit(params.get("limit"), default=288, maximum=500)
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(orch_partition(account_id)) & Key("sk").begins_with(f"{HOSTHB}{host_id}#"),
        ScanIndexForward=False,
        Limit=limit,
    )
    cutoff = int(now().timestamp())
    rows = []
    for item in resp.get("Items", []):
        if item.get("account_id") != account_id or int(item.get("expires_at") or cutoff + 1) <= cutoff:
            continue
        rows.append(
            plain(
                {
                    "at": item.get("at"),
                    "cpu_percent": item.get("cpu_percent"),
                    "memory_percent": item.get("memory_percent"),
                    "disk_percent": item.get("disk_percent"),
                    "running_jobs": int(item.get("running_jobs") or 0),
                }
            )
        )
    rows.reverse()  # chronological for charts
    return rows


# ---------------------------------------------------------------- offline evaluator


def _notify_offline(account_id: str, host: dict[str, Any]) -> None:
    """Stored ``host.offline`` notification via notifications v2 (``notifications.store.notify``) if present."""
    try:
        from notifications import store
    except Exception:  # pragma: no cover - module absent
        return
    fn = getattr(store, "notify", None)
    if not callable(fn):
        return
    try:
        fn(
            account_id,
            "host.offline",
            "warning",
            f"Host {host.get('display_name') or host.get('hostname')} is offline",
            body=f"No heartbeat since {host.get('last_heartbeat_at')}.",
            link=f"/infrastructure/hosts/{host['host_id']}",
            dedupe_key=f"host.offline:{host['host_id']}:{host.get('last_heartbeat_at')}",
            origin="system",
        )
    except Exception:
        log(logger, logging.ERROR, "host offline notification failed", host_id=host.get("host_id"))


def evaluate_hosts(at=None) -> dict[str, int]:
    """Scheduled: mark hosts whose heartbeat is older than the account's ``offline_after_seconds``."""
    at = at or now()
    upper = iso(at - timedelta(seconds=MIN_OFFLINE_SECONDS))
    table = db.platform_table()
    settings_cache: dict[str, dict[str, Any]] = {}
    checked = marked = 0
    for shard in range(HEALTH_SHARDS):
        kwargs: dict[str, Any] = {
            "IndexName": "gsi1",
            "KeyConditionExpression": Key("gsi1pk").eq(f"HOSTHEALTH#{shard}") & Key("gsi1sk").lt(upper),
            "Limit": EVALUATE_PAGE,
        }
        seen = 0
        while seen < EVALUATE_MAX_PER_SHARD:
            resp = table.query(**kwargs)
            for entry in resp.get("Items", []):
                seen += 1
                checked += 1
                if _evaluate_one(entry, at, settings_cache):
                    marked += 1
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    if marked:
        log(logger, logging.INFO, "hosts marked offline", count=marked)
    return {"checked": checked, "offline": marked}


def _evaluate_one(entry: dict[str, Any], at, settings_cache: dict[str, dict[str, Any]]) -> bool:
    account_id, host_id = entry.get("account_id"), entry.get("host_id")
    if not account_id or not host_id:
        return False
    if account_id not in settings_cache:
        settings_cache[account_id] = exec_settings.get_settings(account_id)
    settings = settings_cache[account_id]
    try:
        age = (at - parse_iso(str(entry.get("last_heartbeat_at")))).total_seconds()
    except ValueError:
        age = float("inf")
    if age <= int(settings.get("offline_after_seconds", 600)):
        return False
    try:
        db.platform_table().update_item(
            Key={"pk": entry["pk"], "sk": entry["sk"]},
            UpdateExpression="SET offline_notified = :t, offline_at = :at REMOVE gsi1pk, gsi1sk",
            ConditionExpression="gsi1sk = :seen AND account_id = :a",
            ExpressionAttributeValues={":t": True, ":at": iso(at), ":seen": entry["gsi1sk"], ":a": account_id},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False  # a heartbeat arrived meanwhile, or another evaluator won
        raise
    if not entry.get("enabled", True) or entry.get("maintenance"):
        return True  # transition recorded silently: nobody expects a disabled/maintenance host online
    name = entry.get("display_name") or entry.get("hostname")
    record_activity(
        account_id,
        type="host.offline",
        title=f"Host {name} is offline",
        severity="warning",
        summary=f"No heartbeat since {entry.get('last_heartbeat_at')}.",
        actor="system",
        details={"host_id": host_id, "last_heartbeat_at": entry.get("last_heartbeat_at")},
        dedupe_key=f"host.offline:{host_id}:{entry.get('last_heartbeat_at')}",
    )
    host_mod.audit_host(
        account_id, host_id, "host.offline", "system", {"last_heartbeat_at": entry.get("last_heartbeat_at")}
    )
    _notify_offline(account_id, entry)
    return True


# ---------------------------------------------------------------- infrastructure overview


def job_counts(account_id: str) -> dict[str, int]:
    """Job counts for the overview (bounded read of the account's job partition; monkeypatchable)."""
    items = qc.load_all(jobs_partition(account_id), JOB, maximum=MAX_JOBS_COUNTED)
    cutoff = iso(now() - timedelta(hours=FAILED_RECENT_HOURS))
    counts = {"queued": 0, "running": 0, "failed_recent": 0, "recovery_required": 0}
    for job in items:
        if job.get("account_id", account_id) != account_id:
            continue
        status = job.get("status")
        if status in ("queued", "scheduled"):
            counts["queued"] += 1
        elif status in LEASED_STATUSES:
            counts["running"] += 1
        elif status == "recovery_required":
            counts["recovery_required"] += 1
        elif status in RETRYABLE_STATUSES and str(job.get("finished_at") or job.get("updated_at") or "") >= cutoff:
            counts["failed_recent"] += 1
    return counts


def infrastructure_overview(account_id: str) -> dict[str, Any]:
    settings = exec_settings.get_settings(account_id)
    hosts = [h for h in host_mod.load_hosts(account_id) if not h.get("deregistered_at")]
    counts = {"total": len(hosts), "online": 0, "delayed": 0, "offline": 0, "maintenance": 0, "disabled": 0}
    slots_total = slots_available = running_agents = 0
    utilization, warnings = [], []
    versions: dict[str, int] = {}
    for host in hosts:
        public = host_mod.public_host(host, settings)
        status = public["status"]
        if status in ("online", "busy"):
            counts["online"] += 1
        elif status in counts:
            counts[status] += 1
        elif status == "unknown":
            counts["offline"] += 1
        if status in ("online", "busy", "delayed"):
            slots_total += host_mod.effective_max_concurrent(host)
            slots_available += public["available_slots"]
        running_agents += public["running_jobs"]
        utilization.append(
            {
                "host_id": public["host_id"],
                "display_name": public["display_name"],
                **public["utilization"],
            }
        )
        version = public["orchestrator_version"] or "unknown"
        versions[version] = versions.get(version, 0) + 1
        warnings.extend({"host_id": public["host_id"], "message": w} for w in public["warnings"])
        if status == "offline" and host.get("enabled", True):
            warnings.append({"host_id": public["host_id"], "message": f"{public['display_name']} is offline."})
    if settings.get("emergency_stop"):
        warnings.insert(0, {"host_id": None, "message": "Emergency stop is active: no job can be claimed."})
    recent, _ = query_activity(account_id, {"type": "host."}, 10)
    return {
        "hosts": counts,
        "slots": {"total": slots_total, "available": slots_available},
        "running_agents": running_agents,
        "jobs": job_counts(account_id),
        "utilization": utilization,
        "versions": sorted(
            ({"version": v, "hosts": n, "compatible": version_compatible(v)} for v, n in versions.items()),
            key=lambda v: v["version"],
        ),
        "warnings": warnings[:100],
        "recent_activity": recent,
        "remote_execution_enabled": bool(settings.get("remote_execution_enabled")),
        "emergency_stop": bool(settings.get("emergency_stop")),
    }


# ---------------------------------------------------------------- routes


def heartbeats_route(ctx):
    return ok({"items": list_heartbeats(ctx.account_id, ctx.path("hostId"), ctx.params)})


def overview_route(ctx):
    return ok(infrastructure_overview(ctx.account_id))


ROUTES: dict = {
    "GET /v1/hosts/{hostId}/heartbeats": heartbeats_route,
    "GET /v1/infrastructure/overview": overview_route,
}
