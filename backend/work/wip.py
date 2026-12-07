"""Work-in-progress (WIP) limits: configuration, counting and enforcement (v0.5.1).

What is limited
===============

Two families of work are counted, each against its own scopes:

* **Tasks in progress.** A task is *in progress* while its status is one of ``WIP_STATUSES`` (assigned,
  in development, code review, integration). Scopes: the **project** (``project_wip_limit``), each
  **Kanban stage** (``wip_limits`` per status; a stage counts every task in that status), each **v0.4
  agent** (``assigned_agent_id``; account-wide limit) and each **capability group** of the project
  (tasks with ``assigned_agent_group`` = the group name or assigned to one of the group's agents).
* **Active jobs.** A job is *active* while it is dispatched to a host and waiting (``queued``/``scheduled``
  with a ``host_id``) or leased (claimed, starting, running, cancelling). Scopes: each **host**, each
  **v0.5 agent profile** and each capability group (jobs whose agent profile has the group's capability).

A capability group is defined in the project's work settings: ``{name, capability, agent_ids, wip_limit}``.
Its members are the agent profiles whose ``capabilities`` contain ``capability`` and the v0.4 agents in
``agent_ids`` (v0.4 agents have no capability tags). The group limit applies separately to the group's tasks
in progress and to its active jobs.

Where limits come from: stage/project/group limits and ``allow_wip_override`` are in the project's work
settings (``work/settings.py``); host, agent and agent-profile limits are account-wide
(``ACCT#<a>#WIP`` / ``SETTINGS``, routes ``GET|PUT /v1/wip/settings``).

How concurrent writers are kept within a limit
==============================================

Each limited scope has one **count item** ``ACCT#<a>#WIP`` / ``CNT#<scope>`` holding the string set
``members`` (task ids or job ids) and a ``reconciled_at`` marker. Entering a scope is a conditional
``ADD members :id`` with ``attribute_exists(reconciled_at) AND (attribute_not_exists(members) OR
size(members) < :limit OR contains(members, :id))``; leaving it is ``DELETE members :id``. Both run in
the **same DynamoDB transaction** as the task's versioned update (task transitions, assignment edits and
creation) or the job's dispatch update, so two concurrent requests can never both take the last slot:
DynamoDB serialises the condition checks on the count item and cancels the loser's whole transaction
(the task or job is left unchanged). Set ADD/DELETE is idempotent, so a retried request cannot double-count.

The loser is answered ``409 wip_limit_reached`` with a message naming the limit and the current count.
A transaction cancelled for another reason (a concurrent edit of the task) stays ``409 version_conflict``.

Counting starts lazily: a count item is (re)built from the stored tasks/jobs the first time a limited scope
is used (``put_item`` conditioned on ``attribute_not_exists(reconciled_at)``, so a concurrent builder or a
writer that already used the item wins). Removing a limit or changing a group's membership deletes the
count item, so a re-added limit is rebuilt from scratch. Job count items are also *pruned* before each
dispatch (members whose job is no longer active, or no longer on that host, are removed), so jobs that
finish through any path free their slot without a hook in every job transition.
``POST /v1/projects/{projectId}/work/wip/reconcile`` rebuilds a project's task count items on demand.

Overrides
=========

When a limit would be exceeded, a signed-in **user** may override it only if the project's work settings
have ``allow_wip_override: true`` and a reason is given. The add is then written without the size condition
(still inside the transaction), and the override is recorded in the audit log (``work.task_wip_override`` /
``execution.job_wip_override``) and in the task history (an ``override`` entry with the reason). Agents,
GitHub events, synchronisation and the system never override.

Limitations (documented, not hidden): the lazy build reads tasks with a strongly consistent query but the
agent scope reads the ``gsi1`` agent index, which is eventually consistent; a stale build is corrected by
the reconcile route. Tests use moto, which serialises transactions in-process: they prove the conditional
write logic and the cancellation handling, not real-service concurrency. A DynamoDB Local suite (see
``docs/work/wip-limits.md``) can add true parallel writers against the same count item.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from activity.service import record_audit
from shared import db
from shared.errors import ApiError, conflict, validation_error
from shared.ids import AGENT_ID_RE
from shared.logs import get_logger, log
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .keys import TASK, task_agent_gsi

logger = get_logger("work.wip")

WIP_STATUSES = c.WORK_STATUSES
ACTIVE_LEASED = frozenset({"claimed", "starting", "running", "cancelling"})
WAITING = frozenset({"queued", "scheduled"})
MAX_WIP = 10000
MAX_ACCOUNT_LIMITS = 200
MAX_PRUNE_READS = 100
SETTINGS_SK = "SETTINGS"
CNT = "CNT#"
HOST_ID_RE = re.compile(r"^hst_[0-9a-z]{26}$")
PROFILE_ID_RE = re.compile(r"^agp_[0-9a-z]{26}$")
ACCOUNT_FIELDS = ("hosts", "agents", "agent_profiles")
ACCOUNT_ID_PATTERNS = {"hosts": HOST_ID_RE, "agents": AGENT_ID_RE, "agent_profiles": PROFILE_ID_RE}
TASK_KINDS = ("project", "stage", "agent", "group")
JOB_KINDS = ("host", "agent_profile", "group_jobs")


def wip_pk(account_id: str) -> str:
    return f"ACCT#{account_id}#WIP"


# ---------------------------------------------------------------- scopes


@dataclass(frozen=True)
class Scope:
    kind: str  # project | stage | agent | group | host | agent_profile | group_jobs
    ref: str  # project id, status, agent id, group name, host id, profile id
    limit: int
    project_id: str | None = None
    group: dict[str, Any] | None = field(default=None, compare=False, hash=False)

    @property
    def sk(self) -> str:
        if self.kind == "project":
            return f"{CNT}PROJECT#{self.ref}"
        if self.kind == "stage":
            return f"{CNT}STAGE#{self.project_id}#{self.ref}"
        if self.kind == "agent":
            return f"{CNT}AGENT#{self.ref}"
        if self.kind == "group":
            return f"{CNT}GROUP#{self.project_id}#{self.ref}"
        if self.kind == "host":
            return f"{CNT}HOST#{self.ref}"
        if self.kind == "agent_profile":
            return f"{CNT}PROFILE#{self.ref}"
        return f"{CNT}GROUPJOB#{self.project_id}#{self.ref}"

    @property
    def unit(self) -> str:
        return "active jobs" if self.kind in JOB_KINDS else "tasks in progress"


def describe(scope: Scope, current: int, names: dict[str, str] | None = None) -> str:
    """Human-readable sentence naming the limit and the current count."""
    names = names or {}
    label = names.get(scope.ref) or scope.ref
    what = {
        "project": "The project",
        "stage": f"The {scope.ref.replace('_', ' ')} stage",
        "agent": f"Agent {label}",
        "group": f"Capability group {scope.ref}",
        "host": f"Host {label}",
        "agent_profile": f"Agent profile {label}",
        "group_jobs": f"Capability group {scope.ref}",
    }[scope.kind]
    unit = "tasks" if scope.kind == "stage" else scope.unit
    return f"WIP limit reached: {what} allows {scope.limit} {unit} ({current} now)."


def violation(scope: Scope, current: int, names: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "scope": scope.kind,
        "ref": scope.ref,
        "project_id": scope.project_id,
        "limit": scope.limit,
        "current": current,
        "message": describe(scope, current, names),
    }


# ---------------------------------------------------------------- account settings


def default_account_settings() -> dict[str, Any]:
    return {"hosts": {}, "agents": {}, "agent_profiles": {}, "version": 1, "updated_at": None, "updated_by": None}


def get_account_settings(account_id: str) -> dict[str, Any]:
    from .settings import plain

    item = c.get_item(wip_pk(account_id), SETTINGS_SK, consistent=True)
    out = default_account_settings()
    if item and item.get("account_id") == account_id:
        for name in ACCOUNT_FIELDS:
            out[name] = {str(k): int(v) for k, v in plain(item.get(name) or {}).items()}
        out["version"] = int(item.get("version", 1))
        out["updated_at"] = item.get("updated_at")
        out["updated_by"] = item.get("updated_by")
    return out


def update_account_settings(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = c.body_object(payload)
    issues = c.Issues()
    expected = c.expected_version(payload, issues)
    changes: dict[str, dict[str, int]] = {}
    for key in payload:
        if key not in (*ACCOUNT_FIELDS, "expected_version", "version", "updated_at", "updated_by"):
            issues.add(str(key)[:64], "unknown field")
    for name in ACCOUNT_FIELDS:
        if name not in payload:
            continue
        raw = payload[name]
        if raw is None:
            changes[name] = {}
            continue
        if not isinstance(raw, dict) or len(raw) > MAX_ACCOUNT_LIMITS:
            issues.add(name, f"must be an object of id -> limit (at most {MAX_ACCOUNT_LIMITS})")
            continue
        limits: dict[str, int] = {}
        for ref, limit in raw.items():
            if not isinstance(ref, str) or not ACCOUNT_ID_PATTERNS[name].match(ref):
                issues.add(f"{name}.{str(ref)[:40]}", "must be an id")
            elif isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_WIP:
                issues.add(f"{name}.{ref}", f"must be an integer between 1 and {MAX_WIP}")
            else:
                limits[ref] = limit
        changes[name] = limits
    issues.raise_if_any()
    current = get_account_settings(account_id)
    for name, limits in changes.items():
        for ref in sorted(set(limits) - set(current[name])):
            if not _exists(account_id, name, ref):
                issues.add(f"{name}.{ref}", "not found in this account")
    issues.raise_if_any()
    version = c.check_expected(current, expected, "WIP settings")
    changes = {k: v for k, v in changes.items() if current.get(k) != v}
    if not changes:
        return current
    at = now_iso()
    item = {
        **{name: current[name] for name in ACCOUNT_FIELDS},
        **changes,
        "pk": wip_pk(account_id),
        "sk": SETTINGS_SK,
        "account_id": account_id,
        "version": version + 1,
        "updated_at": at,
        "updated_by": actor[:200],
    }
    condition = "attribute_not_exists(sk) OR version = :v"
    try:
        db.platform_table().put_item(
            Item=item, ConditionExpression=condition, ExpressionAttributeValues={":v": version}
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                "The WIP settings were changed by someone else. Reload and try again.", "version_conflict"
            ) from exc
        raise
    kinds = {"hosts": "host", "agents": "agent", "agent_profiles": "agent_profile"}
    for name, limits in changes.items():
        for ref in set(current[name]) - set(limits):
            drop_counter(account_id, Scope(kinds[name], ref, 1))
    details = {"fields": sorted(changes)}
    record_audit(account_id, actor, "work.wip_settings_updated", "wip_settings", account_id, details)
    return get_account_settings(account_id)


def _exists(account_id: str, name: str, ref: str) -> bool:
    if name == "agents":
        return bool(db.agents_table().get_item(Key={"account_id": account_id, "agent_id": ref}).get("Item"))
    if name == "hosts":
        from execution import bridge

        return bridge.get_host(account_id, ref) is not None
    from execution import profiles

    return profiles.find_agent_profile(account_id, ref) is not None


# ---------------------------------------------------------------- project policy helpers


def groups_of(policy: dict[str, Any]) -> list[dict[str, Any]]:
    return [g for g in policy.get("capability_groups") or [] if isinstance(g, dict) and g.get("name")]


def task_in_group(task: dict[str, Any], group: dict[str, Any]) -> bool:
    return task.get("assigned_agent_group") == group.get("name") or (
        bool(task.get("assigned_agent_id")) and task.get("assigned_agent_id") in (group.get("agent_ids") or [])
    )


def task_scopes(project_id: str, task: dict[str, Any] | None, policy: dict[str, Any], acct: dict[str, Any]):
    """The limited scopes a task (in its given state) currently counts toward."""
    if not task:
        return []
    out: list[Scope] = []
    status = task.get("status")
    stage_limits = policy.get("wip_limits") or {}
    if status in stage_limits:
        out.append(Scope("stage", status, int(stage_limits[status]), project_id))
    if status in WIP_STATUSES:
        if policy.get("project_wip_limit"):
            out.append(Scope("project", project_id, int(policy["project_wip_limit"]), project_id))
        agent = task.get("assigned_agent_id")
        if agent and agent in acct.get("agents", {}):
            out.append(Scope("agent", agent, int(acct["agents"][agent]), None))
        for group in groups_of(policy):
            if group.get("wip_limit") and task_in_group(task, group):
                out.append(Scope("group", group["name"], int(group["wip_limit"]), project_id, group))
    return out


def job_is_active(job: dict[str, Any] | None) -> bool:
    if not job:
        return False
    status = job.get("status")
    return status in ACTIVE_LEASED or (status in WAITING and bool(job.get("host_id")))


def job_scopes(
    account_id: str, job: dict[str, Any], host_id: str | None, policy: dict[str, Any], acct: dict[str, Any]
) -> list[Scope]:
    """The limited scopes a job counts toward once dispatched to ``host_id``."""
    out: list[Scope] = []
    if host_id and host_id in acct.get("hosts", {}):
        out.append(Scope("host", host_id, int(acct["hosts"][host_id])))
    profile_id = job.get("agent_profile_id")
    if profile_id and profile_id in acct.get("agent_profiles", {}):
        out.append(Scope("agent_profile", profile_id, int(acct["agent_profiles"][profile_id])))
    groups = [g for g in groups_of(policy) if g.get("wip_limit") and g.get("capability")]
    if groups and profile_id:
        capabilities = set(_profile_capabilities(account_id, profile_id))
        for group in groups:
            if group["capability"] in capabilities:
                out.append(Scope("group_jobs", group["name"], int(group["wip_limit"]), job.get("project_id"), group))
    return out


def _profile_capabilities(account_id: str, profile_id: str) -> list[str]:
    try:
        from execution import profiles

        profile = profiles.find_agent_profile(account_id, profile_id)
    except Exception:  # pragma: no cover - defensive: a missing profile simply has no capabilities
        return []
    return list((profile or {}).get("capabilities") or [])


# ---------------------------------------------------------------- count items


def _counter(account_id: str, scope: Scope) -> dict[str, Any] | None:
    return c.get_item(wip_pk(account_id), scope.sk, consistent=True)


def members(account_id: str, scope: Scope) -> set[str]:
    item = _counter(account_id, scope) or {}
    return set(item.get("members") or set())


def drop_counter(account_id: str, scope: Scope) -> None:
    db.platform_table().delete_item(Key={"pk": wip_pk(account_id), "sk": scope.sk})


def _truth(account_id: str, scope: Scope) -> set[str]:
    """Recompute a scope's members from the stored tasks/jobs."""
    if scope.kind in ("project", "stage", "group"):
        from .tasks import load_tasks

        tasks = load_tasks(account_id, str(scope.project_id))
        if scope.kind == "stage":
            return {t["task_id"] for t in tasks if t.get("status") == scope.ref}
        active = [t for t in tasks if t.get("status") in WIP_STATUSES]
        if scope.kind == "project":
            return {t["task_id"] for t in active}
        return {t["task_id"] for t in active if task_in_group(t, scope.group or {"name": scope.ref})}
    if scope.kind == "agent":
        table = db.platform_table()
        kwargs: dict[str, Any] = {
            "IndexName": "gsi1",
            "KeyConditionExpression": Key("gsi1pk").eq(task_agent_gsi(account_id, scope.ref))
            & Key("gsi1sk").begins_with(TASK),
        }
        found: set[str] = set()
        while True:
            resp = table.query(**kwargs)
            for item in resp.get("Items", []):
                if (
                    item.get("account_id") == account_id
                    and item.get("assigned_agent_id") == scope.ref
                    and item.get("status") in WIP_STATUSES
                ):
                    found.add(item["task_id"])
            if "LastEvaluatedKey" not in resp or len(found) > MAX_WIP:
                return found
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    from execution import jobs as exec_jobs

    out: set[str] = set()
    capability = (scope.group or {}).get("capability")
    for job in exec_jobs.load_jobs(account_id):
        if not job_is_active(job):
            continue
        if scope.kind in ("host", "agent_profile"):
            owner = job.get("host_id") if scope.kind == "host" else job.get("agent_profile_id")
            if owner == scope.ref:
                out.add(job["job_id"])
        elif job.get("project_id") == scope.project_id and capability in _profile_capabilities(
            account_id, str(job.get("agent_profile_id"))
        ):
            out.add(job["job_id"])
    return out


def ensure_counter(account_id: str, scope: Scope) -> set[str]:
    """Members of a reconciled count item, building it from the stored data when needed."""
    item = _counter(account_id, scope)
    if item and item.get("reconciled_at"):
        return set(item.get("members") or set())
    truth = _truth(account_id, scope)
    _put_counter(account_id, scope, truth, conditional=True)
    item = _counter(account_id, scope) or {}
    return set(item.get("members") or set())


def _put_counter(account_id: str, scope: Scope, found: set[str], *, conditional: bool) -> None:
    item: dict[str, Any] = {
        "pk": wip_pk(account_id),
        "sk": scope.sk,
        "account_id": account_id,
        "scope": scope.kind,
        "ref": scope.ref,
        "reconciled_at": now_iso(),
    }
    if scope.project_id:
        item["project_id"] = scope.project_id
    if found:
        item["members"] = set(found)
    kwargs: dict[str, Any] = {"Item": item}
    if conditional:
        kwargs["ConditionExpression"] = "attribute_not_exists(reconciled_at)"
    try:
        db.platform_table().put_item(**kwargs)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def rebuild(account_id: str, scope: Scope) -> set[str]:
    """Unconditionally rebuild a count item from the stored data (reconcile route)."""
    found = _truth(account_id, scope)
    _put_counter(account_id, scope, found, conditional=False)
    return found


def add_item(account_id: str, scope: Scope, member: str, *, enforce: bool) -> dict[str, Any]:
    vals: dict[str, Any] = {":m": {member}, ":a": account_id, ":mid": member}
    condition = "attribute_exists(reconciled_at)"
    if enforce:
        condition += " AND (attribute_not_exists(members) OR size(members) < :lim OR contains(members, :mid))"
        vals[":lim"] = int(scope.limit)
    else:
        vals.pop(":mid")
    return {
        "Update": {
            "TableName": c.table_name(),
            "Key": c.attr({"pk": wip_pk(account_id), "sk": scope.sk}),
            "UpdateExpression": "ADD members :m SET account_id = :a",
            "ConditionExpression": condition,
            "ExpressionAttributeValues": c.values(vals),
        }
    }


def remove_item(account_id: str, scope: Scope, member: str) -> dict[str, Any]:
    return {
        "Update": {
            "TableName": c.table_name(),
            "Key": c.attr({"pk": wip_pk(account_id), "sk": scope.sk}),
            "UpdateExpression": "DELETE members :m",
            "ExpressionAttributeValues": c.values({":m": {member}}),
        }
    }


# ---------------------------------------------------------------- task guard


@dataclass
class Guard:
    """Count-item operations to run in the same transaction as a task or job write."""

    items: list[dict[str, Any]] = field(default_factory=list)
    overridden: list[dict[str, Any]] = field(default_factory=list)
    adds: list[Scope] = field(default_factory=list)


def _names(account_id: str, scopes: list[Scope]) -> dict[str, str]:
    """Display names for agents, hosts and profiles in messages (ids when unknown)."""
    names: dict[str, str] = {}
    for scope in scopes:
        try:
            if scope.kind == "agent":
                item = db.agents_table().get_item(Key={"account_id": account_id, "agent_id": scope.ref}).get("Item")
                if item and item.get("agent_name"):
                    names[scope.ref] = str(item["agent_name"])
            elif scope.kind == "host":
                from execution import bridge

                host = bridge.get_host(account_id, scope.ref)
                if host:
                    names[scope.ref] = str(host.get("display_name") or host.get("hostname") or scope.ref)
            elif scope.kind == "agent_profile":
                from execution import profiles

                profile = profiles.find_agent_profile(account_id, scope.ref)
                if profile and profile.get("name"):
                    names[scope.ref] = str(profile["name"])
        except Exception as exc:  # pragma: no cover - names are cosmetic
            log(logger, logging.DEBUG, "wip scope name not resolved", error=type(exc).__name__)
    return names


def wip_error(account_id: str, violations: list[dict[str, Any]], *, override_possible: bool) -> ApiError:
    message = " ".join(v["message"] for v in violations)
    if override_possible:
        message += " A user can override this limit with a reason (project policy allows WIP overrides)."
    return ApiError(409, "wip_limit_reached", message, violations)


def evaluate(account_id: str, adds: list[Scope], member: str) -> list[dict[str, Any]]:
    """Violations for adding ``member`` to each scope (count items are built first when needed)."""
    out: list[tuple[Scope, int]] = []
    for scope in adds:
        current = ensure_counter(account_id, scope)
        if member not in current and len(current) >= scope.limit:
            out.append((scope, len(current)))
    if not out:
        return []
    names = _names(account_id, [s for s, _ in out])
    return [violation(s, n, names) for s, n in out]


def plan_task(
    account_id: str,
    project_id: str,
    task_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any],
    *,
    policy: dict[str, Any],
    override: bool,
    actor_type: str,
    reason: str | None,
) -> Guard:
    """Count-item operations for a task moving from ``before`` to ``after``; raises 409 over a limit.

    ``override`` (user + ``allow_wip_override`` + reason) lets the add exceed the limit; otherwise the add is
    conditional so a concurrent writer that filled the last slot cancels this transaction.
    """
    acct = get_account_settings(account_id)
    old = {s.sk: s for s in task_scopes(project_id, before, policy, acct)}
    new = {s.sk: s for s in task_scopes(project_id, after, policy, acct)}
    adds = [s for sk, s in new.items() if sk not in old]
    removes = [s for sk, s in old.items() if sk not in new]
    guard = Guard(adds=adds)
    if not adds and not removes:
        return guard
    for scope in removes:
        ensure_counter(account_id, scope)
    violations = evaluate(account_id, adds, task_id)
    exceeded = {(v["scope"], v["ref"]) for v in violations}
    if violations:
        allowed = bool(policy.get("allow_wip_override"))
        if not override or actor_type != "user" or not allowed:
            raise wip_error(account_id, violations, override_possible=allowed and actor_type == "user")
        if not reason:
            raise validation_error([{"field": "reason", "issue": "required when overriding a WIP limit"}])
        guard.overridden = violations
    for scope in adds:
        guard.items.append(add_item(account_id, scope, task_id, enforce=(scope.kind, scope.ref) not in exceeded))
    for scope in removes:
        guard.items.append(remove_item(account_id, scope, task_id))
    return guard


def cancellation_codes(exc: ClientError) -> list[str]:
    reasons = exc.response.get("CancellationReasons") or []
    if reasons:
        return [str(r.get("Code", "None")) for r in reasons]
    message = exc.response.get("Error", {}).get("Message", "")
    if "[" in message and "]" in message:
        inner = message[message.index("[") + 1 : message.rindex("]")]
        return [part.strip() for part in inner.split(",")]
    return []


def run_task_transaction(
    items: list[dict[str, Any]],
    *,
    counter_start: int,
    label: str = "task",
) -> str | None:
    """Run ``items``; returns None on success, ``"counter"`` when a count-item condition failed.

    Raises ``409 version_conflict`` when the task item itself failed (a concurrent edit).
    """
    try:
        c.transact(items)
        return None
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        codes = cancellation_codes(exc)
        failed = [code == "ConditionalCheckFailed" for code in codes]
        if any(failed[counter_start:]) and not any(failed[:counter_start]):
            return "counter"
        raise conflict(f"The {label} was changed by someone else. Reload and try again.", "version_conflict") from exc


def record_task_override(
    account_id: str,
    project_id: str,
    task: dict[str, Any],
    guard: Guard,
    *,
    actor: str,
    reason: str | None,
    action: str,
) -> None:
    """Audit + task history for a WIP override (called after the write succeeded)."""
    if not guard.overridden:
        return
    from .tasks import write_history

    limits = [v["message"] for v in guard.overridden]
    record_audit(
        account_id,
        actor,
        "work.task_wip_override",
        "task",
        task["task_id"],
        {
            "project_id": project_id,
            "key": task.get("key"),
            "action": action,
            "reason": reason,
            "limits": [{k: v[k] for k in ("scope", "ref", "limit", "current")} for v in guard.overridden],
        },
    )
    write_history(
        account_id,
        project_id,
        task["task_id"],
        {
            "type": "wip_override",
            "reason": reason,
            "override": True,
            "changes": {"wip_limits": {"from": None, "to": "; ".join(limits)}},
            "actor": actor,
            "actor_type": "user",
        },
    )


def transition_block(
    account_id: str, project_id: str, item: dict[str, Any], target: str, policy: dict[str, Any], cache: dict
) -> list[dict[str, Any]]:
    """Read-only check used by ``allowed_transitions``: the violations a move to ``target`` would cause."""
    acct = cache.get("__acct__")
    if acct is None:
        acct = cache["__acct__"] = get_account_settings(account_id)
    before = {s.sk for s in task_scopes(project_id, item, policy, acct)}
    after = task_scopes(project_id, {**item, "status": target}, policy, acct)
    out: list[tuple[Scope, int]] = []
    for scope in after:
        if scope.sk in before:
            continue
        if scope.sk not in cache:
            stored = _counter(account_id, scope)
            if stored and stored.get("reconciled_at"):
                cache[scope.sk] = set(stored.get("members") or set())
            else:
                cache[scope.sk] = _truth(account_id, scope)
        current = cache[scope.sk]
        if item["task_id"] not in current and len(current) >= scope.limit:
            out.append((scope, len(current)))
    if not out:
        return []
    names = _names(account_id, [s for s, _ in out])
    return [violation(s, n, names) for s, n in out]


# ---------------------------------------------------------------- job guard (dispatch)


def prune_jobs(account_id: str, scope: Scope, current: set[str]) -> set[str]:
    """Remove members whose job is no longer active (or, for a host, no longer on that host)."""
    from execution import jobstore

    stale: set[str] = set()
    for job_id in sorted(current)[:MAX_PRUNE_READS]:
        job = jobstore.find_job(account_id, job_id)
        if not job_is_active(job) or (scope.kind == "host" and job.get("host_id") != scope.ref):
            stale.add(job_id)
    if stale:
        try:
            db.platform_table().update_item(
                Key={"pk": wip_pk(account_id), "sk": scope.sk},
                UpdateExpression="DELETE members :m",
                ConditionExpression="attribute_exists(reconciled_at)",
                ExpressionAttributeValues={":m": stale},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
    return current - stale


def job_usage(account_id: str, scope: Scope, *, prune: bool) -> set[str]:
    current = ensure_counter(account_id, scope)
    return prune_jobs(account_id, scope, current) if prune else current


def host_block(account_id: str, job: dict[str, Any], host_id: str, cache: dict) -> str | None:
    """Reason a host is at its WIP limit for this job (dispatch candidates), or None."""
    acct = cache.get("__acct__")
    if acct is None:
        acct = cache["__acct__"] = get_account_settings(account_id)
    if host_id not in acct.get("hosts", {}):
        return None
    scope = Scope("host", host_id, int(acct["hosts"][host_id]))
    if scope.sk not in cache:
        cache[scope.sk] = job_usage(account_id, scope, prune=True)
    current = cache[scope.sk]
    if job["job_id"] in current or len(current) < scope.limit:
        return None
    return describe(scope, len(current), _names(account_id, [scope]))


def job_level_block(account_id: str, job: dict[str, Any], policy: dict[str, Any]) -> list[dict[str, Any]]:
    """Agent-profile and capability-group violations for dispatching this job (any host)."""
    acct = get_account_settings(account_id)
    scopes = [s for s in job_scopes(account_id, job, None, policy, acct) if s.kind != "host"]
    out: list[tuple[Scope, int]] = []
    for scope in scopes:
        current = job_usage(account_id, scope, prune=True)
        if job["job_id"] not in current and len(current) >= scope.limit:
            out.append((scope, len(current)))
    if not out:
        return []
    names = _names(account_id, [s for s, _ in out])
    return [violation(s, n, names) for s, n in out]


def plan_dispatch(
    account_id: str,
    job: dict[str, Any],
    host_id: str,
    *,
    policy: dict[str, Any],
    override: bool,
    reason: str | None,
    actor_is_user: bool,
) -> Guard:
    """Count-item operations for dispatching ``job`` to ``host_id`` (raises 409 ``wip_limit_reached``)."""
    acct = get_account_settings(account_id)
    scopes = job_scopes(account_id, job, host_id, policy, acct)
    guard = Guard(adds=scopes)
    previous_host = job.get("host_id")
    if previous_host and previous_host != host_id and previous_host in acct.get("hosts", {}):
        guard.items.append(remove_item(account_id, Scope("host", previous_host, 1), job["job_id"]))
    if not scopes:
        return guard
    out: list[tuple[Scope, int]] = []
    for scope in scopes:
        current = job_usage(account_id, scope, prune=True)
        if job["job_id"] not in current and len(current) >= scope.limit:
            out.append((scope, len(current)))
    names = _names(account_id, [s for s, _ in out]) if out else {}
    violations = [violation(s, n, names) for s, n in out]
    exceeded = {(v["scope"], v["ref"]) for v in violations}
    if violations:
        allowed = bool(policy.get("allow_wip_override"))
        if not override or not actor_is_user or not allowed:
            raise wip_error(account_id, violations, override_possible=allowed and actor_is_user)
        if not reason:
            raise validation_error([{"field": "wip_override_reason", "issue": "required when overriding a WIP limit"}])
        guard.overridden = violations
    for scope in scopes:
        guard.items.append(add_item(account_id, scope, job["job_id"], enforce=(scope.kind, scope.ref) not in exceeded))
    return guard


def record_dispatch_override(account_id: str, job: dict[str, Any], guard: Guard, *, actor: str, reason: str | None):
    if not guard.overridden:
        return
    details = [{k: v[k] for k in ("scope", "ref", "limit", "current")} for v in guard.overridden]
    record_audit(
        account_id,
        actor,
        "execution.job_wip_override",
        "job",
        job["job_id"],
        {"project_id": job.get("project_id"), "task_id": job.get("task_id"), "reason": reason, "limits": details},
    )
    try:
        from .tasks import write_history

        write_history(
            account_id,
            str(job.get("project_id")),
            str(job.get("task_id")),
            {
                "type": "wip_override",
                "reason": reason,
                "override": True,
                "changes": {
                    "wip_limits": {"from": None, "to": "; ".join(v["message"] for v in guard.overridden)},
                    "job_id": {"from": None, "to": job["job_id"]},
                },
                "actor": actor,
                "actor_type": "user",
            },
        )
    except Exception as exc:  # pragma: no cover - the audit entry is the record of truth
        log(logger, logging.WARNING, "wip override history not written", error=type(exc).__name__)


def project_policy(account_id: str, project_id: str) -> dict[str, Any]:
    from .settings import get_work_settings

    return get_work_settings(account_id, project_id)


# ---------------------------------------------------------------- settings change hook


def on_project_settings_changed(
    account_id: str, project_id: str, before: dict[str, Any], after: dict[str, Any]
) -> None:
    """Delete count items whose limit was removed or whose group membership changed (rebuilt when re-used)."""
    stale: list[Scope] = []
    for status in set(before.get("wip_limits") or {}) - set(after.get("wip_limits") or {}):
        stale.append(Scope("stage", status, 1, project_id))
    if before.get("project_wip_limit") and not after.get("project_wip_limit"):
        stale.append(Scope("project", project_id, 1, project_id))
    old_groups = {g["name"]: g for g in groups_of(before)}
    new_groups = {g["name"]: g for g in groups_of(after)}
    for name, group in old_groups.items():
        replacement = new_groups.get(name)
        same = replacement is not None and all(replacement.get(k) == group.get(k) for k in ("capability", "agent_ids"))
        if not same or not (replacement or {}).get("wip_limit"):
            stale.append(Scope("group", name, 1, project_id))
            stale.append(Scope("group_jobs", name, 1, project_id))
    for scope in stale:
        drop_counter(account_id, scope)


# ---------------------------------------------------------------- status views


def project_status(account_id: str, project_id: str) -> dict[str, Any]:
    """Every limit that applies in the project, with its current count (count items are not modified)."""
    c.require_project(account_id, project_id)
    policy = project_policy(account_id, project_id)
    acct = get_account_settings(account_id)
    scopes: list[Scope] = []
    for status, limit in (policy.get("wip_limits") or {}).items():
        scopes.append(Scope("stage", status, int(limit), project_id))
    if policy.get("project_wip_limit"):
        scopes.append(Scope("project", project_id, int(policy["project_wip_limit"]), project_id))
    for group in groups_of(policy):
        if group.get("wip_limit"):
            scopes.append(Scope("group", group["name"], int(group["wip_limit"]), project_id, group))
            if group.get("capability"):
                scopes.append(Scope("group_jobs", group["name"], int(group["wip_limit"]), project_id, group))
    names = _names(account_id, scopes)
    rows = [_row(account_id, s, names) for s in scopes]
    return {
        "project_id": project_id,
        "allow_wip_override": bool(policy.get("allow_wip_override")),
        "wip_statuses": sorted(WIP_STATUSES, key=c.TASK_STATUSES.index),
        "limits": rows,
        "account_limits": {name: len(acct[name]) for name in ACCOUNT_FIELDS},
    }


def account_status(account_id: str) -> dict[str, Any]:
    acct = get_account_settings(account_id)
    kinds = {"hosts": "host", "agents": "agent", "agent_profiles": "agent_profile"}
    scopes = [Scope(kinds[name], ref, limit) for name in ACCOUNT_FIELDS for ref, limit in acct[name].items()]
    names = _names(account_id, scopes)
    return {"settings": acct, "limits": [_row(account_id, s, names) for s in scopes]}


def _row(account_id: str, scope: Scope, names: dict[str, str]) -> dict[str, Any]:
    stored = _counter(account_id, scope)
    if stored and stored.get("reconciled_at"):
        current = set(stored.get("members") or set())
        counted = "count_item"
    else:
        current = _truth(account_id, scope)
        counted = "computed"
    if scope.kind in JOB_KINDS and current:
        from execution import jobstore

        current = {
            j
            for j in current
            if job_is_active(jobstore.find_job(account_id, j))
            and (scope.kind != "host" or (jobstore.find_job(account_id, j) or {}).get("host_id") == scope.ref)
        }
    return {
        "scope": scope.kind,
        "ref": scope.ref,
        "name": names.get(scope.ref),
        "project_id": scope.project_id,
        "limit": scope.limit,
        "current": len(current),
        "at_limit": len(current) >= scope.limit,
        "unit": "tasks" if scope.kind == "stage" else scope.unit,
        "counted_from": counted,
        "members": sorted(current)[:100],
    }


def reconcile_project(account_id: str, project_id: str, actor: str) -> dict[str, Any]:
    c.require_project(account_id, project_id)
    policy = project_policy(account_id, project_id)
    acct = get_account_settings(account_id)
    scopes: list[Scope] = [Scope("stage", s, int(n), project_id) for s, n in (policy.get("wip_limits") or {}).items()]
    if policy.get("project_wip_limit"):
        scopes.append(Scope("project", project_id, int(policy["project_wip_limit"]), project_id))
    for group in groups_of(policy):
        if group.get("wip_limit"):
            scopes.append(Scope("group", group["name"], int(group["wip_limit"]), project_id, group))
            if group.get("capability"):
                scopes.append(Scope("group_jobs", group["name"], int(group["wip_limit"]), project_id, group))
    kinds = {"hosts": "host", "agents": "agent", "agent_profiles": "agent_profile"}
    scopes += [Scope(kinds[name], ref, limit) for name in ACCOUNT_FIELDS for ref, limit in acct[name].items()]
    for scope in scopes:
        rebuild(account_id, scope)
    record_audit(account_id, actor, "work.wip_reconciled", "project", project_id, {"scopes": len(scopes)})
    return project_status(account_id, project_id)


# ---------------------------------------------------------------- routes


def project_status_route(ctx):
    return ok(project_status(ctx.account_id, ctx.path("projectId")))


def reconcile_route(ctx):
    ctx.require_active()
    return ok(reconcile_project(ctx.account_id, ctx.path("projectId"), ctx.actor))


def account_status_route(ctx):
    return ok(account_status(ctx.account_id))


def get_settings_route(ctx):
    return ok(get_account_settings(ctx.account_id))


def put_settings_route(ctx):
    ctx.require_active()
    return ok(update_account_settings(ctx.account_id, ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "GET /v1/projects/{projectId}/work/wip": project_status_route,
    "POST /v1/projects/{projectId}/work/wip/reconcile": reconcile_route,
    "GET /v1/wip": account_status_route,
    "GET /v1/wip/settings": get_settings_route,
    "PUT /v1/wip/settings": put_settings_route,
}
