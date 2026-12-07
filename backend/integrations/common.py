"""Shared enums and ids of the Universal Integration Engine."""

from __future__ import annotations

import re
from typing import Any

from shared.errors import not_found
from shared.ids import ulid

PROVIDERS = ("trello", "github_issues")
CONNECTION_STATUSES = ("active", "error", "revoked", "disconnected")
SYNC_TYPES = ("initial", "incremental", "webhook", "manual", "reconcile", "export")
SYNC_STATUSES = ("queued", "running", "succeeded", "partial", "failed")
CONFLICT_STATUSES = ("open", "resolved")
CONFLICT_RESOLUTIONS = ("keep_midnight_labs", "keep_external", "dismiss")

# Field ownership: who is the source of truth for a mapped field. There is no
# "last write wins": a field owned by one side is only ever written by that side,
# and a ``shared`` field that changed on both sides since the last sync becomes a
# SynchronizationConflict for a user to resolve.
OWNERS = ("external", "midnight_labs", "shared", "none")
SYNC_FIELDS = ("title", "description", "status", "due_date", "labels", "assignees")
DEFAULT_FIELD_OWNERSHIP = {
    "title": "external",
    "description": "external",
    "status": "none",  # status sync is off until the project chooses a policy
    "due_date": "external",
    "labels": "external",
    "assignees": "none",
}
# Midnight Labs always owns: execution history, QA evidence, verification, dependencies.
STATUS_SYNC_POLICIES = ("none", "import_only", "export_verified_only")

ID_PREFIXES = {"connection": "int", "binding": "bnd", "conflict": "cfl", "sync": "syn"}
_ID_RES = {kind: re.compile(rf"^{prefix}_[0-9a-z]{{26}}$") for kind, prefix in ID_PREFIXES.items()}
EXTERNAL_ID_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")


def new_id(kind: str) -> str:
    return f"{ID_PREFIXES[kind]}_{ulid().lower()}"


def is_id(kind: str, value: Any) -> bool:
    return isinstance(value, str) and bool(_ID_RES[kind].match(value))


def check_id(kind: str, value: Any, label: str | None = None) -> str:
    if not is_id(kind, value):
        raise not_found(f"{label or kind.capitalize()} not found.")
    return value
