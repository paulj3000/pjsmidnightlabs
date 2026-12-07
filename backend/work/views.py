"""Task Manager: saved task views (``VIEW#<view_id>`` in the work partition).

A view stores only filter/sort/layout preferences (never task data); at most
``MAX_VIEWS`` per project. Filter keys are the task list filters.
"""

from __future__ import annotations

from typing import Any

from activity.service import record_activity
from shared import db
from shared.errors import conflict, not_found
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .keys import VIEW
from .tasks import LIST_FILTERS, SORT_KEYS

MAX_VIEWS = 50
LAYOUTS = ("list", "board")


def public_view(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "view_id": item.get("view_id"),
        "name": item.get("name"),
        "filters": dict(item.get("filters") or {}),
        "sort": item.get("sort"),
        "layout": item.get("layout") or "list",
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
    }


def _views(pk: str, account_id: str) -> list[dict[str, Any]]:
    return [i for i in c.load_all(pk, VIEW, maximum=MAX_VIEWS * 2) if i.get("account_id") == account_id]


def list_views(account_id: str, project_id: str) -> list[dict[str, Any]]:
    pk = c.work_pk(account_id, project_id)
    views = sorted(_views(pk, account_id), key=lambda v: str(v.get("name") or "").lower())
    return [public_view(v) for v in views]


def _validate(payload: dict[str, Any]) -> dict[str, Any]:
    issues = c.Issues()
    for key in payload:
        if key not in ("name", "filters", "sort", "layout"):
            issues.add(key, "unknown field")
    name = c.text(payload, "name", 100, issues, required=True)
    filters: dict[str, str] = {}
    raw = payload.get("filters")
    if raw is not None:
        if not isinstance(raw, dict):
            issues.add("filters", "must be an object")
        else:
            for key, value in raw.items():
                if key not in LIST_FILTERS:
                    issues.add(f"filters.{str(key)[:32]}", "unknown filter")
                    continue
                if value is None or value == "":
                    continue
                if isinstance(value, bool):
                    value = "true" if value else "false"
                if not isinstance(value, str) or len(value) > 500:
                    issues.add(f"filters.{key}", "must be a string of at most 500 characters")
                    continue
                checked = c.text({key: value}, key, 500, issues)
                if checked is not None:
                    filters[key] = checked
    sort = payload.get("sort")
    if sort not in (None, ""):
        bare = sort[1:] if isinstance(sort, str) and sort.startswith("-") else sort
        if bare not in SORT_KEYS:
            issues.add("sort", "must be one of: " + ", ".join(SORT_KEYS) + " (prefix - for descending)")
    else:
        sort = None
    layout = c.choice(payload, "layout", LAYOUTS, issues, default="list")
    issues.raise_if_any()
    return {"name": name, "filters": filters, "sort": sort, "layout": layout}


def create_view(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    fields = _validate(c.body_object(payload))
    if len(_views(pk, account_id)) >= MAX_VIEWS:
        raise conflict(f"A project can have at most {MAX_VIEWS} saved views.", "view_limit_reached")
    view_id = c.new_id("view")
    item = {
        "pk": pk,
        "sk": f"{VIEW}{view_id}",
        "account_id": account_id,
        "project_id": project_id,
        "view_id": view_id,
        **{k: v for k, v in fields.items() if v is not None},
        "created_at": now_iso(),
        "created_by": actor[:200],
    }
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    record_activity(
        account_id,
        type="work.task_view_created",
        title=f"Saved task view created: {fields['name']}",
        severity="debug",
        project_ids=[project_id],
        actor=actor,
        details={"view_id": view_id},
    )
    return public_view(item)


def delete_view(account_id: str, project_id: str, view_id: str, actor: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    c.check_id("view", view_id, "View")
    item = c.get_item(pk, f"{VIEW}{view_id}", consistent=True)
    if not item or item.get("account_id") != account_id:
        raise not_found("View not found.")
    db.platform_table().delete_item(Key={"pk": pk, "sk": item["sk"]})
    record_activity(
        account_id,
        type="work.task_view_deleted",
        title=f"Saved task view deleted: {item.get('name')}",
        severity="debug",
        project_ids=[project_id],
        actor=actor,
        details={"view_id": view_id},
    )
    return {"deleted": True}


def list_route(ctx):
    return ok({"items": list_views(ctx.account_id, ctx.path("projectId"))})


def create_route(ctx):
    ctx.require_active()
    return ok(create_view(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor), 201)


def delete_route(ctx):
    ctx.require_active()
    return ok(delete_view(ctx.account_id, ctx.path("projectId"), ctx.path("viewId"), ctx.actor))


ROUTES: dict = {
    "GET /v1/projects/{projectId}/task-views": list_route,
    "POST /v1/projects/{projectId}/task-views": create_route,
    "DELETE /v1/projects/{projectId}/task-views/{viewId}": delete_route,
}
