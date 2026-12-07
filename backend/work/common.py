"""Shared building blocks for the Task Manager: ids, enums, the default workflow and project scoping.

Generic validators, paging and optimistic-concurrency helpers are reused from
``qa.common`` (they take explicit partition keys and never trust client input).
"""

from __future__ import annotations

import re
from typing import Any

from qa.common import (  # noqa: F401  (re-exported for the work modules)
    MAX_ITEMS_LOADED,
    REPO_FULL_NAME_RE,
    SHA_RE,
    TAG_RE,
    Issues,
    attr,
    body_object,
    branch,
    check_expected,
    choice,
    clean,
    expected_version,
    get_item,
    integer,
    load_all,
    metadata,
    must_get,
    percentage,
    query_page,
    require_project,
    sha,
    string_list,
    table_name,
    text,
    transact,
    url,
    values,
    versioned_update,
)
from shared.errors import not_found
from shared.ids import ulid

from .keys import work_partition

# ---------------------------------------------------------------- tasks

TASK_TYPES = (
    "feature",
    "bug",
    "defect",
    "enhancement",
    "refactoring",
    "technical_debt",
    "documentation",
    "infrastructure",
    "security",
    "testing",
    "research",
    "integration",
    "release",
    "maintenance",
)
TASK_PRIORITIES = ("critical", "high", "medium", "low", "backlog")
TASK_SEVERITIES = ("critical", "high", "medium", "low", "informational")
TASK_STATUSES = (
    "backlog",
    "planning",
    "ready_for_development",
    "assigned",
    "in_development",
    "blocked",
    "code_review",
    "integration",
    "ready_for_qa",
    "qa_in_progress",
    "qa_failed",
    "verified",
    "completed",
    "cancelled",
    "archived",
)
# Statuses in which a task counts as "done" for dependency purposes.
DONE_STATUSES = frozenset({"verified", "completed"})
CLOSED_STATUSES = frozenset({"completed", "cancelled", "archived"})
OPEN_STATUSES = frozenset(s for s in TASK_STATUSES if s not in CLOSED_STATUSES)
# Statuses that represent active development work; entering one requires prerequisites to be done.
WORK_STATUSES = frozenset({"assigned", "in_development", "code_review", "integration"})

# Default workflow: allowed transitions. A project policy may *remove* edges or
# relax the completion rule (see ``settings``), never add arbitrary ones.
TRANSITIONS: dict[str, frozenset[str]] = {
    "backlog": frozenset({"planning", "ready_for_development", "cancelled", "archived"}),
    "planning": frozenset({"backlog", "ready_for_development", "blocked", "cancelled"}),
    "ready_for_development": frozenset({"planning", "assigned", "in_development", "blocked", "cancelled"}),
    "assigned": frozenset({"ready_for_development", "in_development", "blocked", "cancelled"}),
    "in_development": frozenset({"assigned", "blocked", "code_review", "integration", "ready_for_qa", "cancelled"}),
    "blocked": frozenset(
        {"planning", "ready_for_development", "assigned", "in_development", "code_review", "integration", "cancelled"}
    ),
    "code_review": frozenset({"in_development", "integration", "ready_for_qa", "blocked", "cancelled"}),
    "integration": frozenset({"in_development", "code_review", "ready_for_qa", "blocked", "cancelled"}),
    "ready_for_qa": frozenset({"qa_in_progress", "in_development", "blocked", "cancelled"}),
    "qa_in_progress": frozenset({"qa_failed", "verified", "ready_for_qa", "blocked"}),
    "qa_failed": frozenset({"in_development", "assigned", "ready_for_development", "cancelled"}),
    "verified": frozenset({"completed", "qa_failed", "in_development"}),
    "completed": frozenset({"in_development", "ready_for_development", "archived"}),  # reopen
    "cancelled": frozenset({"backlog", "archived"}),
    "archived": frozenset({"backlog"}),  # restore
}

# Who may cause a transition. Only an authenticated *user* may verify or complete a task:
# an agent report, a GitHub event (PR opened/merged, workflow passed) or a sync never verifies.
USER_ONLY_TARGETS = frozenset({"verified", "completed"})

# ---------------------------------------------------------------- requirements

REQUIREMENT_TYPES = (
    "business",
    "functional",
    "nonfunctional",
    "technical",
    "security",
    "performance",
    "accessibility",
    "user_experience",
)
REQUIREMENT_STATUSES = (
    "draft",
    "proposed",
    "approved",
    "in_development",
    "implemented",
    "awaiting_verification",
    "verified",
    "rejected",
    "deferred",
    "archived",
)
REQUIREMENT_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"proposed", "approved", "rejected", "deferred", "archived"}),
    "proposed": frozenset({"draft", "approved", "rejected", "deferred"}),
    "approved": frozenset({"in_development", "deferred", "rejected", "proposed"}),
    "in_development": frozenset({"implemented", "approved", "deferred"}),
    "implemented": frozenset({"awaiting_verification", "in_development"}),
    "awaiting_verification": frozenset({"verified", "in_development"}),
    "verified": frozenset({"in_development", "archived"}),  # reopen when a defect is found
    "rejected": frozenset({"draft", "archived"}),
    "deferred": frozenset({"proposed", "approved", "archived"}),
    "archived": frozenset({"draft"}),
}
# Fields whose change creates a new immutable RequirementVersion.
REQUIREMENT_CONTENT_FIELDS = (
    "title",
    "description",
    "business_justification",
    "acceptance_criteria",
    "type",
    "priority",
)

# ---------------------------------------------------------------- milestones / dependencies

MILESTONE_STATUSES = ("planned", "active", "completed", "cancelled")
DEPENDENCY_TYPES = ("prerequisite", "blocks", "related")
# Only these edge types gate a task: "A prerequisite B" and "B blocks A" both mean A waits for B.
GATING_DEPENDENCY_TYPES = frozenset({"prerequisite", "blocks"})
MAX_DEPENDENCIES_PER_TASK = 50
MAX_SUBTASK_DEPTH = 5

# ---------------------------------------------------------------- ids

ID_PREFIXES = {
    "task": "tsk",
    "comment": "tcm",
    "requirement": "req",
    "milestone": "ms",
    "view": "tvw",
}
_ID_RES = {kind: re.compile(rf"^{prefix}_[0-9a-z]{{26}}$") for kind, prefix in ID_PREFIXES.items()}
TASK_NUMBER_RE = re.compile(r"\bTASK-(\d{1,7})\b")
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.:/+#-]{0,49}$")
DEVELOPER_RE = re.compile(r"^[^\x00-\x1f]{1,120}$")


def new_id(kind: str) -> str:
    return f"{ID_PREFIXES[kind]}_{ulid().lower()}"


def is_id(kind: str, value: Any) -> bool:
    return isinstance(value, str) and bool(_ID_RES[kind].match(value))


def check_id(kind: str, value: Any, label: str | None = None) -> str:
    """Validate an id from a path; unknown shapes are reported as not found (no oracle)."""
    if not is_id(kind, value):
        raise not_found(f"{label or kind.capitalize()} not found.")
    return value


def work_pk(account_id: str, project_id: str) -> str:
    """Partition for a project's work data. Verifies the project belongs to the account."""
    require_project(account_id, project_id)
    return work_partition(account_id, project_id)


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())
