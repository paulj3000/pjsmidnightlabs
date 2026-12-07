"""Task Manager: tasks (CRUD, workflow transitions, history, comments, bulk operations, account-wide list).

Tasks live in the project's work partition as ``TASK#<task_id>`` with a human key
``TASK-<n>`` from the atomic counter ``SEQ#task``. Every create, edit, link change,
transition and override writes an immutable ``TASKHIST#<task_id>#<ulid>`` entry.
Comments are immutable ``TASKCMT#<task_id>#<ulid>`` items.

Workflow rules (see ``common.TRANSITIONS`` and ``settings``):

* the move must be an edge of the default workflow not disabled by the project policy
  (``409 invalid_transition``);
* only an authenticated *user* may move a task to ``verified`` or ``completed``
  (``403 user_action_required`` for agents, GitHub events, synchronization or the system);
* entering a development status or ``ready_for_qa`` with unsatisfied gating prerequisites
  is ``409 dependencies_incomplete`` unless the user overrides, the policy allows
  overrides and a reason is given; overrides are audited;
* ``ready_for_qa`` needs at least one acceptance criterion when the policy requires it;
  ``verified`` needs every criterion met with evidence (``409 acceptance_criteria_unmet``);
* ``blocked`` needs a reason, cleared when the task leaves ``blocked``.

An assigned agent is indexed on ``gsi1`` (``task_agent_gsi`` / ``TASK#<project>#<task>``)
for the account-wide "tasks of this agent" query; the entry moves with the assignment.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Key

from activity.service import record_activity, record_audit
from qa.keys import CASE, DEFECT, EVID, PLAN, qa_partition
from shared import db
from shared.errors import ApiError, bad_request, conflict, forbidden, not_found, validation_error
from shared.ids import AGENT_ID_RE, ulid
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso, parse_iso

from . import branches as br
from . import common as c
from . import dependencies as deps
from . import wip
from .keys import MS, REQ, TASK, TASK_SEQ_SK, TASKCMT, TASKHIST, task_agent_gsi, work_partition
from .settings import edge_allowed, get_work_settings, plain

ACTOR_TYPES = ("user", "agent", "github", "sync", "system")
INITIAL_STATUSES = ("backlog", "planning", "ready_for_development")
GATED_TARGETS = c.WORK_STATUSES | {"ready_for_qa"}
EVIDENCE_KINDS = ("qa_execution", "qa_run", "automated_report", "note")
EXTERNAL_PROVIDERS = ("trello", "github_issues")
EXTERNAL_SYNC_STATUSES = ("linked", "synced", "conflict", "error", "disconnected")
LINK_FIELDS = (
    "pull_requests",
    "commits",
    "issues",
    "requirement_ids",
    "defect_ids",
    "test_case_ids",
    "test_plan_ids",
    "external_refs",
)
ID_LIST_FIELDS = {
    "requirement_ids": "requirement",
    "defect_ids": "defect",
    "test_case_ids": "case",
    "test_plan_ids": "plan",
}
BULK_ACTIONS = ("transition", "assign", "set_priority", "set_milestone", "add_labels", "remove_labels", "archive")
SORT_KEYS = ("priority", "updated_at", "created_at", "due_date", "number", "status")
LIST_FILTERS = (
    "status",
    "type",
    "priority",
    "assigned_agent_id",
    "assigned_agent_group",
    "assigned_developer",
    "subsystem",
    "component",
    "milestone_id",
    "repository",
    "label",
    "requirement_id",
    "parent_task_id",
    "blocked",
    "include_archived",
    "q",
)
PRIORITY_RANK = {p: i for i, p in enumerate(c.TASK_PRIORITIES)}
STATUS_RANK = {s: i for i, s in enumerate(c.TASK_STATUSES)}

AC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CONNECTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_CRITERIA = 50
MAX_LABELS = 20
MAX_ID_LINKS = 50
MAX_REPO_REFS = 50
MAX_COMMITS = 100
MAX_EXTERNAL_REFS = 20
MAX_HISTORY_TEXT = 2000
MAX_BULK = 100
BODY_LIMIT = 65536

CLEARABLE = {
    "description",
    "subsystem",
    "component",
    "severity",
    "assigned_developer",
    "assigned_agent_id",
    "assigned_agent_group",
    "repository",
    "target_branch",
    "parent_task_id",
    "estimate_hours",
    "milestone_id",
    "due_date",
}
EDITABLE = {
    "title",
    "description",
    "acceptance_criteria",
    "type",
    "subsystem",
    "component",
    "priority",
    "severity",
    "assigned_developer",
    "assigned_agent_id",
    "assigned_agent_group",
    "repository",
    "target_branch",
    "pull_requests",
    "commits",
    "issues",
    "requirement_ids",
    "defect_ids",
    "test_case_ids",
    "test_plan_ids",
    "parent_task_id",
    "labels",
    "estimate_hours",
    "milestone_id",
    "due_date",
    "metadata",
    "branches",
}
# Request-only keys of PATCH (not stored): a user's WIP-limit override for an assignment change.
OVERRIDE_KEYS = {"wip_override", "override_reason"}
READ_ONLY = {
    "task_id",
    "project_id",
    "number",
    "key",
    "status_changed_at",
    "created_at",
    "created_by",
    "updated_at",
    "updated_by",
    "version",
    "actual_duration_seconds",
    "blocked_reason",
}
LIST_DEFAULTS = (
    "acceptance_criteria",
    "pull_requests",
    "commits",
    "issues",
    "requirement_ids",
    "defect_ids",
    "test_case_ids",
    "test_plan_ids",
    "labels",
    "external_refs",
    "branches",
)
NULL_DEFAULTS = (
    "description",
    "subsystem",
    "component",
    "severity",
    "status_changed_at",
    "assigned_developer",
    "assigned_agent_id",
    "assigned_agent_group",
    "repository",
    "target_branch",
    "parent_task_id",
    "estimate_hours",
    "actual_duration_seconds",
    "milestone_id",
    "due_date",
    "blocked_reason",
    "created_by",
    "updated_by",
)
INTERNAL_FIELDS = {"created_via", "started_at"}


# ---------------------------------------------------------------- shapes


def to_ddb(value: Any) -> Any:
    """Floats are not accepted by the DynamoDB resource; store them as Decimals."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_ddb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_ddb(v) for v in value]
    return value


def public_task(item: dict[str, Any]) -> dict[str, Any]:
    out = plain(c.clean(item))
    for name in INTERNAL_FIELDS:
        out.pop(name, None)
    for name in LIST_DEFAULTS:
        out[name] = list(out.get(name) or [])
    for name in NULL_DEFAULTS:
        out.setdefault(name, None)
    out.setdefault("metadata", {})
    out["version"] = int(out.get("version") or 1)
    return out


def summary(task: dict[str, Any]) -> dict[str, Any]:
    """TaskSummary: the compact shape used in lists, links and other modules."""
    return {
        "task_id": task.get("task_id"),
        "project_id": task.get("project_id"),
        "key": task.get("key"),
        "number": plain(task.get("number")),
        "title": task.get("title"),
        "type": task.get("type"),
        "priority": task.get("priority"),
        "status": task.get("status"),
        "assigned_developer": task.get("assigned_developer"),
        "assigned_agent_id": task.get("assigned_agent_id"),
        "milestone_id": task.get("milestone_id"),
        "labels": list(task.get("labels") or []),
        "due_date": task.get("due_date"),
        "updated_at": task.get("updated_at"),
        "blocked": task.get("status") == "blocked",
    }


def _clip(value: Any) -> Any:
    value = plain(value)
    if isinstance(value, str) and len(value) > MAX_HISTORY_TEXT:
        return value[:MAX_HISTORY_TEXT] + "…"
    return value


def public_history(item: dict[str, Any]) -> dict[str, Any]:
    keys = ("history_id", "type", "from", "to", "changes", "reason", "override", "actor", "actor_type", "at")
    out = {k: plain(item.get(k)) for k in keys}
    out["override"] = bool(out.get("override"))
    out["actor_type"] = out.get("actor_type") or "user"
    return out


def public_comment(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "comment_id": item.get("comment_id"),
        "body": item.get("body"),
        "attachments": plain(item.get("attachments") or []),
        "author": item.get("author"),
        "created_at": item.get("created_at"),
    }


# ---------------------------------------------------------------- storage helpers


def get_task(account_id: str, project_id: str, task_id: str, *, consistent: bool = False) -> dict[str, Any]:
    """Raw stored task (404 when missing, malformed or not in the caller's account/project)."""
    pk = c.work_pk(account_id, project_id)
    c.check_id("task", task_id, "Task")
    item = c.must_get(pk, f"{TASK}{task_id}", "Task", consistent=consistent)
    if item.get("account_id") != account_id:
        raise not_found("Task not found.")
    return item


def load_tasks(account_id: str, project_id: str) -> list[dict[str, Any]]:
    """Every task of a project (raw items), bounded by ``MAX_ITEMS_LOADED``; checks the project's account."""
    pk = c.work_pk(account_id, project_id)
    return [i for i in c.load_all(pk, TASK) if i.get("account_id") == account_id]


def _history_item(account_id: str, project_id: str, task_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    hid = ulid()
    item = {
        "pk": work_partition(account_id, project_id),
        "sk": f"{TASKHIST}{task_id}#{hid}",
        "account_id": account_id,
        "project_id": project_id,
        "task_id": task_id,
        "history_id": hid,
        "at": entry.get("at") or now_iso(),
        "actor": str(entry.get("actor") or "system")[:200],
        "actor_type": entry.get("actor_type") or "user",
    }
    for key in ("type", "from", "to", "reason", "override"):
        if entry.get(key) not in (None, ""):
            item[key] = entry[key]
    if entry.get("changes"):
        item["changes"] = to_ddb(
            {k: {"from": _clip(v.get("from")), "to": _clip(v.get("to"))} for k, v in entry["changes"].items()}
        )
    return item


def write_history(account_id: str, project_id: str, task_id: str, entry: dict[str, Any]) -> None:
    """Append one immutable history entry (``type``, ``from``, ``to``, ``changes``, ``reason``, ``actor``...)."""
    db.platform_table().put_item(Item=_history_item(account_id, project_id, task_id, entry))


def _next_number(pk: str) -> int:
    resp = db.platform_table().update_item(
        Key={"pk": pk, "sk": TASK_SEQ_SK},
        UpdateExpression="ADD seq :one",
        ExpressionAttributeValues={":one": 1},
        ReturnValues="UPDATED_NEW",
    )
    return int(resp["Attributes"]["seq"])


def _agent_exists(account_id: str, agent_id: str) -> bool:
    item = db.agents_table().get_item(Key={"account_id": account_id, "agent_id": agent_id}).get("Item")
    return bool(item)


def _assignment_keys(account_id: str, project_id: str, task_id: str, agent_id: str | None):
    if agent_id:
        return {"gsi1pk": task_agent_gsi(account_id, agent_id), "gsi1sk": f"{TASK}{project_id}#{task_id}"}, []
    return {}, ["gsi1pk", "gsi1sk"]


# ---------------------------------------------------------------- validation


def _label(payload: dict, name: str, issues: c.Issues, catalog: list[str] | None = None) -> str | None:
    value = c.text(payload, name, 100, issues)
    if value is None:
        return None
    if not c.LABEL_RE.match(value):
        issues.add(name, "has an invalid format")
        return None
    if catalog and value not in catalog:
        issues.add(name, "must be one of the project's configured values")
        return None
    return value


def _evidence(value: Any, field: str, issues: c.Issues) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.add(field, "must be an object or null")
        return None
    unknown = set(value) - {"kind", "ref", "note", "by", "at"}
    if unknown:
        issues.add(f"{field}.{sorted(unknown)[0]}", "unknown field")
        return None
    local = c.Issues()
    kind = c.choice(value, "kind", EVIDENCE_KINDS, local, required=True)
    ref = c.text(value, "ref", 200, local)
    note = c.text(value, "note", 2000, local, multiline=True)
    if kind == "note" and not note:
        local.add("note", "required for note evidence")
    elif kind and kind != "note" and not ref:
        local.add("ref", "required for this evidence kind")
    for entry in local:
        issues.add(f"{field}.{entry['field']}", entry["issue"])
    if local:
        return None
    return {"kind": kind, "ref": ref, "note": note}


def _criteria(
    value: Any, issues: c.Issues, *, current: list[dict[str, Any]], actor: str, source: str, at: str
) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or len(value) > MAX_CRITERIA:
        issues.add("acceptance_criteria", f"must be a list of at most {MAX_CRITERIA} criteria")
        return None
    previous = {str(p.get("id")): plain(p) for p in current}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, entry in enumerate(value):
        field = f"acceptance_criteria[{idx}]"
        if isinstance(entry, str):
            entry = {"text": entry}
        if not isinstance(entry, dict):
            issues.add(field, "must be an object")
            continue
        unknown = set(entry) - {"id", "text", "met", "evidence"}
        if unknown:
            issues.add(f"{field}.{sorted(unknown)[0]}", "unknown field")
            continue
        local = c.Issues()
        text = c.text(entry, "text", 2000, local, required=True, multiline=True)
        cid = entry.get("id")
        if cid is not None and (not isinstance(cid, str) or not AC_ID_RE.match(cid)):
            local.add("id", "must be 1-40 of A-Z a-z 0-9 _ -")
        met = entry.get("met")
        if met is not None and not isinstance(met, bool):
            local.add("met", "must be a boolean")
        evidence = _evidence(entry.get("evidence"), "evidence", local) if "evidence" in entry else None
        for e in local:
            issues.add(f"{field}.{e['field']}", e["issue"])
        if local:
            continue
        if not cid:
            cid = f"ac_{ulid().lower()[-12:]}"
        if cid in seen:
            issues.add(f"{field}.id", "must be unique")
            continue
        seen.add(cid)
        prev = previous.get(cid)
        same_text = bool(prev) and prev.get("text") == text
        if met is None:
            met = bool(prev.get("met")) if same_text else False
        if "evidence" in entry:
            old = (prev or {}).get("evidence") or None
            if evidence and old and all(evidence.get(k) == old.get(k) for k in ("kind", "ref", "note")):
                evidence = old
            elif evidence:
                evidence = {**evidence, "by": actor[:200], "at": at}
        else:
            evidence = ((prev or {}).get("evidence") or None) if same_text else None
        if met and source != "user" and not (prev and prev.get("met") and same_text):
            issues.add(f"{field}.met", "only a user can mark an acceptance criterion met")
            continue
        out.append({"id": cid, "text": text, "met": bool(met), "evidence": evidence})
    return out


def _repo_refs(value: Any, name: str, issues: c.Issues, maximum: int) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or len(value) > maximum:
        issues.add(name, f"must be a list of at most {maximum} references")
        return None
    out: list[dict[str, Any]] = []
    for idx, ref in enumerate(value):
        repo = ref.get("repository") if isinstance(ref, dict) else None
        number = ref.get("number") if isinstance(ref, dict) else None
        if (
            not isinstance(ref, dict)
            or set(ref) - {"repository", "number"}
            or not isinstance(repo, str)
            or not c.REPO_FULL_NAME_RE.match(repo)
            or isinstance(number, bool)
            or not isinstance(number, int)
            or not 1 <= number <= 10**9
        ):
            issues.add(f"{name}[{idx}]", "must be {repository: owner/name, number}")
            return None
        entry = {"repository": repo, "number": number}
        if entry not in out:
            out.append(entry)
    return out


def _commit_refs(value: Any, issues: c.Issues) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or len(value) > MAX_COMMITS:
        issues.add("commits", f"must be a list of at most {MAX_COMMITS} references")
        return None
    out: list[dict[str, Any]] = []
    for idx, ref in enumerate(value):
        repo = ref.get("repository") if isinstance(ref, dict) else None
        sha = ref.get("sha") if isinstance(ref, dict) else None
        if (
            not isinstance(ref, dict)
            or set(ref) - {"repository", "sha"}
            or not isinstance(repo, str)
            or not c.REPO_FULL_NAME_RE.match(repo)
            or not isinstance(sha, str)
            or not c.SHA_RE.match(sha.lower())
        ):
            issues.add(f"commits[{idx}]", "must be {repository: owner/name, sha}")
            return None
        entry = {"repository": repo, "sha": sha.lower()}
        if entry not in out:
            out.append(entry)
    return out


def _external_refs(value: Any, issues: c.Issues) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or len(value) > MAX_EXTERNAL_REFS:
        issues.add("external_refs", f"must be a list of at most {MAX_EXTERNAL_REFS} references")
        return None
    out: list[dict[str, Any]] = []
    for idx, ref in enumerate(value):
        field = f"external_refs[{idx}]"
        if not isinstance(ref, dict) or set(ref) - {
            "provider",
            "connection_id",
            "external_id",
            "url",
            "sync_status",
            "last_synced_at",
        }:
            issues.add(field, "must be an external reference object")
            return None
        local = c.Issues()
        provider = c.choice(ref, "provider", EXTERNAL_PROVIDERS, local, required=True)
        conn = ref.get("connection_id")
        if not isinstance(conn, str) or not CONNECTION_ID_RE.match(conn):
            local.add("connection_id", "must be a connection id")
        external_id = c.text(ref, "external_id", 200, local, required=True)
        link = c.url(ref, "url", local)
        if link and not link.lower().startswith("https://"):
            local.add("url", "must be an https URL")
        status = c.choice(ref, "sync_status", EXTERNAL_SYNC_STATUSES, local, default="linked")
        synced = c.text(ref, "last_synced_at", 40, local)
        for e in local:
            issues.add(f"{field}.{e['field']}", e["issue"])
        if local:
            return None
        out.append(
            {
                "provider": provider,
                "connection_id": conn,
                "external_id": external_id,
                "url": link,
                "sync_status": status,
                "last_synced_at": synced,
            }
        )
    return out


def _id_list(
    account_id: str, project_id: str, name: str, value: Any, issues: c.Issues, known: set[str]
) -> list[str] | None:
    kind = ID_LIST_FIELDS[name]
    if not isinstance(value, list) or len(value) > MAX_ID_LINKS:
        issues.add(name, f"must be a list of at most {MAX_ID_LINKS} ids")
        return None
    out: list[str] = []
    for idx, entry in enumerate(value):
        valid = c.is_id(kind, entry) if kind in ("requirement",) else _qa_id(kind, entry)
        if not valid:
            issues.add(f"{name}[{idx}]", f"must be a {kind} id")
            return None
        if entry in out:
            continue
        if entry not in known and not _exists(account_id, project_id, kind, entry):
            issues.add(f"{name}[{idx}]", f"{kind} not found in this project")
            return None
        out.append(entry)
    return out


def _qa_id(kind: str, value: Any) -> bool:
    from qa import common as qc

    return qc.is_id(kind, value)


def _exists(account_id: str, project_id: str, kind: str, entity_id: str) -> bool:
    if kind == "requirement":
        pk, sk = work_partition(account_id, project_id), f"{REQ}{entity_id}"
    elif kind == "milestone":
        pk, sk = work_partition(account_id, project_id), f"{MS}{entity_id}"
    elif kind == "task":
        pk, sk = work_partition(account_id, project_id), f"{TASK}{entity_id}"
    else:
        prefix = {"defect": DEFECT, "case": CASE, "plan": PLAN, "evidence": EVID}[kind]
        pk, sk = qa_partition(account_id, project_id), f"{prefix}{entity_id}"
    item = c.get_item(pk, sk)
    return bool(item) and item.get("account_id", account_id) == account_id


def _validate(
    account_id: str,
    project_id: str,
    payload: dict[str, Any],
    *,
    creating: bool,
    current: dict[str, Any] | None,
    actor: str,
    source: str,
    allow_external: bool = False,
    trusted_branches: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """Returns (sets, removes). ``None`` in PATCH payloads clears optional fields."""
    issues = c.Issues()
    current = current or {}
    sets: dict[str, Any] = {}
    removes: list[str] = []
    allowed = EDITABLE | {"expected_version"}
    allowed = allowed | ({"status"} if creating else OVERRIDE_KEYS)
    if source != "user" or allow_external:
        allowed = allowed | {"external_refs"}
    for key in payload:
        if key in allowed:
            continue
        if key == "status":
            issues.add(key, "use the transition endpoint to change the status")
        elif key in READ_ONLY:
            issues.add(key, "is read-only")
        else:
            issues.add(key, "unknown field")
    if not creating:
        for key in CLEARABLE:
            if key in payload and payload[key] is None:
                removes.append(key)
    policy = get_work_settings(account_id, project_id)
    at = now_iso()
    if creating or "title" in payload:
        sets["title"] = c.text(payload, "title", 200, issues, required=True)
    value = c.text(payload, "description", 20000, issues, multiline=True)
    if value is not None:
        sets["description"] = value
    if "acceptance_criteria" in payload:
        if payload["acceptance_criteria"] is None:
            sets["acceptance_criteria"] = []
        else:
            crit = _criteria(
                payload["acceptance_criteria"],
                issues,
                current=list(current.get("acceptance_criteria") or []),
                actor=actor,
                source=source,
                at=at,
            )
            if crit is not None:
                sets["acceptance_criteria"] = crit
    for name, options in (("type", c.TASK_TYPES), ("priority", c.TASK_PRIORITIES), ("severity", c.TASK_SEVERITIES)):
        value = c.choice(payload, name, options, issues)
        if value is not None:
            sets[name] = value
    if creating:
        value = c.choice(payload, "status", INITIAL_STATUSES, issues)
        if value is not None:
            sets["status"] = value
    for name, catalog_key in (("subsystem", "subsystems"), ("component", "components")):
        value = _label(payload, name, issues, policy.get(catalog_key))
        if value is not None:
            sets[name] = value
    value = c.text(payload, "assigned_developer", 120, issues)
    if value is not None:
        if not c.DEVELOPER_RE.match(value):
            issues.add("assigned_developer", "has an invalid format")
        else:
            sets["assigned_developer"] = value
    agent = payload.get("assigned_agent_id")
    if agent not in (None, ""):
        if not isinstance(agent, str) or not AGENT_ID_RE.match(agent):
            issues.add("assigned_agent_id", "must be an agent id")
        elif agent != current.get("assigned_agent_id") and not _agent_exists(account_id, agent):
            issues.add("assigned_agent_id", "agent not found")
        else:
            sets["assigned_agent_id"] = agent
    value = _label(payload, "assigned_agent_group", issues)
    if value is not None:
        sets["assigned_agent_group"] = value
    repo = payload.get("repository")
    if repo not in (None, ""):
        if not isinstance(repo, str) or not c.REPO_FULL_NAME_RE.match(repo.strip()):
            issues.add("repository", "must be a repository full name (owner/name)")
        else:
            sets["repository"] = repo.strip()
    value = c.branch(payload, "target_branch", issues)
    if value is not None:
        sets["target_branch"] = value
    for name, maximum in (("pull_requests", MAX_REPO_REFS), ("issues", MAX_REPO_REFS)):
        if payload.get(name) is not None:
            refs = _repo_refs(payload[name], name, issues, maximum)
            if refs is not None:
                sets[name] = refs
    if payload.get("commits") is not None:
        refs = _commit_refs(payload["commits"], issues)
        if refs is not None:
            sets["commits"] = refs
    if payload.get("external_refs") is not None and "external_refs" in allowed:
        refs = _external_refs(payload["external_refs"], issues)
        if refs is not None:
            sets["external_refs"] = refs
    for name in ID_LIST_FIELDS:
        if payload.get(name) is not None:
            ids = _id_list(account_id, project_id, name, payload[name], issues, set(current.get(name) or []))
            if ids is not None:
                sets[name] = ids
    parent = payload.get("parent_task_id")
    if parent not in (None, ""):
        if not c.is_id("task", parent):
            issues.add("parent_task_id", "must be a task id")
        elif parent != current.get("parent_task_id") and not _exists(account_id, project_id, "task", parent):
            issues.add("parent_task_id", "task not found in this project")
        else:
            sets["parent_task_id"] = parent
    milestone = payload.get("milestone_id")
    if milestone not in (None, ""):
        if not c.is_id("milestone", milestone):
            issues.add("milestone_id", "must be a milestone id")
        elif milestone != current.get("milestone_id") and not _exists(account_id, project_id, "milestone", milestone):
            issues.add("milestone_id", "milestone not found in this project")
        else:
            sets["milestone_id"] = milestone
    if payload.get("labels") is not None:
        labels = c.string_list(payload, "labels", issues, max_items=MAX_LABELS, max_length=50, pattern=c.LABEL_RE)
        if labels is not None:
            sets["labels"] = labels
    hours = payload.get("estimate_hours")
    if hours is not None:
        if isinstance(hours, bool) or not isinstance(hours, int | float) or not 0 <= hours <= 100000:
            issues.add("estimate_hours", "must be a number between 0 and 100000")
        else:
            sets["estimate_hours"] = round(float(hours), 2) if isinstance(hours, float) else hours
    due = payload.get("due_date")
    if due not in (None, ""):
        if not isinstance(due, str) or not DATE_RE.match(due) or not _valid_date(due):
            issues.add("due_date", "must be a date (YYYY-MM-DD)")
        else:
            sets["due_date"] = due
    meta = c.metadata(payload.get("metadata"), issues)
    if meta is not None:
        sets["metadata"] = meta
    if "branches" in payload:
        entries = br.normalize(
            payload["branches"],
            list(plain(current.get("branches") or [])),
            issues,
            trusted=trusted_branches,
            job_exists=br._job_exists_fn(account_id, project_id),
        )
        if entries is not None:
            sets["branches"] = entries
    if "wip_override" in payload and not isinstance(payload["wip_override"], bool):
        issues.add("wip_override", "must be a boolean")
    if payload.get("override_reason") is not None:
        c.text(payload, "override_reason", 2000, issues, multiline=True)
    c.expected_version(payload, issues)
    issues.raise_if_any()
    return sets, removes


def _valid_date(value: str) -> bool:
    from datetime import date

    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _check_parent(account_id: str, project_id: str, task: dict[str, Any] | None, task_id: str, parent_id: str) -> None:
    """Reject parent/child cycles and nesting deeper than ``MAX_SUBTASK_DEPTH``."""
    if parent_id == task_id:
        raise deps.cycle_error("A task cannot be its own parent.", [task_id, task_id])
    pk = work_partition(account_id, project_id)
    chain = [parent_id]
    depth = 1  # depth of the task under the new parent (root tasks have depth 0)
    cursor = c.get_item(pk, f"{TASK}{parent_id}")
    while cursor and cursor.get("parent_task_id"):
        nxt = cursor["parent_task_id"]
        chain.append(nxt)
        if nxt == task_id:
            labels = [str((task or {}).get("key") or task_id), *chain]
            raise deps.cycle_error("This parent would create a circular subtask relationship.", labels)
        depth += 1
        if depth > c.MAX_SUBTASK_DEPTH + 1:
            break
        cursor = c.get_item(pk, f"{TASK}{nxt}")
    height = 0
    if task is not None:
        children: dict[str, list[str]] = {}
        for item in load_tasks(account_id, project_id):
            if item.get("parent_task_id"):
                children.setdefault(item["parent_task_id"], []).append(item["task_id"])
        frontier, seen = [task_id], {task_id}
        while frontier:
            nxt_frontier = [ch for tid in frontier for ch in children.get(tid, []) if ch not in seen]
            if not nxt_frontier:
                break
            seen.update(nxt_frontier)
            height += 1
            frontier = nxt_frontier
            if height > c.MAX_SUBTASK_DEPTH:
                break
    if depth + height > c.MAX_SUBTASK_DEPTH:
        raise conflict(f"Subtasks may be nested at most {c.MAX_SUBTASK_DEPTH} levels deep.", "subtask_depth_exceeded")


def _changes(current: dict[str, Any], sets: dict[str, Any], removes: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key, value in sets.items():
        before = plain(current.get(key))
        if before in (None, [], {}) and value in (None, [], {}):
            continue
        if before != value:
            out[key] = {"from": before, "to": value}
    for key in removes:
        if current.get(key) not in (None, "", [], {}):
            out[key] = {"from": plain(current.get(key)), "to": None}
    return out


# ---------------------------------------------------------------- WIP-guarded writes


def _task_update_item(pk: str, sk: str, version: int, sets: dict[str, Any], removes: list[str] | None) -> dict:
    """The transaction form of ``common.versioned_update`` (``version = :v`` → ``version + 1``)."""
    names: dict[str, str] = {}
    vals: dict[str, Any] = {":v": version, ":next": version + 1}
    parts = ["version = :next"]
    for idx, (key, value) in enumerate(sets.items()):
        names[f"#s{idx}"] = key
        vals[f":s{idx}"] = value
        parts.append(f"#s{idx} = :s{idx}")
    expression = "SET " + ", ".join(parts)
    if removes:
        for idx, key in enumerate(removes):
            names[f"#r{idx}"] = key
        expression += " REMOVE " + ", ".join(f"#r{idx}" for idx in range(len(removes)))
    spec: dict[str, Any] = {
        "TableName": c.table_name(),
        "Key": c.attr({"pk": pk, "sk": sk}),
        "UpdateExpression": expression,
        "ConditionExpression": "attribute_exists(sk) AND version = :v",
        "ExpressionAttributeValues": c.values(vals),
    }
    if names:
        spec["ExpressionAttributeNames"] = names
    return {"Update": spec}


def _guarded(base: list[dict[str, Any]], plan, *, fallback=None) -> wip.Guard:
    """Write ``base`` (+ the WIP count-item operations of ``plan()``) in one transaction.

    A count-item condition failure means a concurrent writer took the last slot: the plan is re-evaluated
    (raising ``409 wip_limit_reached`` with the fresh count) and the write retried at most twice.
    ``fallback`` performs the plain write when no count item is involved (keeps the v0.4 code path).
    """
    for _attempt in range(3):
        guard = plan()
        if not guard.items and fallback is not None:
            fallback()
            return guard
        outcome = wip.run_task_transaction([*base, *guard.items], counter_start=len(base))
        if outcome is None:
            return guard
    plan()
    raise conflict("The WIP count changed while this request ran. Try again.", "wip_limit_reached")


# ---------------------------------------------------------------- create / update


def _create(
    account_id: str,
    project_id: str,
    payload: Any,
    actor: str,
    *,
    source: str = "user",
    note: str | None = None,
) -> dict[str, Any]:
    if source not in ACTOR_TYPES:
        raise ValueError(f"unknown task source {source!r}")
    pk = c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    sets, _ = _validate(account_id, project_id, payload, creating=True, current=None, actor=actor, source=source)
    task_id = c.new_id("task")
    if sets.get("parent_task_id"):
        _check_parent(account_id, project_id, None, task_id, sets["parent_task_id"])
    number = _next_number(pk)
    at = now_iso()
    item: dict[str, Any] = {
        "type": "feature",
        "priority": "medium",
        "status": "backlog",
        "metadata": {},
        **{name: [] for name in LIST_DEFAULTS},
        **{k: v for k, v in sets.items() if v is not None},
        "pk": pk,
        "sk": f"{TASK}{task_id}",
        "account_id": account_id,
        "project_id": project_id,
        "task_id": task_id,
        "number": number,
        "key": f"TASK-{number}",
        "status_changed_at": at,
        "created_at": at,
        "created_by": actor[:200],
        "updated_at": at,
        "updated_by": actor[:200],
        "created_via": source,
        "version": 1,
    }
    keys, _ = _assignment_keys(account_id, project_id, task_id, item.get("assigned_agent_id"))
    item.update(keys)
    item = to_ddb(item)
    history = _history_item(
        account_id,
        project_id,
        task_id,
        {"type": "created", "to": item["status"], "reason": note, "actor": actor, "actor_type": source, "at": at},
    )
    base = [
        {
            "Put": {
                "TableName": c.table_name(),
                "Item": c.attr(item),
                "ConditionExpression": "attribute_not_exists(sk)",
            }
        },
        {"Put": {"TableName": c.table_name(), "Item": c.attr(history)}},
    ]
    policy = get_work_settings(account_id, project_id)

    def plan() -> wip.Guard:
        return wip.plan_task(
            account_id, project_id, task_id, None, item, policy=policy, override=False, actor_type=source, reason=None
        )

    _guarded(base, plan)
    record_activity(
        account_id,
        type="work.task_created",
        title=f"Task {item['key']} created: {item['title']}",
        project_ids=[project_id],
        agent_id=item.get("assigned_agent_id"),
        actor=actor,
        details={"task_id": task_id, "key": item["key"], "source": source},
    )
    return public_task(item)


def create_task(account_id: str, project_id: str, payload: dict, actor: str, *, source: str = "user") -> dict:
    """Create a task (``source`` is the actor type recorded in history). Returns the public Task."""
    return _create(account_id, project_id, payload, actor, source=source)


def update_task(
    account_id: str,
    project_id: str,
    task_id: str,
    payload: Any,
    actor: str,
    *,
    actor_type: str = "user",
    allow_external: bool = False,
    trusted_branches: bool = False,
) -> dict[str, Any]:
    """Field edits with optimistic concurrency. Returns the stored (raw) task after the update.

    An assignment change that puts an in-progress task into a limited agent or capability group is checked
    against the WIP limits (``409 wip_limit_reached``); ``wip_override: true`` + ``override_reason`` lets a
    user override it when the project allows WIP overrides.
    """
    payload = c.body_object(payload)
    item = get_task(account_id, project_id, task_id, consistent=True)
    sets, removes = _validate(
        account_id,
        project_id,
        payload,
        creating=False,
        current=item,
        actor=actor,
        source=actor_type,
        allow_external=allow_external,
        trusted_branches=trusted_branches,
    )
    version = c.check_expected(item, payload.get("expected_version"), "task")
    if sets.get("parent_task_id") and sets["parent_task_id"] != item.get("parent_task_id"):
        _check_parent(account_id, project_id, item, task_id, sets["parent_task_id"])
    changes = _changes(item, sets, removes)
    if not changes:
        return item
    sets = {k: v for k, v in sets.items() if k in changes}
    removes = [k for k in removes if k in changes]
    if "assigned_agent_id" in changes:
        keys, key_removes = _assignment_keys(account_id, project_id, task_id, sets.get("assigned_agent_id"))
        sets.update(keys)
        removes.extend(key_removes)
    at = now_iso()
    sets.update({"updated_at": at, "updated_by": actor[:200]})
    after_state = {k: v for k, v in {**item, **sets}.items() if k not in removes}
    policy = get_work_settings(account_id, project_id)
    override = payload.get("wip_override") is True
    override_reason = (payload.get("override_reason") or "").strip() or None

    def plan() -> wip.Guard:
        return wip.plan_task(
            account_id,
            project_id,
            task_id,
            item,
            after_state,
            policy=policy,
            override=override,
            actor_type=actor_type,
            reason=override_reason,
        )

    guard = _guarded(
        [_task_update_item(item["pk"], item["sk"], version, to_ddb(sets), removes or None)],
        plan,
        fallback=lambda: c.versioned_update(
            item["pk"], item["sk"], current_version=version, sets=to_ddb(sets), removes=removes or None, label="task"
        ),
    )
    wip.record_task_override(account_id, project_id, item, guard, actor=actor, reason=override_reason, action="assign")
    link_only = set(changes) <= {*LINK_FIELDS, "branches"}
    write_history(
        account_id,
        project_id,
        task_id,
        {"type": "link" if link_only else "update", "changes": changes, "actor": actor, "actor_type": actor_type},
    )
    record_activity(
        account_id,
        type="work.task_updated",
        title=f"Task {item.get('key')} updated",
        severity="debug" if link_only else "info",
        project_ids=[project_id],
        agent_id=sets.get("assigned_agent_id") or item.get("assigned_agent_id"),
        actor=actor,
        details={"task_id": task_id, "key": item.get("key"), "fields": sorted(changes)},
    )
    return get_task(account_id, project_id, task_id, consistent=True)


def update_links(account_id: str, project_id: str, task_id: str, actor: str, *, add: dict[str, list], source: str):
    """Add association entries (PRs, commits, issues, ids, external refs) without removing existing ones.

    Used by integrations/corrective tasks. Retries a few times on concurrent edits. Returns the public Task.
    """
    if not isinstance(add, dict) or set(add) - set(LINK_FIELDS):
        raise validation_error([{"field": "add", "issue": "unknown association field"}])
    actor_type = source if source in ACTOR_TYPES else "system"
    for attempt in range(3):
        item = get_task(account_id, project_id, task_id, consistent=True)
        merged: dict[str, Any] = {}
        for name, entries in add.items():
            existing = plain(list(item.get(name) or []))
            if name == "external_refs":
                incoming = _external_refs(entries, c.Issues()) if entries is not None else []
                if incoming is None:
                    issues = c.Issues()
                    _external_refs(entries, issues)
                    issues.raise_if_any()
                keyed = {(r["provider"], r["connection_id"], r["external_id"]): r for r in existing}
                for ref in incoming or []:
                    keyed[(ref["provider"], ref["connection_id"], ref["external_id"])] = ref
                merged[name] = list(keyed.values())[:MAX_EXTERNAL_REFS]
            else:
                combined = existing + [e for e in (entries or []) if e not in existing]
                merged[name] = combined
        payload = {**merged, "expected_version": int(item.get("version", 1))}
        try:
            update_task(account_id, project_id, task_id, payload, actor, actor_type=actor_type, allow_external=True)
            return public_task(get_task(account_id, project_id, task_id, consistent=True))
        except ApiError as exc:
            if exc.code != "version_conflict" or attempt == 2:
                raise
    raise conflict("The task was changed by someone else. Reload and try again.", "version_conflict")


# ---------------------------------------------------------------- transitions


def _criteria_unmet(item: dict[str, Any], policy: dict[str, Any]) -> str | None:
    criteria = list(item.get("acceptance_criteria") or [])
    if not criteria and policy.get("require_acceptance_criteria_for_qa", True):
        return "The task has no acceptance criteria."
    unmet = [cr for cr in criteria if not cr.get("met") or not cr.get("evidence")]
    if unmet:
        return f"{len(unmet)} acceptance criterion/criteria not met with evidence."
    return None


def evaluate_transition(
    item: dict[str, Any],
    target: str,
    policy: dict[str, Any],
    blocked_by: list[dict[str, Any]],
    *,
    actor_type: str = "user",
    override: bool = False,
) -> None:
    """Raise the ApiError that forbids ``item -> target`` (structural/policy checks only)."""
    current = item.get("status", "backlog")
    if target in c.USER_ONLY_TARGETS and actor_type != "user":
        raise forbidden(
            f"Only a signed-in user can move a task to {target}; {actor_type} events never verify or complete tasks.",
            "user_action_required",
        )
    if target == current or not edge_allowed(policy, current, target):
        raise conflict(f"A task cannot move from {current} to {target}.", "invalid_transition")
    needs_criteria = target == "ready_for_qa" and policy.get("require_acceptance_criteria_for_qa", True)
    if needs_criteria and not item.get("acceptance_criteria"):
        raise conflict(
            "Add at least one acceptance criterion before moving the task to QA.", "acceptance_criteria_required"
        )
    if target == "verified":
        reason = _criteria_unmet(item, policy)
        if reason:
            raise conflict(
                f"Every acceptance criterion must be met with evidence before verification. {reason}",
                "acceptance_criteria_unmet",
            )
    if target in GATED_TARGETS and blocked_by:
        keys = ", ".join(str(t.get("key") or t.get("task_id")) for t in blocked_by[:10])
        if not override:
            raise conflict(f"Prerequisite tasks are not complete: {keys}.", "dependencies_incomplete")
        if actor_type != "user" or not policy.get("allow_dependency_override", False):
            raise conflict(
                f"Prerequisite tasks are not complete ({keys}) and this project does not allow overrides.",
                "dependencies_incomplete",
            )


def allowed_transitions(
    item: dict[str, Any],
    policy: dict[str, Any],
    blocked_by: list[dict[str, Any]],
    *,
    account_id: str | None = None,
    project_id: str | None = None,
) -> list:
    """Every target of the workflow with whether it is allowed now, why not and whether an override is possible.

    With ``account_id``/``project_id`` the WIP limits are checked too (read-only): a target over a limit is
    not allowed, with ``wip_limited: true`` and ``override_possible`` when the project allows WIP overrides.
    """
    current = item.get("status", "backlog")
    wip_cache: dict[str, Any] = {}
    targets = list(c.TRANSITIONS.get(current, ()))
    if current == "ready_for_qa" and edge_allowed(policy, current, "completed"):
        targets.append("completed")
    out = []
    for target in sorted(set(targets), key=lambda s: STATUS_RANK[s]):
        entry: dict[str, Any] = {"to": target, "allowed": True, "reason": None, "override_possible": False}
        try:
            evaluate_transition(item, target, policy, blocked_by)
        except ApiError as exc:
            entry["allowed"] = False
            entry["reason"] = exc.message
            if exc.code == "dependencies_incomplete" and policy.get("allow_dependency_override", False):
                try:
                    evaluate_transition(item, target, policy, blocked_by, override=True)
                    entry["override_possible"] = True
                except ApiError:
                    pass
        if account_id and project_id and target in c.TASK_STATUSES:
            blocked = (not entry["allowed"]) and not entry["override_possible"]
            violations = (
                [] if blocked else wip.transition_block(account_id, project_id, item, target, policy, wip_cache)
            )
            if violations:
                message = " ".join(v["message"] for v in violations)
                entry["reason"] = f"{entry['reason']} {message}" if entry["reason"] else message
                entry["wip_limited"] = True
                entry["wip"] = violations
                was_allowed = entry["allowed"]
                entry["allowed"] = False
                entry["override_possible"] = bool(policy.get("allow_wip_override")) and (
                    was_allowed or entry["override_possible"]
                )
        out.append(entry)
    return out


def transition_task(
    account_id: str,
    project_id: str,
    task_id: str,
    to: str,
    actor: str,
    *,
    actor_type: str = "user",
    reason: str | None = None,
    override: bool = False,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Move a task through the workflow; returns the public Task. See the module docstring for the rules."""
    if actor_type not in ACTOR_TYPES:
        raise ValueError(f"unknown actor type {actor_type!r}")
    issues = c.Issues()
    if to not in c.TASK_STATUSES:
        issues.add("to", "must be one of: " + ", ".join(c.TASK_STATUSES))
    if reason is not None:
        reason = c.text({"reason": reason}, "reason", 2000, issues, multiline=True)
    if not isinstance(override, bool):
        issues.add("override", "must be a boolean")
    if expected_version is not None and (
        isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1
    ):
        issues.add("expected_version", "must be a positive integer")
    issues.raise_if_any()
    item = get_task(account_id, project_id, task_id, consistent=True)
    version = c.check_expected(item, expected_version, "task")
    policy = get_work_settings(account_id, project_id)
    current = item.get("status", "backlog")
    blocked_by = deps.unsatisfied(account_id, project_id, task_id) if to in GATED_TARGETS else []
    evaluate_transition(item, to, policy, blocked_by, actor_type=actor_type, override=override)
    if to == "blocked" and not reason:
        raise validation_error([{"field": "reason", "issue": "required when blocking a task"}])
    used_override = bool(override and blocked_by and to in GATED_TARGETS)
    if used_override and not reason:
        raise validation_error([{"field": "reason", "issue": "required when overriding dependencies"}])
    at = now_iso()
    sets: dict[str, Any] = {"status": to, "status_changed_at": at, "updated_at": at, "updated_by": actor[:200]}
    removes: list[str] = []
    if to == "blocked":
        sets["blocked_reason"] = reason
    elif item.get("blocked_reason"):
        removes.append("blocked_reason")
    if to == "in_development" and not item.get("started_at"):
        sets["started_at"] = at
    if to == "completed" and item.get("started_at"):
        try:
            seconds = int((parse_iso(at) - parse_iso(str(item["started_at"]))).total_seconds())
            sets["actual_duration_seconds"] = max(0, seconds)
        except ValueError:
            pass
    after_state = {k: v for k, v in {**item, **sets}.items() if k not in removes}

    def plan() -> wip.Guard:
        return wip.plan_task(
            account_id,
            project_id,
            task_id,
            item,
            after_state,
            policy=policy,
            override=bool(override),
            actor_type=actor_type,
            reason=reason,
        )

    guard = _guarded(
        [_task_update_item(item["pk"], item["sk"], version, sets, removes or None)],
        plan,
        fallback=lambda: c.versioned_update(
            item["pk"], item["sk"], current_version=version, sets=sets, removes=removes or None, label="task"
        ),
    )
    write_history(
        account_id,
        project_id,
        task_id,
        {
            "type": "transition",
            "from": current,
            "to": to,
            "reason": reason,
            "override": used_override or bool(guard.overridden),
            "actor": actor,
            "actor_type": actor_type,
            "at": at,
        },
    )
    if used_override:
        keys = [str(t.get("key") or t.get("task_id")) for t in blocked_by[:20]]
        record_audit(
            account_id,
            actor,
            "work.task_dependency_override",
            "task",
            task_id,
            {
                "project_id": project_id,
                "key": item.get("key"),
                "from": current,
                "to": to,
                "reason": reason,
                "unsatisfied": keys,
            },
        )
    wip.record_task_override(account_id, project_id, item, guard, actor=actor, reason=reason, action=f"transition:{to}")
    record_activity(
        account_id,
        type="work.task_transitioned",
        title=f"Task {item.get('key')} moved from {current} to {to}",
        severity="success" if to in c.DONE_STATUSES else ("warning" if to in ("blocked", "qa_failed") else "info"),
        project_ids=[project_id],
        agent_id=item.get("assigned_agent_id"),
        actor=actor,
        details={
            "task_id": task_id,
            "key": item.get("key"),
            "from": current,
            "to": to,
            "actor_type": actor_type,
            "override": used_override,
            "wip_override": bool(guard.overridden),
        },
    )
    return public_task(get_task(account_id, project_id, task_id, consistent=True))


# ---------------------------------------------------------------- detail


def _requirement_summary(item: dict[str, Any]) -> dict[str, Any]:
    keys = ("requirement_id", "key", "title", "type", "priority", "status", "version")
    return {k: plain(item.get(k)) for k in keys}


def _milestone_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {k: item.get(k) for k in ("milestone_id", "key", "name", "status", "target_date")}


def task_detail(account_id: str, project_id: str, item: dict[str, Any]) -> dict[str, Any]:
    pk = work_partition(account_id, project_id)
    policy = get_work_settings(account_id, project_id)
    dependencies = deps.dependencies_of(account_id, project_id, item)
    blocked_by = [
        d["task"]
        for d in dependencies["prerequisites"]
        if d["type"] in c.GATING_DEPENDENCY_TYPES and not d["satisfied"]
    ]
    out = public_task(item)
    out["subtasks"] = [
        summary(t) for t in load_tasks(account_id, project_id) if t.get("parent_task_id") == item["task_id"]
    ]
    out["dependencies"] = dependencies
    out["blocked_by"] = blocked_by
    out["allowed_transitions"] = allowed_transitions(
        item, policy, blocked_by, account_id=account_id, project_id=project_id
    )
    requirements = []
    for rid in list(item.get("requirement_ids") or [])[:MAX_ID_LINKS]:
        req = c.get_item(pk, f"{REQ}{rid}")
        if req and req.get("account_id", account_id) == account_id:
            requirements.append(_requirement_summary(req))
    out["requirements"] = requirements
    milestone = c.get_item(pk, f"{MS}{item['milestone_id']}") if item.get("milestone_id") else None
    out["milestone"] = _milestone_summary(milestone) if milestone else None
    return out


# ---------------------------------------------------------------- list / filters


def _csv(params: dict[str, str], name: str, allowed: tuple[str, ...]) -> list[str]:
    values = [v.strip() for v in (params.get(name) or "").split(",") if v.strip()]
    for value in values:
        if value not in allowed:
            raise bad_request(f"Unknown {name} filter.", "invalid_filter")
    return values


def filter_tasks(items: list[dict[str, Any]], params: dict[str, str]) -> list[dict[str, Any]]:
    statuses = _csv(params, "status", c.TASK_STATUSES)
    types = _csv(params, "type", c.TASK_TYPES)
    priorities = _csv(params, "priority", c.TASK_PRIORITIES)
    if statuses:
        items = [t for t in items if t.get("status") in statuses]
    elif params.get("include_archived") not in ("true", "1"):
        items = [t for t in items if t.get("status") != "archived"]
    if types:
        items = [t for t in items if t.get("type") in types]
    if priorities:
        items = [t for t in items if t.get("priority") in priorities]
    for name in (
        "assigned_agent_id",
        "assigned_agent_group",
        "subsystem",
        "component",
        "milestone_id",
        "parent_task_id",
    ):
        if params.get(name):
            wanted = params[name][:200]
            items = [t for t in items if t.get(name) == wanted]
    if params.get("assigned_developer"):
        wanted = params["assigned_developer"].strip().lower()[:200]
        items = [t for t in items if str(t.get("assigned_developer") or "").lower() == wanted]
    if params.get("repository"):
        wanted = params["repository"].strip().lower()[:201]
        items = [t for t in items if str(t.get("repository") or "").lower() == wanted]
    if params.get("label"):
        wanted = params["label"][:50]
        items = [t for t in items if wanted in (t.get("labels") or [])]
    if params.get("requirement_id"):
        wanted = params["requirement_id"][:64]
        items = [t for t in items if wanted in (t.get("requirement_ids") or [])]
    if params.get("blocked") in ("true", "1"):
        items = [t for t in items if t.get("status") == "blocked"]
    elif params.get("blocked") in ("false", "0"):
        items = [t for t in items if t.get("status") != "blocked"]
    q = (params.get("q") or "").strip().lower()[:200]
    if q:
        items = [
            t
            for t in items
            if q in str(t.get("title") or "").lower()
            or q in str(t.get("description") or "").lower()
            or q == str(t.get("key") or "").lower()
            or q == str(plain(t.get("number")))
        ]
    return items


def sort_tasks(items: list[dict[str, Any]], sort: str | None) -> list[dict[str, Any]]:
    sort = sort or "-updated_at"
    desc = sort.startswith("-")
    name = sort[1:] if desc else sort
    if name not in SORT_KEYS:
        raise bad_request(
            "sort must be one of: " + ", ".join(SORT_KEYS) + " (prefix - for descending).", "invalid_sort"
        )
    items = sorted(items, key=lambda t: str(t.get("updated_at") or ""), reverse=True)
    if name == "priority":
        items.sort(key=lambda t: PRIORITY_RANK.get(t.get("priority"), 9), reverse=desc)
    elif name == "status":
        items.sort(key=lambda t: STATUS_RANK.get(t.get("status"), 99), reverse=desc)
    elif name == "number":
        items.sort(key=lambda t: int(t.get("number") or 0), reverse=desc)
    elif name == "due_date":
        dated = sorted((t for t in items if t.get("due_date")), key=lambda t: t["due_date"], reverse=desc)
        items = dated + [t for t in items if not t.get("due_date")]
    elif name in ("created_at", "updated_at"):
        items.sort(key=lambda t: str(t.get(name) or ""), reverse=desc)
    return items


def _page(items: list[dict[str, Any]], params: dict[str, str], *, truncated: bool = False):
    limit = parse_limit(params.get("limit"), default=25, maximum=100)
    offset = decode_offset_cursor(params.get("cursor"), c.MAX_ITEMS_LOADED)
    page = items[offset : offset + limit]
    nxt = offset + limit
    pagination = {
        "limit": limit,
        "next_cursor": encode_cursor("off", nxt) if nxt < len(items) else None,
        "total": len(items),
    }
    if truncated:
        pagination["truncated"] = True
    return [public_task(t) for t in page], pagination


def list_tasks(account_id: str, project_id: str, params: dict[str, str]):
    items = filter_tasks(load_tasks(account_id, project_id), params)
    return _page(sort_tasks(items, params.get("sort")), params)


def list_account_tasks(account_id: str, params: dict[str, str]):
    """Tasks across the account's projects (bounded); ``assigned_agent_id`` uses the agent index."""
    from projects.service import load_projects

    truncated = False
    agent = params.get("assigned_agent_id")
    project_id = params.get("project_id")
    if agent:
        if not AGENT_ID_RE.match(agent):
            raise bad_request("assigned_agent_id must be an agent id.", "invalid_filter")
        kwargs: dict[str, Any] = {
            "IndexName": "gsi1",
            "KeyConditionExpression": Key("gsi1pk").eq(task_agent_gsi(account_id, agent))
            & Key("gsi1sk").begins_with(f"{TASK}{project_id}#" if project_id else TASK),
        }
        items: list[dict[str, Any]] = []
        table = db.platform_table()
        while True:
            resp = table.query(**kwargs)
            items.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
            if len(items) >= c.MAX_ITEMS_LOADED:
                truncated = "LastEvaluatedKey" in resp or len(items) > c.MAX_ITEMS_LOADED
                items = items[: c.MAX_ITEMS_LOADED]
                break
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        if project_id:
            c.require_project(account_id, project_id)
        items = [i for i in items if str(i.get("sk", "")).startswith(TASK)]
    elif project_id:
        items = load_tasks(account_id, project_id)
    else:
        items = []
        for project in load_projects(account_id):
            if project.get("status") == "archived" and params.get("include_archived") not in ("true", "1"):
                continue
            items.extend(load_tasks(account_id, project["project_id"]))
            if len(items) >= c.MAX_ITEMS_LOADED:
                truncated = True
                items = items[: c.MAX_ITEMS_LOADED]
                break
    allowed = {"assigned_agent_id", "assigned_developer", "status", "project_id", "include_archived", "q", "priority"}
    scoped = {k: v for k, v in params.items() if k in allowed and k != "assigned_agent_id"}
    if agent:
        scoped["assigned_agent_id"] = agent  # defends against a stale index entry
    items = filter_tasks(items, scoped)
    return _page(sort_tasks(items, params.get("sort")), params, truncated=truncated)


# ---------------------------------------------------------------- history / comments


def list_history(account_id: str, project_id: str, task_id: str, params: dict[str, str]):
    item = get_task(account_id, project_id, task_id)
    limit = parse_limit(params.get("limit"), default=25, maximum=100)
    rows, nxt = c.query_page(
        item["pk"], f"{TASKHIST}{task_id}#", limit=limit, cursor=params.get("cursor"), kind="taskhist", forward=False
    )
    return [public_history(r) for r in rows], {"limit": limit, "next_cursor": nxt}


def list_comments(account_id: str, project_id: str, task_id: str, params: dict[str, str]):
    item = get_task(account_id, project_id, task_id)
    limit = parse_limit(params.get("limit"), default=25, maximum=100)
    rows, nxt = c.query_page(
        item["pk"], f"{TASKCMT}{task_id}#", limit=limit, cursor=params.get("cursor"), kind="taskcmt", forward=True
    )
    return [public_comment(r) for r in rows], {"limit": limit, "next_cursor": nxt}


def add_comment(account_id: str, project_id: str, task_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = c.body_object(payload)
    item = get_task(account_id, project_id, task_id)
    issues = c.Issues()
    for key in payload:
        if key not in ("body", "attachments"):
            issues.add(key, "unknown field")
    body = c.text(payload, "body", 10000, issues, required=True, multiline=True)
    attachments: list[dict[str, Any]] = []
    raw = payload.get("attachments")
    if raw is not None:
        if not isinstance(raw, list) or len(raw) > 10:
            issues.add("attachments", "must be a list of at most 10 attachments")
        else:
            for idx, att in enumerate(raw):
                field = f"attachments[{idx}]"
                if not isinstance(att, dict) or set(att) - {"name", "url", "evidence_id"}:
                    issues.add(field, "must be {name, url?, evidence_id?}")
                    continue
                local = c.Issues()
                name = c.text(att, "name", 200, local, required=True)
                link = c.url(att, "url", local)
                if link and not link.lower().startswith("https://"):
                    local.add("url", "must be an https URL")
                evidence_id = att.get("evidence_id")
                if evidence_id not in (None, "") and (
                    not _qa_id("evidence", evidence_id) or not _exists(account_id, project_id, "evidence", evidence_id)
                ):
                    local.add("evidence_id", "evidence not found in this project")
                for e in local:
                    issues.add(f"{field}.{e['field']}", e["issue"])
                if not local:
                    attachments.append({"name": name, "url": link, "evidence_id": evidence_id or None})
    issues.raise_if_any()
    cid = c.new_id("comment")
    at = now_iso()
    comment = {
        "pk": item["pk"],
        "sk": f"{TASKCMT}{task_id}#{ulid()}",
        "account_id": account_id,
        "project_id": project_id,
        "task_id": task_id,
        "comment_id": cid,
        "body": body,
        "attachments": attachments,
        "author": actor[:200],
        "created_at": at,
    }
    db.platform_table().put_item(Item=comment, ConditionExpression="attribute_not_exists(sk)")
    record_activity(
        account_id,
        type="work.task_commented",
        title=f"Comment on task {item.get('key')}",
        project_ids=[project_id],
        actor=actor,
        details={"task_id": task_id, "key": item.get("key"), "comment_id": cid},
    )
    return public_comment(comment)


# ---------------------------------------------------------------- duplicate / bulk


DUPLICATED_FIELDS = (
    "description",
    "type",
    "subsystem",
    "component",
    "priority",
    "severity",
    "repository",
    "target_branch",
    "requirement_ids",
    "parent_task_id",
    "labels",
    "estimate_hours",
    "milestone_id",
    "due_date",
    "metadata",
)


def duplicate_task(account_id: str, project_id: str, task_id: str, actor: str) -> dict[str, Any]:
    """Copy the task's content into a new backlog task (no history, links, assignment or external refs)."""
    item = plain(get_task(account_id, project_id, task_id, consistent=True))
    title = str(item.get("title") or "Task")
    suffix = " (copy)"
    payload: dict[str, Any] = {"title": title[: 200 - len(suffix)] + suffix}
    for name in DUPLICATED_FIELDS:
        if item.get(name) not in (None, "", [], {}):
            payload[name] = item[name]
    payload["acceptance_criteria"] = [{"text": cr.get("text")} for cr in item.get("acceptance_criteria") or []]
    return _create(account_id, project_id, payload, actor, note=f"Duplicated from {item.get('key')}")


def bulk(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    issues = c.Issues()
    ids = payload.get("task_ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_BULK:
        issues.add("task_ids", f"must be a list of 1-{MAX_BULK} task ids")
        ids = []
    elif not all(isinstance(i, str) for i in ids):
        issues.add("task_ids", "must contain task ids")
        ids = []
    ids = list(dict.fromkeys(ids))
    action = c.choice(payload, "action", BULK_ACTIONS, issues, required=True)
    allowed_keys = {
        "transition": {"to", "reason", "override"},
        "assign": {"assigned_developer", "assigned_agent_id", "assigned_agent_group"},
        "set_priority": {"priority"},
        "set_milestone": {"milestone_id"},
        "add_labels": {"labels"},
        "remove_labels": {"labels"},
        "archive": {"reason"},
    }.get(action or "", set())
    for key in payload:
        if key not in {"task_ids", "action"} | allowed_keys:
            issues.add(key, "unknown field for this action")
    issues.raise_if_any()
    fields = {k: payload[k] for k in allowed_keys if k in payload}
    if action == "transition" and fields.get("to") not in c.TASK_STATUSES:
        raise validation_error([{"field": "to", "issue": "must be a task status"}])
    if action in ("add_labels", "remove_labels"):
        labels = c.string_list(payload, "labels", issues, max_items=MAX_LABELS, max_length=50, pattern=c.LABEL_RE)
        if not labels:
            issues.add("labels", "required")
        issues.raise_if_any()
        fields["labels"] = labels
    if action == "set_priority" and "priority" not in fields:
        raise validation_error([{"field": "priority", "issue": "required"}])
    if action == "assign" and not fields:
        raise validation_error([{"field": "assigned_developer", "issue": "at least one assignment field is required"}])
    if action in ("assign", "set_priority", "set_milestone"):
        # Validate once so a bad value fails the whole request instead of every item.
        _validate(account_id, project_id, fields, creating=False, current=None, actor=actor, source="user")

    results: list[dict[str, Any]] = []
    for task_id in ids:
        try:
            _bulk_one(account_id, project_id, task_id, action, fields, actor)
            results.append({"task_id": task_id, "ok": True})
        except ApiError as exc:
            results.append({"task_id": task_id, "ok": False, "error": {"code": exc.code, "message": exc.message}})
    succeeded = sum(1 for r in results if r["ok"])
    record_activity(
        account_id,
        type="work.tasks_bulk_updated",
        title=f"Bulk {action}: {succeeded} of {len(results)} tasks updated",
        project_ids=[project_id],
        actor=actor,
        details={"action": action, "succeeded": succeeded, "failed": len(results) - succeeded},
    )
    return {"results": results, "succeeded": succeeded, "failed": len(results) - succeeded}


def _bulk_one(account_id: str, project_id: str, task_id: str, action: str, fields: dict, actor: str) -> None:
    if action in ("transition", "archive"):
        transition_task(
            account_id,
            project_id,
            task_id,
            "archived" if action == "archive" else fields["to"],
            actor,
            reason=fields.get("reason"),
            override=fields.get("override", False),
        )
        return
    if action in ("add_labels", "remove_labels"):
        item = get_task(account_id, project_id, task_id, consistent=True)
        labels = list(item.get("labels") or [])
        if action == "add_labels":
            labels += [lb for lb in fields["labels"] if lb not in labels]
        else:
            labels = [lb for lb in labels if lb not in fields["labels"]]
        if len(labels) > MAX_LABELS:
            raise validation_error([{"field": "labels", "issue": f"a task can have at most {MAX_LABELS} labels"}])
        update_task(
            account_id, project_id, task_id, {"labels": labels, "expected_version": int(item.get("version", 1))}, actor
        )
        return
    update_task(account_id, project_id, task_id, dict(fields), actor)


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_tasks(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def account_list_route(ctx):
    items, pagination = list_account_tasks(ctx.account_id, ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_route(ctx):
    ctx.require_active()
    return ok(create_task(ctx.account_id, ctx.path("projectId"), ctx.json_body(BODY_LIMIT), ctx.actor), 201)


def get_route(ctx):
    item = get_task(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"))
    return ok(task_detail(ctx.account_id, ctx.path("projectId"), item))


def patch_route(ctx):
    ctx.require_active()
    item = update_task(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.json_body(BODY_LIMIT), ctx.actor)
    return ok(task_detail(ctx.account_id, ctx.path("projectId"), item))


def transition_route(ctx):
    ctx.require_active()
    body = c.body_object(ctx.json_body())
    unknown = set(body) - {"to", "reason", "override", "expected_version"}
    if unknown:
        raise validation_error([{"field": sorted(unknown)[0], "issue": "unknown field"}])
    transition_task(
        ctx.account_id,
        ctx.path("projectId"),
        ctx.path("taskId"),
        body.get("to"),
        ctx.actor,
        actor_type="user",
        reason=body.get("reason"),
        override=body.get("override", False),
        expected_version=body.get("expected_version"),
    )
    item = get_task(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), consistent=True)
    return ok(task_detail(ctx.account_id, ctx.path("projectId"), item))


def duplicate_route(ctx):
    ctx.require_active()
    return ok(duplicate_task(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.actor), 201)


def history_route(ctx):
    items, pagination = list_history(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def comments_route(ctx):
    items, pagination = list_comments(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def add_comment_route(ctx):
    ctx.require_active()
    return ok(add_comment(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.json_body(), ctx.actor), 201)


def bulk_route(ctx):
    ctx.require_active()
    return ok(bulk(ctx.account_id, ctx.path("projectId"), ctx.json_body(BODY_LIMIT), ctx.actor))


ROUTES: dict = {
    "GET /v1/projects/{projectId}/tasks": list_route,
    "POST /v1/projects/{projectId}/tasks": create_route,
    "POST /v1/projects/{projectId}/tasks/bulk": bulk_route,
    "GET /v1/projects/{projectId}/tasks/{taskId}": get_route,
    "PATCH /v1/projects/{projectId}/tasks/{taskId}": patch_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/transition": transition_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/duplicate": duplicate_route,
    "GET /v1/projects/{projectId}/tasks/{taskId}/history": history_route,
    "GET /v1/projects/{projectId}/tasks/{taskId}/comments": comments_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/comments": add_comment_route,
    "GET /v1/tasks": account_list_route,
}

__all__ = [
    "ROUTES",
    "create_task",
    "get_task",
    "load_tasks",
    "public_task",
    "summary",
    "task_detail",
    "transition_task",
    "update_links",
    "update_task",
    "write_history",
]
