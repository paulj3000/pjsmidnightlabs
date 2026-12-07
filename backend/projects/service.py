"""Project Manager (v0.2).

A project groups repositories and agents for one product. Status is managed
explicitly by users (never inferred from agent messages or builds).

Storage (``pml-platform``): ``ACCT#<a>`` / ``PROJECT#<id>`` plus a
``PROJNAME#<lower(name)>`` guard item that makes names unique per account.
Repository and agent associations are DynamoDB string sets on the project
(``repository_ids`` / ``agent_ids``), updated atomically with ADD/DELETE.
Updates are versioned (``version``) and accept ``expected_version`` for
optimistic concurrency.
"""

from __future__ import annotations

import re
from typing import Any

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from shared import db
from shared.config import get_settings
from shared.errors import bad_request, conflict, not_found, validation_error
from shared.ids import AGENT_ID_RE, ulid
from shared.pagination import decode_offset_cursor, encode_cursor
from shared.platform_keys import acct
from shared.timeutil import now_iso
from shared.validation import BRANCH_RE, METADATA_KEY_RE, PROJECT_ID_RE, _has_disallowed_control

PROJECT_STATUSES = (
    "planning",
    "active_development",
    "testing",
    "ready_for_release",
    "production",
    "on_hold",
    "archived",
)
STATUS_LABELS = {
    "planning": "Planning",
    "active_development": "Active Development",
    "testing": "Testing",
    "ready_for_release": "Ready for Release",
    "production": "Production",
    "on_hold": "On Hold",
    "archived": "Archived",
}
INACTIVE_STATUSES = frozenset({"on_hold", "archived"})
MAX_REPOS_PER_PROJECT = 50
MAX_AGENTS_PER_PROJECT = 200
MAX_PROJECTS_LOADED = 2000
URL_RE = re.compile(r"^https?://[^\s/$.?#][^\s]*$", re.IGNORECASE)
SETTINGS_RULES = {
    "heartbeat_warning_minutes": (1, 1440),
    "heartbeat_offline_minutes": (1, 10080),
    "branch_inactive_days": (1, 365),
    "review_waiting_hours": (1, 720),
}
DEFAULT_PROJECT_SETTINGS = {
    "heartbeat_warning_minutes": 5,
    "heartbeat_offline_minutes": 15,
    "branch_inactive_days": 7,
    "review_waiting_hours": 24,
}
UPDATABLE = {
    "name",
    "description",
    "status",
    "owner",
    "default_development_branch",
    "default_production_branch",
    "website_url",
    "development_url",
    "production_url",
    "metadata",
    "settings",
}
_ser = TypeSerializer()


def new_project_id() -> str:
    return "prj_" + ulid().lower()


def _sk(project_id: str) -> str:
    return f"PROJECT#{project_id}"


def _name_sk(name: str) -> str:
    return f"PROJNAME#{name.lower()}"


# ---------------------------------------------------------------- validation


def _text(payload, name, limit, issues, *, required=False, multiline=False):
    value = payload.get(name)
    if value is None or (value == "" and not required):
        if required:
            issues.append({"field": name, "issue": "required"})
        return None
    if not isinstance(value, str) or (required and not value.strip()):
        issues.append({"field": name, "issue": "must be a non-empty string" if required else "must be a string"})
        return None
    text = value.strip()
    if len(text) > limit:
        issues.append({"field": name, "issue": f"must be at most {limit} characters"})
        return None
    if _has_disallowed_control(text, allow_newlines=multiline):
        issues.append({"field": name, "issue": "must not contain control characters"})
        return None
    return text


def _url(payload, name, issues):
    value = payload.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 2048 or not URL_RE.match(value.strip()):
        issues.append({"field": name, "issue": "must be an http(s) URL"})
        return None
    return value.strip()


def _branch(payload, name, issues):
    value = payload.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not BRANCH_RE.match(value.strip()):
        issues.append({"field": name, "issue": "must be a valid branch name"})
        return None
    return value.strip()


def _metadata(value, issues) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.append({"field": "metadata", "issue": "must be an object of key/value pairs"})
        return None
    if len(value) > 50:
        issues.append({"field": "metadata", "issue": "must have at most 50 keys"})
        return None
    out: dict[str, str] = {}
    for key, val in value.items():
        if not isinstance(key, str) or not METADATA_KEY_RE.match(key):
            issues.append({"field": f"metadata.{str(key)[:32]}", "issue": "keys must be 1-64 of A-Z a-z 0-9 _ . -"})
            return None
        if isinstance(val, bool) or not isinstance(val, str | int | float) or len(str(val)) > 500:
            issues.append({"field": f"metadata.{key}", "issue": "values must be strings or numbers (max 500 chars)"})
            return None
        out[key] = str(val)
    return out


def _settings(value, issues) -> dict[str, int] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.append({"field": "settings", "issue": "must be an object"})
        return None
    out: dict[str, int] = {}
    for key, val in value.items():
        rule = SETTINGS_RULES.get(key)
        if rule is None:
            issues.append({"field": f"settings.{str(key)[:32]}", "issue": "unknown setting"})
            continue
        lo, hi = rule
        if not isinstance(val, int) or isinstance(val, bool) or not lo <= val <= hi:
            issues.append({"field": f"settings.{key}", "issue": f"must be an integer {lo}-{hi}"})
            continue
        out[key] = val
    merged = {**DEFAULT_PROJECT_SETTINGS, **out}
    if merged["heartbeat_offline_minutes"] < merged["heartbeat_warning_minutes"]:
        issues.append({"field": "settings.heartbeat_offline_minutes", "issue": "must be >= heartbeat_warning_minutes"})
    return out


def _validate(payload: Any, *, creating: bool) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    issues: list[dict[str, str]] = []
    allowed = UPDATABLE | ({"expected_version"} if not creating else set())
    for field in sorted(set(payload) - allowed):
        issues.append({"field": field[:64], "issue": "unknown or read-only field"})
    out: dict[str, Any] = {}
    if creating or "name" in payload:
        out["name"] = _text(payload, "name", 100, issues, required=True)
    for name, limit, multiline in (("description", 5000, True), ("owner", 200, False)):
        if name in payload:
            out[name] = _text(payload, name, limit, issues, multiline=multiline)
    if "status" in payload or creating:
        status = payload.get("status", "planning")
        if status not in PROJECT_STATUSES:
            issues.append({"field": "status", "issue": f"must be one of: {', '.join(PROJECT_STATUSES)}"})
        out["status"] = status
    for name in ("default_development_branch", "default_production_branch"):
        if name in payload:
            out[name] = _branch(payload, name, issues)
    for name in ("website_url", "development_url", "production_url"):
        if name in payload:
            out[name] = _url(payload, name, issues)
    if "metadata" in payload:
        out["metadata"] = _metadata(payload["metadata"], issues) or {}
    if "settings" in payload:
        out["settings"] = _settings(payload["settings"], issues) or {}
    if "expected_version" in payload:
        v = payload["expected_version"]
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            issues.append({"field": "expected_version", "issue": "must be a positive integer"})
        out["expected_version"] = v
    if issues:
        raise validation_error(issues)
    return out


# ---------------------------------------------------------------- read models


def public_project(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_id": item["project_id"],
        "account_id": item["account_id"],
        "name": item.get("name"),
        "description": item.get("description"),
        "status": item.get("status", "planning"),
        "owner": item.get("owner"),
        "default_development_branch": item.get("default_development_branch"),
        "default_production_branch": item.get("default_production_branch"),
        "website_url": item.get("website_url"),
        "development_url": item.get("development_url"),
        "production_url": item.get("production_url"),
        "metadata": dict(item.get("metadata") or {}),
        "settings": {**DEFAULT_PROJECT_SETTINGS, **{k: int(v) for k, v in (item.get("settings") or {}).items()}},
        "repository_ids": sorted(str(r) for r in (item.get("repository_ids") or [])),
        "agent_ids": sorted(item.get("agent_ids") or []),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
        "archived_at": item.get("archived_at"),
        "created_by": item.get("created_by"),
        "version": int(item.get("version", 1)),
    }


def load_projects(account_id: str) -> list[dict[str, Any]]:
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(acct(account_id)) & Key("sk").begins_with("PROJECT#")
    }
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
        if "LastEvaluatedKey" not in resp or len(items) >= MAX_PROJECTS_LOADED:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return [public_project(i) for i in items]


def _get_item(account_id: str, project_id: str, consistent: bool = False) -> dict[str, Any]:
    if not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id):
        raise not_found("Project not found.")
    item = (
        db.platform_table()
        .get_item(Key={"pk": acct(account_id), "sk": _sk(project_id)}, ConsistentRead=consistent)
        .get("Item")
    )
    if not item or item.get("account_id") != account_id:
        raise not_found("Project not found.")
    return item


def get_project(account_id: str, project_id: str) -> dict[str, Any]:
    return public_project(_get_item(account_id, project_id))


def project_exists(account_id: str, project_id: str) -> bool:
    try:
        _get_item(account_id, project_id)
        return True
    except Exception:
        return False


SORTS = {
    "name": lambda p: (p.get("name") or "").lower(),
    "updated": lambda p: p.get("updated_at") or "",
    "created": lambda p: p.get("created_at") or "",
    "status": lambda p: PROJECT_STATUSES.index(p.get("status", "planning")),
}


def list_projects(account_id: str, params: dict[str, str], limit: int) -> tuple[list, dict]:
    projects = load_projects(account_id)
    statuses = [s for s in (params.get("status") or "").split(",") if s]
    for s in statuses:
        if s not in PROJECT_STATUSES:
            raise bad_request(f"status must be one of: {', '.join(PROJECT_STATUSES)}.", "invalid_status")
    if statuses:
        projects = [p for p in projects if p["status"] in statuses]
    elif params.get("include_archived") not in ("1", "true"):
        projects = [p for p in projects if p["status"] != "archived"]
    q = (params.get("q") or "").strip().lower()[:200]
    if q:
        projects = [
            p for p in projects if q in (p.get("name") or "").lower() or q in (p.get("description") or "").lower()
        ]
    if params.get("repo_id"):
        projects = [p for p in projects if params["repo_id"] in p["repository_ids"]]
    if params.get("agent_id"):
        projects = [p for p in projects if params["agent_id"] in p["agent_ids"]]
    sort = params.get("sort") or "updated"
    if sort not in SORTS:
        raise bad_request(f"sort must be one of: {', '.join(SORTS)}.", "invalid_sort")
    order = params.get("order") or ("asc" if sort in ("name", "status") else "desc")
    if order not in ("asc", "desc"):
        raise bad_request("order must be 'asc' or 'desc'.", "invalid_order")
    projects.sort(key=SORTS[sort], reverse=order == "desc")
    total = len(projects)
    offset = decode_offset_cursor(params.get("cursor"), MAX_PROJECTS_LOADED)
    page = projects[offset : offset + limit]
    nxt = offset + limit
    return page, {"limit": limit, "total": total, "next_cursor": encode_cursor("off", nxt) if nxt < total else None}


# ---------------------------------------------------------------- writes


def _attr(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in item.items() if v is not None and v != {} and v != ""}


def create_project(account_id: str, payload: Any, actor: str, owner_default: str | None = None) -> dict[str, Any]:
    fields = _validate(payload, creating=True)
    settings = get_settings()
    project_id = new_project_id()
    at = now_iso()
    item = {
        "pk": acct(account_id),
        "sk": _sk(project_id),
        "item_type": "project",
        "project_id": project_id,
        "account_id": account_id,
        "name": fields["name"],
        "name_lc": fields["name"].lower(),
        "status": fields["status"],
        "owner": fields.get("owner") or owner_default,
        "created_at": at,
        "updated_at": at,
        "created_by": actor,
        "version": 1,
    }
    for key in (
        "description",
        "default_development_branch",
        "default_production_branch",
        "website_url",
        "development_url",
        "production_url",
        "metadata",
        "settings",
    ):
        if fields.get(key) not in (None, {}, ""):
            item[key] = fields[key]
    if item["status"] == "archived":
        item["archived_at"] = at
    tx = [
        {
            "Put": {
                "TableName": settings.platform_table,
                "Item": _attr(item),
                "ConditionExpression": "attribute_not_exists(pk)",
            }
        },
        {
            "Put": {
                "TableName": settings.platform_table,
                "Item": _attr(
                    {
                        "pk": acct(account_id),
                        "sk": _name_sk(fields["name"]),
                        "account_id": account_id,
                        "project_id": project_id,
                        "item_type": "project_name",
                    }
                ),
                "ConditionExpression": "attribute_not_exists(pk)",
            }
        },
        {
            "Update": {
                "TableName": settings.accounts_table,
                "Key": {"pk": {"S": f"ACCOUNT#{account_id}"}},
                "UpdateExpression": "ADD project_count :one",
                "ConditionExpression": "attribute_exists(pk) AND "
                "(attribute_not_exists(project_count) OR project_count < :max)",
                "ExpressionAttributeValues": {":one": {"N": "1"}, ":max": {"N": str(settings.default_max_projects)}},
            }
        },
    ]
    try:
        db.dynamodb_client().transact_write_items(TransactItems=tx)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        from processor.store import _cancellation_codes

        codes = _cancellation_codes(exc)
        if len(codes) > 1 and codes[1] == "ConditionalCheckFailed":
            raise conflict("A project with this name already exists.", "duplicate_name") from exc
        if len(codes) > 2 and codes[2] == "ConditionalCheckFailed":
            raise conflict(f"Project limit reached ({settings.default_max_projects}).", "project_limit") from exc
        raise conflict("The project could not be created. Try again.", "create_conflict") from exc
    record_audit(account_id, actor, "project.created", "project", project_id, {"name": item["name"]})
    record_activity(
        account_id,
        type="project.created",
        title=f"Project {item['name']} created",
        project_ids=[project_id],
        actor=actor,
        details={"status": item["status"]},
    )
    return public_project(item)


def update_project(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    fields = _validate(payload, creating=False)
    current = _get_item(account_id, project_id, consistent=True)
    version = int(current.get("version", 1))
    expected = fields.pop("expected_version", None)
    if expected is not None and expected != version:
        raise conflict("The project was changed by someone else. Reload and try again.", "version_conflict")
    if not fields:
        return public_project(current)
    settings = get_settings()
    at = now_iso()
    sets = ["updated_at = :at", "version = :next"]
    removes: list[str] = []
    values: dict[str, Any] = {":at": at, ":next": version + 1, ":v": version, ":acct": account_id}
    names: dict[str, str] = {}
    for idx, (key, value) in enumerate(fields.items()):
        names[f"#f{idx}"] = key
        if value is None or value == "" or value == {}:
            if key == "name":
                continue
            removes.append(f"#f{idx}")
        else:
            sets.append(f"#f{idx} = :f{idx}")
            values[f":f{idx}"] = value
    if "name" in fields:
        sets.append("name_lc = :name_lc")
        values[":name_lc"] = fields["name"].lower()
    new_status = fields.get("status")
    if new_status == "archived" and current.get("status") != "archived":
        sets.append("archived_at = :at")
    elif new_status and new_status != "archived" and current.get("archived_at"):
        removes.append("archived_at")
    expression = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    update = {
        "TableName": settings.platform_table,
        "Key": {"pk": {"S": acct(account_id)}, "sk": {"S": _sk(project_id)}},
        "UpdateExpression": expression,
        "ConditionExpression": "account_id = :acct AND version = :v",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": {k: _ser.serialize(v) for k, v in values.items()},
    }
    tx: list[dict[str, Any]] = [{"Update": update}]
    renamed = "name" in fields and fields["name"].lower() != (current.get("name") or "").lower()
    if renamed:
        tx.append(
            {
                "Put": {
                    "TableName": settings.platform_table,
                    "Item": _attr(
                        {
                            "pk": acct(account_id),
                            "sk": _name_sk(fields["name"]),
                            "account_id": account_id,
                            "project_id": project_id,
                            "item_type": "project_name",
                        }
                    ),
                    "ConditionExpression": "attribute_not_exists(pk)",
                }
            }
        )
        tx.append(
            {
                "Delete": {
                    "TableName": settings.platform_table,
                    "Key": {"pk": {"S": acct(account_id)}, "sk": {"S": _name_sk(current["name"])}},
                }
            }
        )
    try:
        db.dynamodb_client().transact_write_items(TransactItems=tx)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        from processor.store import _cancellation_codes

        codes = _cancellation_codes(exc)
        if len(codes) > 1 and codes[1] == "ConditionalCheckFailed":
            raise conflict("A project with this name already exists.", "duplicate_name") from exc
        raise conflict("The project was changed by someone else. Reload and try again.", "version_conflict") from exc
    updated = _get_item(account_id, project_id, consistent=True)
    changed = sorted(fields)
    record_audit(account_id, actor, "project.updated", "project", project_id, {"fields": changed})
    if new_status and new_status != current.get("status"):
        record_activity(
            account_id,
            type="project.archived" if new_status == "archived" else "project.status_changed",
            title=f"{updated['name']}: {STATUS_LABELS[current.get('status', 'planning')]} → "
            f"{STATUS_LABELS[new_status]}",
            project_ids=[project_id],
            actor=actor,
            severity="info",
            details={"from": current.get("status"), "to": new_status},
        )
    others = [f for f in changed if f != "status"]
    if others:
        record_activity(
            account_id,
            type="project.updated",
            title=f"Project {updated['name']} updated",
            summary="Changed: " + ", ".join(others),
            project_ids=[project_id],
            actor=actor,
            severity="debug",
        )
    return public_project(updated)


def archive_project(account_id: str, project_id: str, actor: str) -> dict[str, Any]:
    return update_project(account_id, project_id, {"status": "archived"}, actor)


def _set_op(account_id: str, project_id: str, op: str, attr: str, value: str, limit: int) -> dict[str, Any]:
    table = db.platform_table()
    key = {"pk": acct(account_id), "sk": _sk(project_id)}
    condition = "account_id = :acct"
    values: dict[str, Any] = {":v": {value}, ":acct": account_id, ":at": now_iso()}
    if op == "ADD":
        condition += f" AND (attribute_not_exists({attr}) OR size({attr}) < :limit OR contains({attr}, :one))"
        values[":limit"] = limit
        values[":one"] = value
    try:
        resp = table.update_item(
            Key=key,
            UpdateExpression=f"{op} {attr} :v SET updated_at = :at",
            ConditionExpression=condition,
            ExpressionAttributeValues=values,
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                f"A project can have at most {limit} linked items of this type.", "association_limit"
            ) from exc
        raise
    return public_project(resp["Attributes"])


def link_repository(account_id: str, project_id: str, repo_id: str, actor: str) -> dict[str, Any]:
    from github.service import get_repository_item

    project = _get_item(account_id, project_id)
    repo = get_repository_item(account_id, repo_id)
    if not repo.get("tracked") or repo.get("access") == "revoked":
        raise conflict("Only connected, tracked repositories can be linked.", "repository_not_tracked")
    result = _set_op(account_id, project_id, "ADD", "repository_ids", str(repo["repo_id"]), MAX_REPOS_PER_PROJECT)
    record_audit(
        account_id, actor, "project.repository_linked", "project", project_id, {"repo_id": str(repo["repo_id"])}
    )
    record_activity(
        account_id,
        type="project.repository_linked",
        title=f"{repo.get('full_name')} linked to {project['name']}",
        project_ids=[project_id],
        repo_id=repo["repo_id"],
        repo_name=repo.get("full_name"),
        actor=actor,
    )
    return result


def unlink_repository(account_id: str, project_id: str, repo_id: str, actor: str) -> dict[str, Any]:
    project = _get_item(account_id, project_id)
    if str(repo_id) not in {str(r) for r in project.get("repository_ids") or []}:
        raise not_found("Repository is not linked to this project.")
    result = _set_op(account_id, project_id, "DELETE", "repository_ids", str(repo_id), MAX_REPOS_PER_PROJECT)
    record_audit(account_id, actor, "project.repository_unlinked", "project", project_id, {"repo_id": str(repo_id)})
    record_activity(
        account_id,
        type="project.repository_unlinked",
        title=f"Repository unlinked from {project['name']}",
        project_ids=[project_id],
        repo_id=repo_id,
        actor=actor,
        severity="debug",
    )
    return result


def link_agent(account_id: str, project_id: str, agent_id: str, actor: str | None) -> dict[str, Any]:
    project = _get_item(account_id, project_id)
    if not AGENT_ID_RE.match(agent_id or ""):
        raise not_found("Agent not found.")
    agent = db.agents_table().get_item(Key={"account_id": account_id, "agent_id": agent_id}).get("Item")
    if not agent:
        raise not_found("Agent not found.")
    result = _set_op(account_id, project_id, "ADD", "agent_ids", agent_id, MAX_AGENTS_PER_PROJECT)
    if actor:
        record_audit(account_id, actor, "project.agent_linked", "project", project_id, {"agent_id": agent_id})
    record_activity(
        account_id,
        type="project.agent_linked",
        title=f"{agent.get('agent_name')} assigned to {project['name']}",
        project_ids=[project_id],
        agent_id=agent_id,
        agent_name=agent.get("agent_name"),
        actor=actor,
        dedupe_key=None if actor else f"agent-link:{project_id}:{agent_id}",
    )
    return result


def unlink_agent(account_id: str, project_id: str, agent_id: str, actor: str) -> dict[str, Any]:
    project = _get_item(account_id, project_id)
    if agent_id not in (project.get("agent_ids") or set()):
        raise not_found("Agent is not linked to this project.")
    result = _set_op(account_id, project_id, "DELETE", "agent_ids", agent_id, MAX_AGENTS_PER_PROJECT)
    record_audit(account_id, actor, "project.agent_unlinked", "project", project_id, {"agent_id": agent_id})
    return result


def auto_link_agent(account_id: str, project_id: str, agent_id: str) -> bool:
    """Associate an agent that explicitly reported ``project_id`` (idempotent; ignores unknown projects)."""
    try:
        db.platform_table().update_item(
            Key={"pk": acct(account_id), "sk": _sk(project_id)},
            UpdateExpression="ADD agent_ids :v",
            ConditionExpression="account_id = :acct AND (attribute_not_exists(agent_ids) OR "
            "(size(agent_ids) < :limit AND NOT contains(agent_ids, :one)))",
            ExpressionAttributeValues={
                ":v": {agent_id},
                ":acct": account_id,
                ":limit": MAX_AGENTS_PER_PROJECT,
                ":one": agent_id,
            },
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
