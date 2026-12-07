"""v0.2 side effects of a stored agent report (activity timeline, executions, hosts, projects).

Everything here is idempotent so it can safely run again when SQS redelivers a
message: activity events use deterministic ids, executions/hosts are plain
SET updates guarded by message ordering, and project association uses a
string-set ADD.
"""

from __future__ import annotations

import json
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from activity.service import HEARTBEAT_TYPE, record_activity
from processor.store import StoreResult, TransientError
from shared import db
from shared.agent_status import DEFAULT_HEARTBEAT_OFFLINE_MINUTES, connectivity, last_seen
from shared.config import get_settings
from shared.platform_keys import acct, agent_partition
from shared.timeutil import parse_iso
from shared.validation import extract_scalar

SEVERITY_BY_STATUS = {"failed": "error", "blocked": "warning", "completed": "success"}


class PlatformCache:
    """Per-batch cache of an account's projects and repositories."""

    def __init__(self) -> None:
        self._projects: dict[str, list[dict[str, Any]]] = {}
        self._repos: dict[str, list[dict[str, Any]]] = {}

    def projects(self, account_id: str) -> list[dict[str, Any]]:
        if account_id not in self._projects:
            from projects.service import load_projects

            self._projects[account_id] = load_projects(account_id)
        return self._projects[account_id]

    def repos(self, account_id: str) -> list[dict[str, Any]]:
        if account_id not in self._repos:
            items: list[dict[str, Any]] = []
            kwargs: dict[str, Any] = {
                "KeyConditionExpression": Key("pk").eq(acct(account_id)) & Key("sk").begins_with("REPO#"),
                "ProjectionExpression": "repo_id, full_name, tracked, account_id",
            }
            table = db.platform_table()
            while True:
                resp = table.query(**kwargs)
                items.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
                if "LastEvaluatedKey" not in resp:
                    break
                kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
            self._repos[account_id] = items
        return self._repos[account_id]

    def invalidate(self, account_id: str) -> None:
        self._projects.pop(account_id, None)


def resolve_projects(account_id: str, agent_id: str, ctx: dict[str, Any], cache: PlatformCache) -> list[str]:
    """Projects an agent report belongs to: explicit ``project_id``, explicit agent links, or its repository."""
    ids: set[str] = set()
    projects = cache.projects(account_id)
    known = {p["project_id"]: p for p in projects}
    if ctx.get("project_id") in known:
        ids.add(ctx["project_id"])
    for project in projects:
        if agent_id in project["agent_ids"]:
            ids.add(project["project_id"])
    repo_name = ((ctx.get("git") or {}).get("repository") or "").lower()
    if repo_name:
        repo_ids = {
            str(r["repo_id"]) for r in cache.repos(account_id) if (r.get("full_name") or "").lower() == repo_name
        }
        for project in projects:
            if repo_ids & set(project["repository_ids"]):
                ids.add(project["project_id"])
    return sorted(ids)


def _repo_id_for(account_id: str, ctx: dict[str, Any], cache: PlatformCache) -> str | None:
    repo_name = ((ctx.get("git") or {}).get("repository") or "").lower()
    if not repo_name:
        return None
    for repo in cache.repos(account_id):
        if (repo.get("full_name") or "").lower() == repo_name:
            return str(repo["repo_id"])
    return None


def after_store(env: dict[str, Any], result: StoreResult, account: dict[str, Any], cache: PlatformCache) -> None:
    account_id = env["account_id"]
    agent_id = result.agent_id
    agent_name = env["agent"]
    ctx = env.get("context") or {}
    heartbeat = env.get("event") == "heartbeat"
    message_id = env["message_id"]
    received = parse_iso(env["received_at"])

    if ctx.get("project_id"):
        from projects.service import auto_link_agent

        if auto_link_agent(account_id, ctx["project_id"], agent_id):
            cache.invalidate(account_id)
    project_ids = resolve_projects(account_id, agent_id, ctx, cache)
    repo_id = _repo_id_for(account_id, ctx, cache)
    git = ctx.get("git") or {}
    canonical = result.agent_status
    reported = env.get("status") or extract_scalar(env.get("data"), "status")
    common = {
        "project_ids": project_ids,
        "repo_id": repo_id,
        "repo_name": git.get("repository"),
        "agent_id": agent_id,
        "agent_name": agent_name,
    }

    if result.new_agent:
        record_activity(
            account_id,
            type="agent.registered",
            title=f"New agent {agent_name} discovered",
            occurred_at=received,
            dedupe_key=f"agent:{agent_id}",
            **common,
        )
    if not heartbeat and not result.duplicate:
        details: dict[str, Any] = {"message_id": message_id}
        if reported:
            details["status"] = reported
        if git:
            details["git"] = git
        if ctx.get("assignment"):
            details["assignment"] = ctx["assignment"]
        record_activity(
            account_id,
            type="agent.message",
            title=f"{agent_name}: {env['message'].splitlines()[0][:200]}",
            summary=env["message"][:2000] if len(env["message"]) > 200 or "\n" in env["message"] else None,
            severity=SEVERITY_BY_STATUS.get(canonical or "", "info"),
            occurred_at=received,
            dedupe_key=f"msg:{message_id}",
            details=details,
            **common,
        )
    if result.status_changed:
        previous = (result.previous or {}).get("agent_status") or "unknown"
        record_activity(
            account_id,
            type="agent.status_changed",
            title=f"{agent_name} is now {canonical}",
            summary=f"{previous} → {canonical}" + (f" (reported: {reported})" if reported != canonical else ""),
            severity=SEVERITY_BY_STATUS.get(canonical or "", "info"),
            occurred_at=received,
            dedupe_key=f"status:{message_id}",
            details={"from": previous, "to": canonical, "reported": reported},
            **common,
        )
    if heartbeat and result.latest_updated and not result.new_agent:
        prefs = account.get("preferences") or {}
        offline = int(prefs.get("heartbeat_offline_minutes", DEFAULT_HEARTBEAT_OFFLINE_MINUTES))
        before = last_seen(result.previous or {})
        if before is None or connectivity(before, offline, offline, at=received) == "offline":
            record_activity(
                account_id,
                type=HEARTBEAT_TYPE,
                title=f"{agent_name} is sending heartbeats again"
                if before
                else f"{agent_name} sent its first heartbeat",
                severity="debug",
                occurred_at=received,
                dedupe_key=f"hb:{message_id}",
                details={"previous_seen_at": before},
                **common,
            )
    if ctx.get("session_id") or ctx.get("execution"):
        _upsert_execution(env, agent_id, canonical, ctx, project_ids)
    if (ctx.get("host") or {}).get("hostname"):
        _upsert_host(env, agent_id, ctx["host"])


def _upsert_execution(env, agent_id, canonical, ctx, project_ids) -> None:
    reported = env.get("status") or extract_scalar(env.get("data"), "status")
    execution = ctx.get("execution") or {}
    key = ctx.get("session_id") or (f"start:{execution['started_at']}" if execution.get("started_at") else None)
    if not key:
        return
    settings = get_settings()
    received = env["received_at"]
    values: dict[str, Any] = {
        ":acct": env["account_id"],
        ":agent": agent_id,
        ":name": env["agent"],
        ":mid": env["message_id"],
        ":ts": received,
        ":start": execution.get("started_at") or received,
        ":ttl": int(parse_iso(received).timestamp()) + settings.activity_retention_days * 86400,
    }
    sets = [
        "account_id = :acct",
        "agent_id = :agent",
        "agent_name = :name",
        "last_message_id = :mid",
        "updated_at = :ts",
        "started_at = if_not_exists(started_at, :start)",
        "expires_at = :ttl",
    ]
    optional = {
        "session_id": ctx.get("session_id"),
        "assignment": ctx.get("assignment"),
        "status": canonical,
        "reported_status": reported,
        "last_message": None if env.get("event") == "heartbeat" else env["message"][:500],
        "completed_at": execution.get("completed_at") or (received if canonical in ("completed", "failed") else None),
        "project_ids": project_ids or None,
        "git_json": json.dumps(ctx["git"], separators=(",", ":")) if ctx.get("git") else None,
        "ai_json": json.dumps(ctx["ai"], separators=(",", ":")) if ctx.get("ai") else None,
        "hostname": (ctx.get("host") or {}).get("hostname"),
    }
    names: dict[str, str] = {}
    for idx, (name, value) in enumerate(optional.items()):
        if value is not None:
            names[f"#o{idx}"] = name  # placeholders: several names (e.g. status) are reserved words
            sets.append(f"#o{idx} = :o{idx}")
            values[f":o{idx}"] = value
    if execution.get("started_at"):
        sets[5] = "started_at = :start"
    try:
        db.platform_table().update_item(
            Key={"pk": agent_partition(env["account_id"], agent_id), "sk": f"EXEC#{key}"},
            UpdateExpression="SET " + ", ".join(sets),
            ConditionExpression="attribute_not_exists(last_message_id) OR last_message_id <= :mid",
            ExpressionAttributeValues=values,
            **({"ExpressionAttributeNames": names} if names else {}),
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise TransientError("execution update failed") from exc


def _upsert_host(env, agent_id, host) -> None:
    hostname = host["hostname"]
    values: dict[str, Any] = {
        ":acct": env["account_id"],
        ":name": hostname,
        ":ts": env["received_at"],
        ":agent": {agent_id},
    }
    sets = ["account_id = :acct", "hostname = :name", "last_seen_at = :ts", "item_type = :type"]
    values[":type"] = "host"
    if host.get("os"):
        sets.append("os = :os")
        values[":os"] = host["os"]
    try:
        db.platform_table().update_item(
            Key={"pk": acct(env["account_id"]), "sk": f"HOST#{hostname.lower()}"},
            UpdateExpression="SET " + ", ".join(sets) + " ADD agent_ids :agent",
            ConditionExpression="attribute_not_exists(last_seen_at) OR last_seen_at <= :ts",
            ExpressionAttributeValues=values,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise TransientError("host update failed") from exc
