"""Synchronization conflicts: listing and user resolution (contract §10).

A conflict exists only for a ``shared`` field that changed on both sides since the
last synchronized ``base``. Nothing is overwritten until a user chooses:

* ``keep_external``: the external value is applied to the task.
* ``keep_midnight_labs``: the task keeps its value; the external change is marked as seen.
  If the connection is authorized to update items, the task value is also exported.
* ``dismiss``: the external change is marked as seen; nothing is changed.

Every resolution is audited.
"""

from __future__ import annotations

from typing import Any

from activity.service import record_activity, record_audit
from qa.common import Issues, body_object, check_expected, choice, expected_version, require_project, versioned_update
from shared.errors import conflict, not_found
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso

from . import store, sync, taskbridge
from .common import CONFLICT_RESOLUTIONS, CONFLICT_STATUSES, check_id
from .keys import BIND, CONFLICT, integ_partition, xres_sk

MAX_CONFLICTS_LOADED = 2000


def public_conflict(item: dict[str, Any]) -> dict[str, Any]:
    return store.plain(
        {
            "conflict_id": item["conflict_id"],
            "connection_id": item.get("connection_id"),
            "binding_id": item.get("binding_id"),
            "provider": item.get("provider"),
            "project_id": item.get("project_id"),
            "task_id": item.get("task_id"),
            "task_key": item.get("task_key"),
            "external_id": item.get("external_id"),
            "external_url": item.get("external_url"),
            "field": item.get("field"),
            "midnight_labs_value": item.get("midnight_labs_value"),
            "external_value": item.get("external_value"),
            "status": item.get("status", "open"),
            "resolution": item.get("resolution"),
            "detected_at": item.get("detected_at"),
            "resolved_at": item.get("resolved_at"),
            "resolved_by": item.get("resolved_by"),
            "version": int(item.get("version", 1)),
        }
    )


def list_conflicts(account_id: str, params: dict[str, str]) -> tuple[list, dict]:
    issues = Issues()
    status = choice(params, "status", CONFLICT_STATUSES, issues)
    issues.raise_if_any()
    project_id = params.get("project_id")
    if project_id:
        require_project(account_id, project_id)
    limit = parse_limit(params.get("limit"))
    offset = decode_offset_cursor(params.get("cursor"), MAX_CONFLICTS_LOADED)
    items = [
        c
        for c in store.load_prefix(account_id, CONFLICT, maximum=MAX_CONFLICTS_LOADED)
        if (not status or c.get("status") == status) and (not project_id or c.get("project_id") == project_id)
    ]
    items.sort(key=lambda c: c.get("detected_at") or "", reverse=True)
    page = items[offset : offset + limit]
    cursor = encode_cursor("off", offset + limit) if offset + limit < len(items) else None
    return [public_conflict(c) for c in page], {"limit": limit, "next_cursor": cursor}


def get_conflict(account_id: str, conflict_id: str) -> dict[str, Any]:
    check_id("conflict", conflict_id, "Conflict")
    item = store.get(account_id, f"{CONFLICT}{conflict_id}", consistent=True)
    if not item:
        raise not_found("Conflict not found.")
    return item


def resolve(account_id: str, conflict_id: str, payload: Any, actor: str) -> dict[str, Any]:
    item = get_conflict(account_id, conflict_id)
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in ("resolution", "expected_version"):
            issues.add(str(key)[:64], "unknown field")
    resolution = choice(payload, "resolution", CONFLICT_RESOLUTIONS, issues, required=True)
    expected = expected_version(payload, issues)
    issues.raise_if_any()
    version = check_expected(item, expected, "conflict")
    if item.get("status") != "open":
        raise conflict("This conflict is already resolved.", "conflict_resolved")
    field = item["field"]
    connection = store.get_connection(account_id, item["connection_id"])
    xres = store.get(account_id, xres_sk(item["connection_id"], item.get("kind") or "card", item["external_id"]))
    project_id = item["project_id"]
    task = taskbridge.get_task(account_id, project_id, item["task_id"])
    if task is None:
        raise not_found("Task not found.")
    exported = False
    try:
        if resolution == "keep_external" and field == "status":
            taskbridge.transition(account_id, project_id, task, item.get("external_value"), actor)
        elif resolution == "keep_external":
            changes = sync.task_change(field, item.get("external_value"))
            taskbridge.update_fields(account_id, project_id, task, changes, actor, "conflict_resolution")
        elif resolution == "keep_midnight_labs" and field in sync.EXPORTABLE_FIELDS:
            exported = _try_export(account_id, connection, xres, task, field, actor)
    except taskbridge.TaskSyncError as exc:
        raise conflict(str(exc), exc.code) from exc
    if xres:
        # The external value is now "seen": only a later external change is imported again.
        names = {"#f": field}
        parts: list[str] = []
        values: dict[str, Any] = {}
        if not exported:
            names["#b"] = "base"
            parts.append("SET #b.#f = :h")
            values[":h"] = item.get("external_hash") or sync.value_hash(item.get("external_value"))
        if field in (xres.get("open_conflicts") or {}):
            parts.append("REMOVE open_conflicts.#f")
        expression = " ".join(parts)
        kwargs: dict[str, Any] = {
            "Key": {"pk": xres["pk"], "sk": xres["sk"]},
            "UpdateExpression": expression,
            "ExpressionAttributeNames": names,
        }
        if values:
            kwargs["ExpressionAttributeValues"] = values
        else:
            names.pop("#b", None)
        if parts:
            store.table().update_item(**kwargs)
    versioned_update(
        integ_partition(account_id),
        item["sk"],
        current_version=version,
        sets={"status": "resolved", "resolution": resolution, "resolved_at": now_iso(), "resolved_by": actor},
        label="conflict",
    )
    record_audit(
        account_id,
        actor,
        "integration.conflict_resolved",
        "integration",
        item["connection_id"],
        {"conflict_id": conflict_id, "field": field, "resolution": resolution, "exported": exported},
    )
    record_activity(
        account_id,
        type=f"{'trello' if item.get('provider') == 'trello' else 'system'}.sync.conflict_resolved",
        title=f"Conflict on {item.get('task_key') or item['task_id']} ({field}) resolved: {resolution}",
        actor=actor,
        project_ids=[project_id],
        details={"conflict_id": conflict_id},
    )
    return public_conflict(get_conflict(account_id, conflict_id))


def _try_export(account_id: str, connection: dict, xres: dict | None, task: dict, field: str, actor: str) -> bool:
    """Export the kept Midnight Labs value when (and only when) the connection is authorized to."""
    from . import external_actions

    if not xres or not external_actions.write_allowed(connection, "update_card"):
        return False
    binding = store.get(account_id, f"{BIND}{connection['connection_id']}#{xres.get('binding_id')}")
    if not binding:
        return False
    try:
        external_actions.export_fields(account_id, connection, binding, xres, task, [field], actor)
    except Exception:
        return False
    return True


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_conflicts(ctx.account_id, ctx.params)
    return ok({"items": items}, pagination=pagination)


def resolve_route(ctx):
    ctx.require_active()
    return ok(resolve(ctx.account_id, ctx.path("conflictId"), ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "GET /v1/integrations/conflicts": list_route,
    "POST /v1/integrations/conflicts/{conflictId}/resolve": resolve_route,
}
