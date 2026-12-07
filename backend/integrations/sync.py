"""Synchronization engine: provider items <-> Midnight Labs tasks, through adapters only.

Modes: ``initial`` (first import of a binding), ``incremental`` (items changed since
the binding's provider change marker), ``manual`` and ``reconcile`` (full re-read that
repairs anything a missed webhook left behind) and ``webhook`` (one item, re-read
from the provider: webhook payloads are never trusted for data).

Per external item an ``XRES`` record keeps the SynchronizationState:
``{task_id, base:{field: value-hash}, external_marker, sync_version, provenance}``.

Field ownership (``binding.field_ownership``; there is no last-write-wins):

* ``external``: an external change is applied to the task.
* ``midnight_labs``: never imported (only exported by an authorized external action).
* ``shared``: applied when only the external side changed since ``base``; when both
  sides changed a ``CONFLICT`` is opened for a user to resolve.
* ``none``: not synchronized.

Status is governed by ``status_sync_policy`` (``import_only`` imports mapped lists,
``export_verified_only`` only exports, ``none`` does neither). A synchronization can
never verify or complete a task.

Loop prevention: our own writes store the resulting hashes in ``base``, so the echo
of our write (webhook or next poll) compares equal and is ignored.
Duplicates: webhook events are claimed with a ``WHEVT`` item (TTL). Out-of-order
events: the item is re-read and an item older than ``external_marker`` is skipped.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity
from shared.errors import ApiError
from shared.timeutil import now_iso

from . import store, taskbridge
from .common import DEFAULT_FIELD_OWNERSHIP, SYNC_FIELDS, new_id
from .keys import CONFLICT, WHEVT, integ_partition, xres_sk, xtask_sk
from .providers.base import CredentialsRevoked, ExternalItem, ProviderError, RateLimited

WEBHOOK_EVENT_TTL_DAYS = 7
MAX_ITEMS_PER_SYNC = 2000
MAX_COMMENT_IDS = 500
SYNC_ACTOR = "integration:{provider}"
EXPORTABLE_FIELDS = ("title", "description", "due_date")


class SyncAborted(Exception):
    """Synchronization of a connection stopped (revoked, disconnected...)."""


def value_hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def effective_owner(binding: dict[str, Any], field: str) -> str:
    if field == "status":
        policy = binding.get("status_sync_policy", "none")
        if policy == "import_only":
            owner = (binding.get("field_ownership") or {}).get("status")
            return "shared" if owner == "shared" else "external"
        if policy == "export_verified_only":
            return "midnight_labs"
        return "none"
    return (binding.get("field_ownership") or {}).get(field) or DEFAULT_FIELD_OWNERSHIP.get(field, "none")


def _due(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:10] if len(text) >= 10 and text[4] == "-" else None


class Mapper:
    """Maps a provider item to task-domain values using the binding and the container description."""

    def __init__(self, binding: dict[str, Any], describe: dict[str, Any] | None) -> None:
        describe = describe or {}
        self.binding = binding
        self.labels = {str(lbl["id"]): lbl.get("name") or "" for lbl in describe.get("labels") or []}
        self.members = {
            str(m["id"]): m.get("username") or m.get("full_name") or "" for m in describe.get("members") or []
        }
        self.fields = {str(f["id"]): f for f in describe.get("custom_fields") or []}

    def values(self, item: ExternalItem) -> dict[str, Any]:
        """Task-domain values, already sanitized to the task field rules (so hashes compare like with like)."""
        status_map = self.binding.get("list_status_map") or {}
        labels = sorted(taskbridge.clean_labels([self.labels.get(k) for k in item.label_keys if self.labels.get(k)]))
        members = [taskbridge.clean_developer(self.members.get(k)) for k in item.member_keys]
        return {
            "title": taskbridge.clean_title(item.title),
            "description": taskbridge.clean_description(item.description),
            "status": status_map.get(item.status_key or ""),
            "due_date": _due(item.due),
            "labels": labels,
            "assignees": sorted({m for m in members if m})[:1],  # a task has one assigned developer
        }

    def derived(self, item: ExternalItem) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, mapping in (("priority", "label_priority_map"), ("type", "label_type_map")):
            table = self.binding.get(mapping) or {}
            for label in item.label_keys:
                if label in table:
                    out[key] = table[label]
                    break
        return out

    def custom_fields(self, item: ExternalItem) -> dict[str, str]:
        out: dict[str, str] = {}
        for field_id, value in item.custom_fields.items():
            meta = self.fields.get(field_id)
            if not meta:
                continue
            if value.startswith("option:"):
                value = (meta.get("options") or {}).get(value[7:], "") or ""
            out[str(meta.get("name") or field_id)[:100]] = str(value)[:500]
        return dict(list(out.items())[:25])


def task_values(task: dict[str, Any]) -> dict[str, Any]:
    dev = task.get("assigned_developer")
    return {
        "title": task.get("title") or "",
        "description": taskbridge.clean_description(task.get("description")),
        "status": task.get("status"),
        "due_date": _due(task.get("due_date")),
        "labels": sorted(str(x) for x in task.get("labels") or []),
        "assignees": [dev] if dev else [],
    }


def task_change(field: str, value: Any) -> dict[str, Any]:
    if field == "assignees":
        return {"assigned_developer": value[0] if value else None}
    return {field: value}


def external_ref(connection: dict[str, Any], item: ExternalItem, sync_status: str = "synced") -> dict[str, Any]:
    """The task's ``external_refs`` entry (contract shape: TaskExternalRef)."""
    return {
        "provider": connection.get("provider"),
        "connection_id": connection["connection_id"],
        "external_id": item.external_id,
        "url": item.url,
        "sync_status": sync_status,
        "last_synced_at": now_iso(),
    }


class SyncContext:
    def __init__(self, account_id: str, connection: dict[str, Any], binding: dict[str, Any], adapter, op: str):
        self.account_id = account_id
        self.connection = connection
        self.binding = binding
        self.adapter = adapter
        self.op = op
        self.actor = SYNC_ACTOR.format(provider=connection.get("provider"))
        self.counts = {"created": 0, "updated": 0, "unchanged": 0, "conflicts": 0, "errors": 0}
        self.errors: list[dict[str, Any]] = []
        self._mapper: Mapper | None = None

    @property
    def mapper(self) -> Mapper:
        if self._mapper is None:
            self._mapper = Mapper(self.binding, self.adapter.describe_container(self.binding["container_id"]))
        return self._mapper

    def error(self, external_id: str | None, code: str, message: str) -> None:
        self.counts["errors"] += 1
        if len(self.errors) < store.MAX_RUN_ERRORS:
            self.errors.append({"external_id": external_id, "code": code[:64], "message": message[:300]})


# ---------------------------------------------------------------- one item


def _claim(ctx: SyncContext, item: ExternalItem) -> bool:
    """Create the XRES record for a new item; False when another worker already claimed it."""
    try:
        store.table().put_item(
            Item={
                "pk": integ_partition(ctx.account_id),
                "sk": xres_sk(ctx.connection["connection_id"], item.kind, item.external_id),
                "account_id": ctx.account_id,
                "connection_id": ctx.connection["connection_id"],
                "provider": ctx.connection.get("provider"),
                "binding_id": ctx.binding["binding_id"],
                "project_id": ctx.binding["project_id"],
                "kind": item.kind,
                "external_id": item.external_id,
                "state": "importing",
                "created_at": now_iso(),
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
        return True
    except ClientError as exc:
        if store.is_conditional_failure(exc):
            return False
        raise


def _provenance(ctx: SyncContext, op: str, event_id: str | None) -> dict[str, Any]:
    return {"op": op, "by": ctx.actor, "at": now_iso(), "event_id": event_id}


def import_new(ctx: SyncContext, item: ExternalItem, event_id: str | None) -> str:
    if item.closed:
        return "unchanged"  # archived cards are not imported
    if not _claim(ctx, item):
        return "unchanged"
    values = ctx.mapper.values(item)
    derived = ctx.mapper.derived(item)
    project_id = ctx.binding["project_id"]
    fields: dict[str, Any] = {"title": values["title"], "description": values["description"], **derived}
    import_status = values["status"] if effective_owner(ctx.binding, "status") in ("external", "shared") else None
    if import_status in taskbridge.work_tasks.INITIAL_STATUSES:
        fields["status"] = import_status
    if effective_owner(ctx.binding, "labels") in ("external", "shared"):
        fields["labels"] = values["labels"]
    if effective_owner(ctx.binding, "due_date") in ("external", "shared") and values["due_date"]:
        fields["due_date"] = values["due_date"]
    if effective_owner(ctx.binding, "assignees") in ("external", "shared") and ctx.binding.get("import_members", True):
        fields["assigned_developer"] = values["assignees"][0] if values["assignees"] else None
    try:
        task = taskbridge.create_task(ctx.account_id, project_id, fields, ctx.actor, source="sync")
    except Exception:
        store.table().delete_item(
            Key={
                "pk": integ_partition(ctx.account_id),
                "sk": xres_sk(ctx.connection["connection_id"], item.kind, item.external_id),
            }
        )
        raise
    status_note = None
    if import_status and task.get("status") != import_status:
        try:
            task = taskbridge.transition(ctx.account_id, project_id, task, import_status, ctx.actor)
        except taskbridge.TaskSyncError as exc:
            status_note = str(exc)
            ctx.error(item.external_id, exc.code, str(exc))
    comment_ids: list[str] = []
    if ctx.binding.get("import_comments", True) and item.comments:
        comment_ids = taskbridge.import_comments(
            ctx.account_id, project_id, task["task_id"], item.comments, set(), ctx.connection.get("provider", "")
        )
    base = {f: value_hash(values[f]) for f in SYNC_FIELDS}
    _save_xres(ctx, item, task, values, base, comment_ids, _provenance(ctx, "import", event_id), sync_version=1)
    _link(ctx, item, task, "synced")
    if status_note:
        record_activity(
            ctx.account_id,
            type=f"{_category(ctx)}.sync.status_not_applied",
            title=f"External status not applied to {task.get('key') or task['task_id']}",
            summary=status_note,
            severity="warning",
            project_ids=[project_id],
        )
    return "created"


def _category(ctx: SyncContext) -> str:
    return "trello" if ctx.connection.get("provider") == "trello" else "system"


def _save_xres(
    ctx: SyncContext,
    item: ExternalItem,
    task: dict[str, Any],
    values: dict[str, Any],
    base: dict[str, str],
    comment_ids: list[str],
    provenance: dict[str, Any],
    *,
    sync_version: int,
    open_conflicts: dict[str, str] | None = None,
    created_at: str | None = None,
    ref_status: str = "synced",
) -> None:
    store.table().put_item(
        Item={
            k: v
            for k, v in {
                "pk": integ_partition(ctx.account_id),
                "sk": xres_sk(ctx.connection["connection_id"], item.kind, item.external_id),
                "account_id": ctx.account_id,
                "connection_id": ctx.connection["connection_id"],
                "provider": ctx.connection.get("provider"),
                "binding_id": ctx.binding["binding_id"],
                "project_id": task.get("project_id") or ctx.binding["project_id"],
                "task_id": task["task_id"],
                "task_key": task.get("key"),
                "target_type": "task",
                "kind": item.kind,
                "external_id": item.external_id,
                "container_id": item.container_id or None,
                "url": item.url,
                "state": "linked",
                "closed": item.closed,
                "base": base,
                "external_marker": item.updated_at,
                "sync_version": sync_version,
                "provenance": provenance,
                "comment_ids": comment_ids[-MAX_COMMENT_IDS:],
                "members": values.get("assignees") if ctx.binding.get("import_members", True) else None,
                "custom_fields": ctx.mapper.custom_fields(item) or None,
                "open_conflicts": open_conflicts or None,
                "ref_status": ref_status,
                "created_at": created_at or now_iso(),
                "last_synced_at": now_iso(),
            }.items()
            if v is not None
        }
    )


def _link(ctx: SyncContext, item: ExternalItem, task: dict[str, Any], sync_status: str) -> None:
    project_id = task.get("project_id") or ctx.binding["project_id"]
    store.table().put_item(
        Item={
            "pk": integ_partition(ctx.account_id),
            "sk": xtask_sk(project_id, task["task_id"], ctx.connection["connection_id"], item.external_id),
            "account_id": ctx.account_id,
            "project_id": project_id,
            "task_id": task["task_id"],
            "target_type": "task",
            "connection_id": ctx.connection["connection_id"],
            "provider": ctx.connection.get("provider"),
            "binding_id": ctx.binding["binding_id"],
            "kind": item.kind,
            "external_id": item.external_id,
            "url": item.url,
        }
    )
    ref = external_ref(ctx.connection, item, sync_status)
    taskbridge.add_external_ref(ctx.account_id, project_id, task["task_id"], ref, ctx.actor)


def import_item(ctx: SyncContext, item: ExternalItem, *, event_id: str | None = None) -> str:
    """Apply one provider item. Returns created / updated / unchanged / conflict / stale."""
    xres = store.get_xres(ctx.account_id, ctx.connection["connection_id"], item.kind, item.external_id, consistent=True)
    if xres is None:
        return import_new(ctx, item, event_id)
    if not xres.get("task_id"):
        return "unchanged"  # another worker is importing it right now
    marker = xres.get("external_marker")
    if marker and item.updated_at and str(item.updated_at) < str(marker):
        return "stale"  # out-of-order: we already applied a newer state of this item
    project_id = xres.get("project_id") or ctx.binding["project_id"]
    task = taskbridge.get_task(ctx.account_id, project_id, xres["task_id"])
    if task is None:
        return "unchanged"  # the task was removed; never re-create it silently
    values = ctx.mapper.values(item)
    current = task_values(task)
    base = dict(xres.get("base") or {})
    open_conflicts = dict(xres.get("open_conflicts") or {})
    changes: dict[str, Any] = {}
    status_target = None
    conflicts = 0
    for field in SYNC_FIELDS:
        owner = effective_owner(ctx.binding, field)
        if owner in ("none", "midnight_labs"):
            continue
        if field == "assignees" and not ctx.binding.get("import_members", True):
            continue
        ext_hash = value_hash(values[field])
        if ext_hash == base.get(field):
            continue  # unchanged externally (including the echo of our own write)
        if field == "status" and values["status"] is None:
            base[field] = ext_hash  # moved to an unmapped list: nothing to apply
            continue
        if value_hash(current[field]) == ext_hash:
            base[field] = ext_hash  # both sides already agree
            open_conflicts.pop(field, None)
            continue
        if owner == "shared" and field in base and value_hash(current[field]) != base[field]:
            open_conflicts[field] = _open_conflict(ctx, xres, task, field, current[field], values[field], ext_hash)
            conflicts += 1
            continue
        if field == "status":
            status_target = values["status"]
        else:
            changes.update(task_change(field, values[field]))
        base[field] = ext_hash
    if "labels" in changes:
        changes.update({k: v for k, v in ctx.mapper.derived(item).items() if task.get(k) != v})
    changed = False
    if changes:
        try:
            task = taskbridge.update_fields(ctx.account_id, project_id, task, changes, ctx.actor, ctx.op)
            changed = True
        except taskbridge.TaskSyncError as exc:
            ctx.error(item.external_id, exc.code, str(exc))
            return "unchanged"  # base not saved: retried by the next synchronization
    if status_target:
        try:
            task = taskbridge.transition(ctx.account_id, project_id, task, status_target, ctx.actor)
            changed = True
        except taskbridge.TaskSyncError as exc:
            ctx.error(item.external_id, exc.code, str(exc))
    seen = set(xres.get("comment_ids") or [])
    new_comments: list[str] = []
    if ctx.binding.get("import_comments", True) and item.comments:
        new_comments = taskbridge.import_comments(
            ctx.account_id, project_id, task["task_id"], item.comments, seen, ctx.connection.get("provider", "")
        )
        changed = changed or bool(new_comments)
    ref_status = "conflict" if open_conflicts else "synced"
    version = int(xres.get("sync_version", 1)) + (1 if changed else 0)
    provenance = _provenance(ctx, ctx.op, event_id) if changed else xres.get("provenance")
    _save_xres(
        ctx,
        item,
        task,
        values,
        base,
        [*(xres.get("comment_ids") or []), *new_comments],
        provenance or _provenance(ctx, ctx.op, event_id),
        sync_version=version,
        open_conflicts=open_conflicts,
        created_at=xres.get("created_at"),
        ref_status=ref_status,
    )
    if item.url != xres.get("url") or ref_status != xres.get("ref_status", "synced"):
        _link(ctx, item, task, ref_status)
    if conflicts:
        return "conflict"
    return "updated" if changed else "unchanged"


def _open_conflict(
    ctx: SyncContext,
    xres: dict[str, Any],
    task: dict[str, Any],
    field: str,
    ours: Any,
    theirs: Any,
    ext_hash: str,
) -> str:
    """Open (or refresh) the SynchronizationConflict of one shared field."""
    existing_id = (xres.get("open_conflicts") or {}).get(field)
    if existing_id:
        existing = store.get(ctx.account_id, f"{CONFLICT}{existing_id}")
        if existing and existing.get("status") == "open":
            store.table().update_item(
                Key={"pk": integ_partition(ctx.account_id), "sk": f"{CONFLICT}{existing_id}"},
                UpdateExpression="SET external_value = :e, external_hash = :h, midnight_labs_value = :m",
                ExpressionAttributeValues={":e": theirs, ":h": ext_hash, ":m": ours},
            )
            return existing_id
    conflict_id = new_id("conflict")
    store.table().put_item(
        Item={
            k: v
            for k, v in {
                "pk": integ_partition(ctx.account_id),
                "sk": f"{CONFLICT}{conflict_id}",
                "account_id": ctx.account_id,
                "conflict_id": conflict_id,
                "connection_id": ctx.connection["connection_id"],
                "provider": ctx.connection.get("provider"),
                "binding_id": ctx.binding["binding_id"],
                "project_id": xres.get("project_id") or ctx.binding["project_id"],
                "task_id": task["task_id"],
                "task_key": task.get("key"),
                "kind": xres.get("kind"),
                "external_id": xres["external_id"],
                "external_url": xres.get("url"),
                "field": field,
                "midnight_labs_value": ours,
                "external_value": theirs,
                "external_hash": ext_hash,
                "base_hash": (xres.get("base") or {}).get(field),
                "status": "open",
                "detected_at": now_iso(),
                "version": 1,
            }.items()
            if v is not None
        }
    )
    record_activity(
        ctx.account_id,
        type=f"{_category(ctx)}.sync.conflict",
        title=f"Synchronization conflict on {task.get('key') or task['task_id']} ({field})",
        summary="The field changed both in Midnight Labs and in the external system. Resolve it in Integrations.",
        severity="warning",
        project_ids=[xres.get("project_id") or ctx.binding["project_id"]],
        details={"conflict_id": conflict_id, "field": field},
    )
    return conflict_id


# ---------------------------------------------------------------- bindings


def _finish(ctx: SyncContext, run: dict[str, Any] | None, status: str, marker: str | None) -> dict[str, Any] | None:
    account_id = ctx.account_id
    finished = store.finish_run(account_id, run, status, ctx.counts, ctx.errors) if run else None
    summary = store.public_run(finished) if finished else None
    sets: dict[str, Any] = {"last_sync_at": now_iso()}
    if summary:
        sets["last_sync"] = summary
    if marker:
        sets["sync_marker"] = marker
    names = {f"#k{i}": k for i, k in enumerate(sets)}
    try:
        store.table().update_item(
            Key={
                "pk": integ_partition(account_id),
                "sk": f"BIND#{ctx.connection['connection_id']}#{ctx.binding['binding_id']}",
            },
            UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(sets))),
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues={f":v{i}": v for i, v in enumerate(sets.values())},
        )
    except ClientError as exc:
        if not store.is_conditional_failure(exc):
            raise  # a binding deleted during the sync is fine
    conn_sets: dict[str, Any] = {"last_sync_at": now_iso()}
    removes: tuple[str, ...] = ()
    if status == "failed" and ctx.errors:
        conn_sets["last_error"] = store.error_entry(ctx.errors[-1]["code"], ctx.errors[-1]["message"])
    elif status == "succeeded":
        removes = ("last_error",)
    store.update_connection(account_id, ctx.connection["connection_id"], conn_sets, removes)
    return finished


def sync_binding(
    account_id: str,
    connection: dict[str, Any],
    binding: dict[str, Any],
    mode: str,
    *,
    run: dict[str, Any] | None = None,
    adapter=None,
) -> dict[str, Any] | None:
    """Synchronize one binding. Raises RateLimited / retryable ProviderError for the queue to retry."""
    if connection.get("status") != "active":
        raise SyncAborted(f"connection {connection.get('status')}")
    adapter = adapter or store.adapter(account_id, connection)
    ctx = SyncContext(account_id, connection, binding, adapter, mode)
    if run:
        run = store.finish_run(account_id, run, "running", ctx.counts, [])
    since = binding.get("sync_marker") if mode == "incremental" else None
    try:
        items = adapter.list_items(binding["container_id"], since=since)[:MAX_ITEMS_PER_SYNC]
        marker = binding.get("sync_marker")
        for item in items:
            try:
                outcome = import_item(ctx, item)
            except (RateLimited, CredentialsRevoked):
                raise
            except ProviderError as exc:
                if exc.retryable:
                    raise
                ctx.error(item.external_id, exc.code, str(exc))
                continue
            except ApiError as exc:
                ctx.error(item.external_id, exc.code, exc.message)
                continue
            if outcome == "created":
                ctx.counts["created"] += 1
            elif outcome == "updated":
                ctx.counts["updated"] += 1
            elif outcome == "conflict":
                ctx.counts["conflicts"] += 1
            else:
                ctx.counts["unchanged"] += 1
            if item.updated_at and (marker is None or str(item.updated_at) > str(marker)):
                marker = str(item.updated_at)
    except CredentialsRevoked:
        store.mark_revoked(account_id, connection)
        ctx.error(None, "credentials_revoked", "The provider rejected the stored credentials.")
        return _finish(ctx, run, "failed", None)
    except RateLimited:
        if run:
            store.finish_run(account_id, run, "queued", ctx.counts, [*ctx.errors, _rate_note()])
        raise
    except ProviderError as exc:
        if exc.retryable:
            raise
        ctx.error(None, exc.code, str(exc))
        return _finish(ctx, run, "failed", None)
    status = "succeeded" if not ctx.counts["errors"] else ("partial" if len(items) > ctx.counts["errors"] else "failed")
    return _finish(ctx, run, status, marker)


def _rate_note() -> dict[str, Any]:
    return {"external_id": None, "code": "rate_limited", "message": "Provider rate limit reached; retrying later."}


# ---------------------------------------------------------------- webhooks


def claim_event(account_id: str, connection_id: str, event_id: str) -> bool:
    try:
        store.table().put_item(
            Item={
                "pk": integ_partition(account_id),
                "sk": f"{WHEVT}{connection_id}#{event_id}",
                "account_id": account_id,
                "received_at": now_iso(),
                "expires_at": store.ttl(WEBHOOK_EVENT_TTL_DAYS),
            },
            ConditionExpression="attribute_not_exists(sk)",
        )
        return True
    except ClientError as exc:
        if store.is_conditional_failure(exc):
            return False
        raise


def release_event(account_id: str, connection_id: str, event_id: str) -> None:
    store.table().delete_item(Key={"pk": integ_partition(account_id), "sk": f"{WHEVT}{connection_id}#{event_id}"})


def handle_webhook(account_id: str, message: dict[str, Any], *, adapter=None) -> str:
    connection_id = message.get("connection_id", "")
    connection = store.get_connection(account_id, connection_id, consistent=True)
    if connection.get("status") != "active":
        return f"ignored:{connection.get('status')}"
    event_id = str(message.get("event_id") or "")
    if not event_id:
        return "ignored:no_event_id"
    if not claim_event(account_id, connection_id, event_id):
        return "duplicate"
    try:
        return _apply_webhook(account_id, connection, message, adapter)
    except CredentialsRevoked:
        store.mark_revoked(account_id, connection)
        return "revoked"
    except Exception:
        release_event(account_id, connection_id, event_id)  # let the retry process it
        raise


def _apply_webhook(account_id: str, connection: dict[str, Any], message: dict[str, Any], adapter) -> str:
    item_id = message.get("item_id")
    container_id = message.get("container_id")
    bound = {b["container_id"]: b for b in store.bindings(account_id, connection["connection_id"])}
    if not item_id:
        return "ignored:no_item"
    if message.get("action_type") == "deleteCard":
        xres = store.get_xres(account_id, connection["connection_id"], "card", item_id)
        if xres:
            store.table().update_item(
                Key={"pk": xres["pk"], "sk": xres["sk"]},
                UpdateExpression="SET external_deleted = :t, last_synced_at = :n",
                ExpressionAttributeValues={":t": True, ":n": now_iso()},
            )
        return "external_deleted"  # the task is kept; nothing external is ever deleted by us
    if container_id and container_id not in bound:
        return "ignored:unbound"
    adapter = adapter or store.adapter(account_id, connection)
    try:
        item = adapter.get_item(item_id)  # re-read: never trust the payload, resolves out-of-order delivery
    except ProviderError as exc:
        if exc.code == "not_found":
            return "ignored:not_found"
        raise
    binding = bound.get(item.container_id)
    if binding is None:
        return "ignored:unbound"
    ctx = SyncContext(account_id, connection, binding, adapter, "webhook")
    try:
        outcome = import_item(ctx, item, event_id=message.get("event_id"))
    except ApiError as exc:
        ctx.error(item.external_id, exc.code, exc.message)
        outcome = "error"
    if outcome in ("created", "updated", "conflict", "error") or ctx.errors:
        run = store.create_run(account_id, connection["connection_id"], binding["binding_id"], "webhook", "running")
        key = {"created": "created", "updated": "updated", "conflict": "conflicts"}.get(outcome)
        if key:
            ctx.counts[key] += 1
        _finish(ctx, run, "succeeded" if not ctx.errors else "partial", None)
    return outcome
