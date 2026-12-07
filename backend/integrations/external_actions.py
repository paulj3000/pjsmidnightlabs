"""Authorized writes to external systems (contract §10): ``POST .../external-actions``.

External writes are **disabled by default**. An action runs only when all hold:

1. the connection is active and ``write_enabled`` (a user turned it on, audited);
2. the action's capability is in the connection's ``write_permissions`` (user-granted, audited);
3. the provider *discovered* that capability for the stored credentials.

Otherwise ``403 external_write_disabled``. Moving a card into a ``completion_lists`` list
additionally requires the task to be ``verified``/``completed`` (a user-only status) and the
binding's ``status_sync_policy`` to be ``export_verified_only``. There is no delete, archive
or close action. Our own writes store the resulting value hashes in the item's
synchronization ``base`` so the webhook echo of the write is ignored (loop prevention).
"""

from __future__ import annotations

from typing import Any

from activity.service import record_activity, record_audit
from qa import common as qa_common
from qa.common import Issues, body_object, integer, text
from qa.keys import DEFECT, qa_partition
from shared import db
from shared.errors import conflict, forbidden, not_found
from shared.responses import ok
from shared.timeutil import now_iso
from work.common import DONE_STATUSES, REPO_FULL_NAME_RE

from . import store, sync, taskbridge
from .common import EXTERNAL_ID_RE, check_id
from .keys import XTASK, integ_partition, xres_sk, xtask_sk
from .providers.base import CAP_COMMENT, CAP_CREATE_ITEM, CAP_MOVE_ITEM, CAP_UPDATE_ITEM, ExternalItem

ACTION_CAPABILITY = {
    "create_card": CAP_CREATE_ITEM,
    "update_card": CAP_UPDATE_ITEM,
    "move_card": CAP_MOVE_ITEM,
    "comment": CAP_COMMENT,
    "link_pull_request": CAP_COMMENT,
    "qa_comment": CAP_COMMENT,
}
ACTIONS = tuple(ACTION_CAPABILITY)
INPUT_FIELDS = {
    "connection_id",
    "action",
    "binding_id",
    "list_id",
    "body",
    "repository",
    "number",
    "execution_id",
    "note",
}
DEFECT_DONE_STATUSES = frozenset({"verified", "closed"})


def write_allowed(connection: dict[str, Any], action: str) -> bool:
    capability = ACTION_CAPABILITY.get(action)
    return bool(
        capability
        and connection.get("status") == "active"
        and connection.get("write_enabled") is True
        and capability in (connection.get("write_permissions") or [])
        and capability in (connection.get("capabilities") or [])
    )


def _require_write(connection: dict[str, Any], action: str) -> None:
    if not write_allowed(connection, action):
        raise forbidden(
            "External writes are not enabled for this action on this integration.", "external_write_disabled"
        )


def _validate(payload: Any) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in INPUT_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    action = payload.get("action")
    if action not in ACTIONS:
        issues.add("action", "must be one of: " + ", ".join(ACTIONS))
    out: dict[str, Any] = {"action": action, "connection_id": payload.get("connection_id")}
    for name in ("binding_id", "list_id"):
        value = payload.get(name)
        if value is not None and (not isinstance(value, str) or not EXTERNAL_ID_RE.match(value)):
            issues.add(name, "has an invalid format")
        out[name] = value
    out["body"] = text(payload, "body", 4000, issues, required=action == "comment", multiline=True)
    out["note"] = text(payload, "note", 4000, issues, multiline=True)
    out["execution_id"] = text(payload, "execution_id", 100, issues)
    if action == "link_pull_request":
        repo = payload.get("repository")
        if not isinstance(repo, str) or not REPO_FULL_NAME_RE.match(repo):
            issues.add("repository", "must be owner/name")
        out["repository"] = repo
        out["number"] = integer(payload, "number", issues, minimum=1, maximum=10**9)
        if out["number"] is None:
            issues.add("number", "required")
    if action == "qa_comment" and not (out["note"] or out["execution_id"]):
        issues.add("note", "note or execution_id is required")
    if action == "move_card" and not out["list_id"]:
        issues.add("list_id", "required")
    if action == "create_card" and not out["binding_id"]:
        issues.add("binding_id", "required")
    issues.raise_if_any()
    return out


# ---------------------------------------------------------------- targets


class Target:
    """The Midnight Labs object an action is about: a task or a QA defect."""

    def __init__(self, account_id: str, project_id: str, kind: str, item: dict[str, Any]) -> None:
        self.account_id = account_id
        self.project_id = project_id
        self.kind = kind
        self.item = item

    @property
    def id(self) -> str:
        return self.item["task_id"] if self.kind == "task" else self.item["defect_id"]

    @property
    def key(self) -> str:
        return str(self.item.get("key") or self.id)

    @property
    def done(self) -> bool:
        status = self.item.get("status")
        return status in DONE_STATUSES if self.kind == "task" else status in DEFECT_DONE_STATUSES

    def card_fields(self) -> dict[str, Any]:
        title = str(self.item.get("title") or "")
        if self.kind == "defect":
            parts = [str(self.item.get("description") or "")]
            for label, name in (
                ("Steps to reproduce", "reproduction_steps"),
                ("Expected", "expected_behavior"),
                ("Actual", "actual_behavior"),
            ):
                if self.item.get(name):
                    parts.append(f"{label}:\n{self.item[name]}")
            parts.append(f"Midnight Labs defect {self.key} (severity: {self.item.get('severity') or 'n/a'})")
            return {"title": f"{self.key}: {title}"[:300], "description": "\n\n".join(p for p in parts if p)}
        return {
            "title": title,
            "description": str(self.item.get("description") or ""),
            "due_date": sync._due(self.item.get("due_date")),
        }


def _task_target(account_id: str, project_id: str, task_id: str) -> Target:
    qa_common.require_project(account_id, project_id)
    task = taskbridge.get_task(account_id, project_id, task_id)
    if task is None:
        raise not_found("Task not found.")
    return Target(account_id, project_id, "task", task)


def _defect_target(account_id: str, project_id: str, defect_id: str) -> Target:
    pk = qa_common.project_pk(account_id, project_id)
    qa_common.check_id("defect", defect_id, "Defect")
    item = qa_common.get_item(pk, f"{DEFECT}{defect_id}", consistent=True)
    if not item or item.get("account_id", account_id) != account_id:
        raise not_found("Defect not found.")
    return Target(account_id, project_id, "defect", item)


def _links(target: Target, connection_id: str) -> list[dict[str, Any]]:
    prefix = f"{XTASK}{target.project_id}#{target.id}#{connection_id}#"
    return store.load_prefix(target.account_id, prefix, maximum=20)


def _linked_xres(target: Target, connection_id: str) -> dict[str, Any]:
    links = _links(target, connection_id)
    if not links:
        raise conflict("This item is not linked to an external card on this integration.", "not_linked")
    link = links[0]
    xres = store.get_xres(
        target.account_id, connection_id, link.get("kind") or "card", link["external_id"], consistent=True
    )
    if not xres:
        raise conflict("This item is not linked to an external card on this integration.", "not_linked")
    return xres


def _binding(account_id: str, connection_id: str, binding_id: str | None) -> dict[str, Any]:
    if not binding_id:
        raise conflict("The external card has no binding.", "not_linked")
    return store.get_binding(account_id, connection_id, binding_id, consistent=True)


# ---------------------------------------------------------------- operations


def _remember(
    account_id: str,
    connection: dict[str, Any],
    binding: dict[str, Any],
    target: Target,
    item: ExternalItem,
    base_updates: dict[str, str],
    actor: str,
    xres: dict[str, Any] | None,
) -> None:
    """Persist the synchronization state after our own write (loop prevention + provenance)."""
    base = dict((xres or {}).get("base") or {})
    base.update(base_updates)
    record = {
        **(xres or {}),
        "pk": integ_partition(account_id),
        "sk": xres_sk(connection["connection_id"], item.kind, item.external_id),
        "account_id": account_id,
        "connection_id": connection["connection_id"],
        "provider": connection.get("provider"),
        "binding_id": binding["binding_id"],
        "project_id": target.project_id,
        "target_type": target.kind,
        "kind": item.kind,
        "external_id": item.external_id,
        "container_id": item.container_id or binding["container_id"],
        "url": item.url or (xres or {}).get("url"),
        "state": "linked",
        "base": base,
        "external_marker": item.updated_at or (xres or {}).get("external_marker"),
        "sync_version": int((xres or {}).get("sync_version", 0)) + 1,
        "provenance": {"op": "export", "by": actor, "at": now_iso(), "event_id": None},
        "last_synced_at": now_iso(),
    }
    if target.kind == "task":
        record["task_id"] = target.id
        record["task_key"] = target.item.get("key")
    else:
        record["defect_id"] = target.id
    record.setdefault("created_at", now_iso())
    store.table().put_item(Item={k: v for k, v in record.items() if v is not None})


def _link(account_id: str, connection: dict, binding: dict, target: Target, item: ExternalItem) -> None:
    store.table().put_item(
        Item={
            "pk": integ_partition(account_id),
            "sk": xtask_sk(target.project_id, target.id, connection["connection_id"], item.external_id),
            "account_id": account_id,
            "project_id": target.project_id,
            "task_id": target.id,
            "target_type": target.kind,
            "connection_id": connection["connection_id"],
            "provider": connection.get("provider"),
            "binding_id": binding["binding_id"],
            "kind": item.kind,
            "external_id": item.external_id,
            "url": item.url,
        }
    )
    ref = sync.external_ref(connection, item, "linked")
    if target.kind == "task":
        taskbridge.add_external_ref(account_id, target.project_id, target.id, ref, "integration:export")
    else:
        _defect_ref(account_id, target, ref)


def _defect_ref(account_id: str, target: Target, ref: dict[str, Any]) -> None:
    """Additive ``external_refs`` attribute on the defect (does not change the defect's version)."""
    refs = [
        r
        for r in target.item.get("external_refs") or []
        if (r.get("connection_id"), r.get("external_id")) != (ref["connection_id"], ref["external_id"])
    ]
    refs.append({k: v for k, v in ref.items() if v is not None})
    db.platform_table().update_item(
        Key={"pk": qa_partition(account_id, target.project_id), "sk": f"{DEFECT}{target.id}"},
        UpdateExpression="SET external_refs = :r",
        ConditionExpression="attribute_exists(sk)",
        ExpressionAttributeValues={":r": refs[-taskbridge.MAX_EXTERNAL_REFS :]},
    )


def _status_base(binding: dict[str, Any], item: ExternalItem) -> dict[str, str]:
    mapped = (binding.get("list_status_map") or {}).get(item.status_key or "")
    return {"status": sync.value_hash(mapped)}


def _check_list(binding: dict[str, Any], target: Target, list_id: str) -> None:
    if list_id not in (binding.get("allowed_move_lists") or []):
        raise forbidden("That list is not an authorized destination for this binding.", "external_write_disabled")
    if list_id in (binding.get("completion_lists") or []):
        if binding.get("status_sync_policy") != "export_verified_only":
            raise forbidden(
                "Moving cards to a completion list requires the export_verified_only status policy.",
                "external_write_disabled",
            )
        if not target.done:
            raise conflict(
                "Only verified or completed work can be moved to a completion list.", "verification_required"
            )


def create_card(account_id: str, connection: dict, target: Target, data: dict, actor: str) -> ExternalItem:
    binding = store.get_binding(account_id, connection["connection_id"], data["binding_id"], consistent=True)
    if binding["project_id"] != target.project_id:
        raise not_found("Binding not found.")
    if _links(target, connection["connection_id"]):
        raise conflict("This item is already linked to a card on this integration.", "already_linked")
    list_id = data.get("list_id")
    if not list_id and target.kind == "task":
        reverse = [lst for lst, st in (binding.get("list_status_map") or {}).items() if st == target.item.get("status")]
        allowed = binding.get("allowed_move_lists") or []
        list_id = next((lst for lst in reverse if lst in allowed), None)
    list_id = list_id or next(iter(binding.get("allowed_move_lists") or []), None)
    if not list_id:
        raise conflict("Choose a list: the binding has no authorized destination lists.", "list_required")
    _check_list(binding, target, list_id)
    fields = {**target.card_fields(), "list_id": list_id}
    adapter = store.adapter(account_id, connection)
    item = store.provider_call(account_id, connection, adapter.create_item, binding["container_id"], fields)
    mapper = sync.Mapper(binding, None)
    values = mapper.values(item)
    base = {f: sync.value_hash(values[f]) for f in ("title", "description", "due_date")}
    base.update(_status_base(binding, item))
    _remember(account_id, connection, binding, target, item, base, actor, None)
    _link(account_id, connection, binding, target, item)
    return item


def export_fields(
    account_id: str,
    connection: dict,
    binding: dict,
    xres: dict,
    task: dict,
    fields: list[str],
    actor: str,
) -> ExternalItem:
    """Push Midnight Labs values of ``fields`` to the linked card and record the echo hashes."""
    target = Target(account_id, xres.get("project_id") or binding["project_id"], "task", task)
    card = {k: v for k, v in target.card_fields().items() if k in fields}
    adapter = store.adapter(account_id, connection)
    item = store.provider_call(account_id, connection, adapter.update_item, xres["external_id"], card)
    values = sync.Mapper(binding, None).values(item)
    _remember(account_id, connection, binding, target, item, {f: sync.value_hash(values[f]) for f in card}, actor, xres)
    return item


def update_card(account_id: str, connection: dict, target: Target, actor: str) -> ExternalItem:
    xres = _linked_xres(target, connection["connection_id"])
    binding = _binding(account_id, connection["connection_id"], xres.get("binding_id"))
    if target.kind == "defect":
        fields = ["title", "description"]
    else:
        fields = [f for f in sync.EXPORTABLE_FIELDS if sync.effective_owner(binding, f) in ("midnight_labs", "shared")]
    if not fields:
        raise conflict("No field is owned by Midnight Labs for this binding; nothing to export.", "nothing_to_export")
    if target.kind == "defect":
        card = {k: v for k, v in target.card_fields().items() if k in fields}
        adapter = store.adapter(account_id, connection)
        item = store.provider_call(account_id, connection, adapter.update_item, xres["external_id"], card)
        values = sync.Mapper(binding, None).values(item)
        _remember(
            account_id, connection, binding, target, item, {f: sync.value_hash(values[f]) for f in card}, actor, xres
        )
        return item
    return export_fields(account_id, connection, binding, xres, target.item, fields, actor)


def move_card(account_id: str, connection: dict, target: Target, list_id: str, actor: str) -> ExternalItem:
    xres = _linked_xres(target, connection["connection_id"])
    binding = _binding(account_id, connection["connection_id"], xres.get("binding_id"))
    _check_list(binding, target, list_id)
    adapter = store.adapter(account_id, connection)
    item = store.provider_call(account_id, connection, adapter.update_item, xres["external_id"], {"list_id": list_id})
    _remember(account_id, connection, binding, target, item, _status_base(binding, item), actor, xres)
    return item


def comment(account_id: str, connection: dict, target: Target, body: str) -> dict[str, Any]:
    xres = _linked_xres(target, connection["connection_id"])
    adapter = store.adapter(account_id, connection)
    result = store.provider_call(account_id, connection, adapter.add_comment, xres["external_id"], body)
    # Our own comment must not be imported back as a task comment.
    if result.get("id"):
        store.table().update_item(
            Key={"pk": xres["pk"], "sk": xres["sk"]},
            UpdateExpression="SET comment_ids = list_append(if_not_exists(comment_ids, :e), :c)",
            ExpressionAttributeValues={":e": [], ":c": [result["id"]]},
        )
    return {"external_id": xres["external_id"], "url": xres.get("url")}


def _comment_text(target: Target, data: dict[str, Any]) -> str:
    action = data["action"]
    if action == "comment":
        return f"[{target.key}] {data['body']}"
    if action == "link_pull_request":
        repo, number = data["repository"], data["number"]
        return f"[{target.key}] Pull request {repo}#{number}: https://github.com/{repo}/pull/{number}"
    parts = [f"[{target.key}] QA verification update: status {target.item.get('status')}"]
    if data.get("execution_id"):
        parts.append(f"QA execution: {data['execution_id']}")
    if data.get("note"):
        parts.append(data["note"])
    return "\n".join(parts)


def run_action(account_id: str, target: Target, payload: Any, actor: str) -> dict[str, Any]:
    data = _validate(payload)
    connection = store.get_connection(account_id, check_id("connection", data["connection_id"], "Integration"))
    _require_write(connection, data["action"])
    action = data["action"]
    if action == "create_card":
        item = create_card(account_id, connection, target, data, actor)
        result = {"external_id": item.external_id, "url": item.url}
    elif action == "update_card":
        item = update_card(account_id, connection, target, actor)
        result = {"external_id": item.external_id, "url": item.url}
    elif action == "move_card":
        item = move_card(account_id, connection, target, data["list_id"], actor)
        result = {"external_id": item.external_id, "url": item.url}
    else:
        result = comment(account_id, connection, target, _comment_text(target, data))
    details = {
        "connection_id": connection["connection_id"],
        "action": action,
        "target_type": target.kind,
        "target_id": target.id,
        "external_id": result["external_id"],
    }
    record_audit(account_id, actor, "integration.external_write", "integration", connection["connection_id"], details)
    record_activity(
        account_id,
        type=f"{'trello' if connection.get('provider') == 'trello' else 'system'}.external.{action}",
        title=f"{action.replace('_', ' ').capitalize()} for {target.key}",
        actor=actor,
        project_ids=[target.project_id],
        details=details,
    )
    return {"action": action, "external_id": result["external_id"], "url": result.get("url"), "status": "done"}


# ---------------------------------------------------------------- routes


def task_action_route(ctx):
    ctx.require_active()
    target = _task_target(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"))
    return ok(run_action(ctx.account_id, target, ctx.json_body(), ctx.actor))


def defect_action_route(ctx):
    ctx.require_active()
    target = _defect_target(ctx.account_id, ctx.path("projectId"), ctx.path("defectId"))
    return ok(run_action(ctx.account_id, target, ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "POST /v1/projects/{projectId}/tasks/{taskId}/external-actions": task_action_route,
    "POST /v1/qa/projects/{projectId}/defects/{defectId}/external-actions": defect_action_route,
}
