"""The integration engine's only bridge into the Task Manager.

Tasks are created, edited, transitioned and linked exclusively through the exported
``work.tasks`` functions (contract §2), so every change goes through task validation,
optimistic concurrency, history and activity. External values are sanitized to the
task field rules first (labels, lengths, dates).

A synchronization is never a user: every call uses ``actor_type``/``source`` ``"sync"``
(or ``"github"`` for GitHub issue imports), and the engine never targets
``verified``/``completed`` (``work.tasks`` would refuse it anyway).
"""

from __future__ import annotations

from typing import Any

from shared import db
from shared.errors import ApiError
from shared.ids import ulid
from shared.timeutil import now_iso
from work import common as work_common
from work import tasks as work_tasks
from work.keys import TASKCMT, work_partition

MAX_EXTERNAL_REFS = 20
MAX_IMPORTED_COMMENTS = 200
MAX_TITLE = 200
MAX_DESCRIPTION = 20000
MAX_LABELS = 20
REF_KEYS = ("provider", "connection_id", "external_id", "url", "sync_status", "last_synced_at")


class TaskSyncError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def clean_labels(labels: list[Any]) -> list[str]:
    out: list[str] = []
    for label in labels or []:
        text = str(label or "").strip()[:50]
        if text and work_common.LABEL_RE.match(text) and text not in out:
            out.append(text)
    return out[:MAX_LABELS]


def clean_title(value: Any) -> str:
    text = " ".join(str(value or "").split())[:MAX_TITLE]
    return text or "Untitled"


def clean_description(value: Any) -> str:
    text = str(value or "").replace("\r\n", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    return text[:MAX_DESCRIPTION]


def clean_developer(value: Any) -> str | None:
    text = str(value or "").strip()[:120]
    return text if text and work_common.DEVELOPER_RE.match(text) else None


def get_task(account_id: str, project_id: str, task_id: str) -> dict[str, Any] | None:
    try:
        return work_tasks.get_task(account_id, project_id, task_id, consistent=True)
    except ApiError as exc:
        if exc.status == 404:
            return None
        raise


def create_task(account_id: str, project_id: str, fields: dict[str, Any], actor: str, source: str) -> dict[str, Any]:
    payload: dict[str, Any] = {"title": clean_title(fields.get("title"))}
    description = clean_description(fields.get("description"))
    if description.strip():
        payload["description"] = description
    if fields.get("type") in work_common.TASK_TYPES:
        payload["type"] = fields["type"]
    if fields.get("priority") in work_common.TASK_PRIORITIES:
        payload["priority"] = fields["priority"]
    if fields.get("status") in work_tasks.INITIAL_STATUSES:
        payload["status"] = fields["status"]
    labels = clean_labels(fields.get("labels") or [])
    if labels:
        payload["labels"] = labels
    if fields.get("due_date"):
        payload["due_date"] = fields["due_date"]
    developer = clean_developer(fields.get("assigned_developer"))
    if developer:
        payload["assigned_developer"] = developer
    for key in ("issues", "repository"):
        if fields.get(key):
            payload[key] = fields[key]
    try:
        return work_tasks.create_task(account_id, project_id, payload, actor, source=source)
    except ApiError as exc:
        if exc.status != 422:
            raise
        # Something from the provider did not pass task validation: keep the essentials.
        minimal = {k: payload[k] for k in ("title", "description", "issues", "repository", "status") if k in payload}
        return work_tasks.create_task(account_id, project_id, minimal, actor, source=source)


# Statuses a synchronization may pass *through* on its way to a mapped status (never blocked/QA/done states).
PATH_STATUSES = frozenset(
    {"backlog", "planning", "ready_for_development", "assigned", "in_development", "code_review", "integration"}
)
MAX_PATH = 3


def status_path(current: str, target: str) -> list[str] | None:
    """Shortest workflow path (bounded) from ``current`` to ``target`` through ordinary work statuses."""
    if current == target:
        return []
    frontier: list[list[str]] = [[current]]
    seen = {current}
    for _ in range(MAX_PATH):
        nxt: list[list[str]] = []
        for path in frontier:
            for step in sorted(work_common.TRANSITIONS.get(path[-1], frozenset())):
                if step in seen:
                    continue
                if step == target:
                    return [*path[1:], step]
                if step in PATH_STATUSES:
                    seen.add(step)
                    nxt.append([*path, step])
        frontier = nxt
    return None


def transition(account_id: str, project_id: str, task: dict[str, Any], target: str, actor: str) -> dict[str, Any]:
    """Move the task to a mapped status along the default workflow (each step validated by ``work.tasks``)."""
    if target not in work_common.TASK_STATUSES or target in work_common.USER_ONLY_TARGETS:
        raise TaskSyncError("status_not_applied", f"A synchronization cannot move a task to '{target}'.")
    current = task.get("status") or "backlog"
    path = status_path(current, target)
    if path is None:
        raise TaskSyncError("status_not_applied", f"No workflow path from '{current}' to '{target}'.")
    for step in path:
        try:
            work_tasks.transition_task(
                account_id, project_id, task["task_id"], step, actor, actor_type="sync", reason="External status change"
            )
        except ApiError as exc:
            if exc.status in (403, 409, 422):
                raise TaskSyncError(
                    "status_not_applied", f"Status '{target}' could not be applied from '{current}' ({exc.code})."
                ) from exc
            raise
    return get_task(account_id, project_id, task["task_id"]) or task


def update_fields(
    account_id: str, project_id: str, task: dict[str, Any], changes: dict[str, Any], actor: str, source: str
) -> dict[str, Any]:
    """Apply provider-owned values through ``work.tasks.update_task`` (validation, history, concurrency)."""
    payload: dict[str, Any] = {}
    for field, value in changes.items():
        if field == "title":
            payload["title"] = clean_title(value)
        elif field == "description":
            payload["description"] = clean_description(value) or None
        elif field == "labels":
            payload["labels"] = clean_labels(value)
        elif field == "assigned_developer":
            payload["assigned_developer"] = clean_developer(value)
        elif field in ("due_date", "priority", "type"):
            payload[field] = value or None
    payload = {k: v for k, v in payload.items() if task.get(k) != v and not (v is None and task.get(k) in (None, ""))}
    if not payload:
        return task
    payload["expected_version"] = int(task.get("version", 1))
    try:
        return work_tasks.update_task(account_id, project_id, task["task_id"], payload, actor, actor_type="sync")
    except ApiError as exc:
        if exc.code == "version_conflict":
            raise TaskSyncError("task_changed", "The task changed during synchronization; it will be retried.") from exc
        if exc.status in (400, 409, 422):
            raise TaskSyncError("field_not_applied", f"External values could not be applied ({exc.code}).") from exc
        raise


def add_external_ref(account_id: str, project_id: str, task_id: str, ref: dict[str, Any], actor: str) -> None:
    """Add or refresh one ``external_refs`` entry via ``work.tasks.update_links`` (skipped when unchanged)."""
    entry = {k: ref.get(k) for k in REF_KEYS if ref.get(k) is not None}
    entry.setdefault("sync_status", "linked")
    task = get_task(account_id, project_id, task_id)
    if task is None:
        return
    for current in task.get("external_refs") or []:
        same = (current.get("provider"), current.get("connection_id"), current.get("external_id")) == (
            entry.get("provider"),
            entry.get("connection_id"),
            entry.get("external_id"),
        )
        if same and current.get("url") == entry.get("url") and current.get("sync_status") == entry["sync_status"]:
            return
    work_tasks.update_links(account_id, project_id, task_id, actor, add={"external_refs": [entry]}, source="sync")


def import_comments(
    account_id: str, project_id: str, task_id: str, comments: list[dict[str, Any]], seen: set[str], provider: str
) -> list[str]:
    """Copy external comments to the task as immutable plain-text comments (once each). Returns imported ids."""
    imported: list[str] = []
    pk = work_partition(account_id, project_id)
    for comment in sorted(comments, key=lambda c: str(c.get("created_at") or ""))[:MAX_IMPORTED_COMMENTS]:
        cid = str(comment.get("id") or "")
        body = clean_description(comment.get("body"))[:10000]
        if not cid or cid in seen or not body.strip():
            continue
        author = f"{provider}:{comment.get('author') or 'unknown'}"[:200]
        db.platform_table().put_item(
            Item={
                "pk": pk,
                "sk": f"{TASKCMT}{task_id}#{ulid()}",
                "account_id": account_id,
                "project_id": project_id,
                "task_id": task_id,
                "comment_id": work_common.new_id("comment"),
                "body": body,
                "attachments": [],
                "author": author,
                "created_at": now_iso(),
                "external": {"provider": provider, "id": cid, "created_at": comment.get("created_at")},
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
        imported.append(cid)
    return imported
