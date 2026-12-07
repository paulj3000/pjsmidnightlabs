"""The fixed workflow-rule catalogue: triggers, conditions, actions and their parameters.

There is no rule language. A rule is one catalogue trigger + optional exact-match conditions + one
catalogue action with validated parameters. Nothing a user supplies is ever executed: unknown
triggers, actions, condition keys and parameters are rejected with 422.

Triggers are derived from activity events (``activity.service.record_activity``) by
:func:`match_triggers`, which maps the existing activity types (agents, GitHub, QA) and the v0.4/v0.5
ones (``work.task_transitioned``, ``task.*``, ``job.*``, ``host.offline``) onto catalogue triggers and
extracts a small set of normalized *facts* (task id, host id, repository …) used by conditions and actions.
"""

from __future__ import annotations

import json
import re
from typing import Any

from notifications.store import NOTIFICATION_TYPES

ROUTES: dict = {}

# ---------------------------------------------------------------- triggers

_REPO = r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"
_BRANCH = r"^[^\s\x00-\x1f]{1,255}$"
_HOST = r"^hst_[0-9a-z]{26}$"

TRIGGERS: dict[str, dict[str, Any]] = {
    "agent.available": {
        "label": "An agent becomes available",
        "conditions": {"agent_id": r"^[A-Za-z0-9_.:-]{1,100}$"},
    },
    "github.pr_opened": {"label": "A pull request is opened", "conditions": {"repository": _REPO, "branch": _BRANCH}},
    "github.checks_passed": {"label": "Required checks pass", "conditions": {"repository": _REPO, "branch": _BRANCH}},
    "qa.execution_failed": {"label": "A QA execution fails", "conditions": {}},
    "task.dependency_completed": {"label": "A prerequisite task completes", "conditions": {}},
    "host.offline": {"label": "A host goes offline", "conditions": {"host_id": _HOST}},
    "job.failed": {
        "label": "A job fails",
        "conditions": {"agent_profile_id": r"^agp_[0-9a-z]{26}$", "host_id": _HOST},
    },
    "qa.test_passed": {"label": "A QA test passes", "conditions": {"case_id": r"^[a-z]{2,4}_[0-9a-z]{26}$"}},
    "defect.verified": {"label": "A defect is verified", "conditions": {}},
    "task.ready_for_qa": {"label": "A task becomes ready for QA", "conditions": {}},
}

# ---------------------------------------------------------------- actions

# Statuses a rule may *recommend*. Verification/completion are never recommended by a rule: they need
# an explicit user request with evidence through the task workflow.
RECOMMENDABLE_STATUSES = (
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
)

ACTIONS: dict[str, dict[str, Any]] = {
    "notify": {
        "label": "Send an in-app notification",
        "automatic": True,
        "triggers": tuple(TRIGGERS),
        "parameters": {
            "severity": {"type": "choice", "values": ("info", "warning", "critical"), "default": "warning"},
            "message": {"type": "text", "max": 300},
            "notification_type": {"type": "choice", "values": NOTIFICATION_TYPES},
        },
    },
    "recommend_transition": {
        "label": "Recommend a task status change",
        "automatic": False,
        "triggers": ("github.pr_opened", "github.checks_passed", "task.ready_for_qa", "job.failed"),
        "parameters": {"to_status": {"type": "choice", "values": RECOMMENDABLE_STATUSES, "required": True}},
    },
    "recommend_corrective_task": {
        "label": "Recommend a corrective task",
        "automatic": False,
        "triggers": ("qa.execution_failed",),
        "parameters": {},
    },
    "reevaluate_blocked": {
        "label": "Re-evaluate blocked tasks",
        "automatic": True,
        "triggers": ("task.dependency_completed", "qa.test_passed", "defect.verified"),
        "parameters": {},
    },
    "flag_jobs": {
        "label": "Flag active jobs for investigation",
        "automatic": True,
        "triggers": ("host.offline",),
        "parameters": {},
    },
    "recommend_external_update": {
        "label": "Recommend updating the linked external card",
        "automatic": False,
        "triggers": ("defect.verified", "task.ready_for_qa", "github.pr_opened"),
        "parameters": {},
    },
}
MODES = ("recommend", "automatic")
AUTOMATIC_ACTIONS = frozenset(name for name, spec in ACTIONS.items() if spec["automatic"])

DEFAULT_NOTIFICATION_TYPE = {
    "job.failed": "job.failed",
    "host.offline": "host.offline",
    "qa.execution_failed": "qa.failed",
    "task.ready_for_qa": "task.ready_for_qa",
}

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def describe() -> dict[str, Any]:
    """Public catalogue (for the rule editor)."""
    return {
        "triggers": [
            {"trigger": name, "label": spec["label"], "conditions": sorted(spec["conditions"])}
            for name, spec in TRIGGERS.items()
        ],
        "actions": [
            {
                "action": name,
                "label": spec["label"],
                "automatic_allowed": spec["automatic"],
                "triggers": list(spec["triggers"]),
                "parameters": {
                    key: {k: (list(v) if isinstance(v, tuple) else v) for k, v in p.items()}
                    for key, p in spec["parameters"].items()
                },
            }
            for name, spec in ACTIONS.items()
        ],
        "modes": list(MODES),
    }


# ---------------------------------------------------------------- validation


def validate_conditions(trigger: str, value: Any, issues: list[dict[str, str]]) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        issues.append({"field": "conditions", "issue": "must be an object"})
        return {}
    allowed = TRIGGERS.get(trigger, {}).get("conditions", {})
    out: dict[str, str] = {}
    for key, raw in value.items():
        pattern = allowed.get(key)
        if pattern is None:
            issues.append({"field": f"conditions.{str(key)[:40]}", "issue": f"not a condition of trigger {trigger}"})
            continue
        if not isinstance(raw, str) or not re.match(pattern, raw.strip()):
            issues.append({"field": f"conditions.{key}", "issue": "has an invalid format"})
            continue
        out[key] = raw.strip()
    return out


def validate_parameters(action: str, value: Any, issues: list[dict[str, str]]) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        issues.append({"field": "parameters", "issue": "must be an object"})
        return {}
    spec = ACTIONS.get(action, {}).get("parameters", {})
    out: dict[str, Any] = {}
    for key in value:
        if key not in spec:
            issues.append({"field": f"parameters.{str(key)[:40]}", "issue": f"not a parameter of action {action}"})
    for key, pspec in spec.items():
        raw = value.get(key)
        if raw is None or raw == "":
            if pspec.get("required"):
                issues.append({"field": f"parameters.{key}", "issue": "required"})
            elif "default" in pspec:
                out[key] = pspec["default"]
            continue
        if pspec["type"] == "choice":
            if raw not in pspec["values"]:
                issues.append({"field": f"parameters.{key}", "issue": "must be one of: " + ", ".join(pspec["values"])})
                continue
            out[key] = raw
        elif pspec["type"] == "text":
            if not isinstance(raw, str) or len(raw.strip()) > pspec["max"] or _CONTROL_RE.search(raw):
                issues.append({"field": f"parameters.{key}", "issue": f"must be plain text of at most {pspec['max']}"})
                continue
            out[key] = raw.strip()
    return out


def check_combination(trigger: Any, action: Any, mode: Any, issues: list[dict[str, str]]) -> None:
    if trigger not in TRIGGERS:
        issues.append({"field": "trigger", "issue": "must be one of: " + ", ".join(TRIGGERS)})
    if action not in ACTIONS:
        issues.append({"field": "action", "issue": "must be one of: " + ", ".join(ACTIONS)})
    if mode not in MODES:
        issues.append({"field": "mode", "issue": "must be one of: " + ", ".join(MODES)})
    if trigger in TRIGGERS and action in ACTIONS and trigger not in ACTIONS[action]["triggers"]:
        issues.append({"field": "action", "issue": f"{action} is not available for trigger {trigger}"})
    if mode == "automatic" and action in ACTIONS and action not in AUTOMATIC_ACTIONS:
        issues.append(
            {"field": "mode", "issue": "automatic mode is only allowed for: " + ", ".join(sorted(AUTOMATIC_ACTIONS))}
        )


# ---------------------------------------------------------------- activity -> triggers

TASK_NUMBER_RE = re.compile(r"\bTASK-(\d{1,7})\b")
DONE_TASK_STATUSES = frozenset({"verified", "completed"})
JOB_FAILED_TYPES = frozenset({"job.failed", "job.timed_out"})
# v0.4 ``work.tasks.transition_task`` records ``work.task_transitioned`` with details
# ``{task_id, key, from, to, actor_type, override}`` (project in ``project_ids``). ``task.*`` is kept for
# dry-run events and older callers.
TASK_TRANSITION_TYPES = frozenset({"work.task_transitioned"})
PR_OPENED_TYPES = frozenset(
    {"github.pull_request.opened", "github.pull_request.reopened", "github.pull_request.ready_for_review"}
)
MAPPED_TYPES = frozenset(
    {
        "agent.status_changed",
        "github.workflow_run.completed",
        "qa.test_failed",
        "qa.execution_completed",
        "qa.test_passed",
        "qa.defect_status_changed",
        "defect.verified",
        "host.offline",
    }
    | PR_OPENED_TYPES
    | JOB_FAILED_TYPES
)


def _details(event: dict[str, Any]) -> dict[str, Any]:
    details = event.get("details")
    if isinstance(details, dict):
        return details
    raw = event.get("details_json")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _str(value: Any, limit: int = 300) -> str | None:
    if value is None or isinstance(value, bool | dict | list):
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def normalize_event(event: dict[str, Any]) -> dict[str, Any]:
    """An activity item (stored or public shape) or a dry-run event -> the engine's event shape."""
    details = _details(event)
    project_ids = event.get("project_ids") or []
    if isinstance(project_ids, set | tuple):
        project_ids = sorted(project_ids)
    if not isinstance(project_ids, list):
        project_ids = []
    project_ids = [p for p in project_ids if isinstance(p, str) and p][:50]
    if isinstance(details.get("project_id"), str) and details["project_id"] not in project_ids:
        project_ids.append(details["project_id"])
    return {
        "event_id": _str(event.get("event_id"), 64) or "",
        "type": _str(event.get("type"), 100) or "",
        "title": _str(event.get("title"), 300) or "",
        "project_ids": project_ids,
        "repo_name": _str(event.get("repo_name"), 201),
        "agent_id": _str(event.get("agent_id"), 100),
        "origin": _str(event.get("origin"), 20),
        "details": details,
    }


def _task_facts(base: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    return {
        **base,
        "task_id": _str(d.get("task_id")),
        "task_key": _str(d.get("task_key") or d.get("key")),
        "project_id": _str(d.get("project_id")) or (base["project_ids"][0] if base["project_ids"] else None),
    }


def match_triggers(event: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Catalogue triggers fired by one normalized event, each with its extracted facts."""
    etype = event.get("type") or ""
    d = event.get("details") or {}
    base = {"project_ids": event.get("project_ids") or [], "title": event.get("title") or ""}
    out: list[tuple[str, dict[str, Any]]] = []

    if etype == "agent.status_changed" and d.get("to") == "idle":
        out.append(("agent.available", {**base, "agent_id": event.get("agent_id")}))
    elif etype in PR_OPENED_TYPES:
        number = d.get("number")
        facts = {
            **base,
            "repository": event.get("repo_name"),
            "branch": _str(d.get("head_ref"), 255),
            "pr_number": number if isinstance(number, int) and not isinstance(number, bool) else None,
        }
        out.append(("github.pr_opened", facts))
    elif etype == "github.workflow_run.completed" and d.get("conclusion") == "success":
        facts = {**base, "repository": event.get("repo_name"), "branch": _str(d.get("branch"), 255)}
        out.append(("github.checks_passed", facts))
    elif etype == "qa.test_failed":
        facts = {**base, "case_id": _str(d.get("case_id")), "run_id": _str(d.get("run_id"))}
        out.append(("qa.execution_failed", facts))
    elif etype == "qa.execution_completed":
        counts = d.get("counts") if isinstance(d.get("counts"), dict) else {}
        try:
            failed, passed = int(counts.get("failed") or 0), int(counts.get("passed") or 0)
        except (TypeError, ValueError):
            failed, passed = 0, 0
        facts = {**base, "run_id": _str(d.get("run_id"))}
        if failed > 0:
            out.append(("qa.execution_failed", facts))
        elif passed > 0:
            out.append(("qa.test_passed", facts))
    elif etype == "qa.test_passed":
        out.append(("qa.test_passed", {**base, "case_id": _str(d.get("case_id")), "run_id": _str(d.get("run_id"))}))
    elif (etype == "qa.defect_status_changed" and d.get("to") == "verified") or etype == "defect.verified":
        facts = {**base, "defect_id": _str(d.get("defect_id")), "defect_key": _str(d.get("key"))}
        out.append(("defect.verified", facts))
    elif etype in TASK_TRANSITION_TYPES or etype.startswith("task."):
        to = d.get("to") or d.get("status")
        facts = _task_facts(base, d)
        if to == "ready_for_qa" or etype == "task.ready_for_qa":
            out.append(("task.ready_for_qa", facts))
        if to in DONE_TASK_STATUSES or etype in ("task.completed", "task.verified"):
            out.append(("task.dependency_completed", facts))
    elif etype == "host.offline":
        out.append(("host.offline", {**base, "host_id": _str(d.get("host_id"))}))
    elif etype in JOB_FAILED_TYPES:
        facts = {
            **_task_facts(base, d),
            "job_id": _str(d.get("job_id")),
            "agent_profile_id": _str(d.get("agent_profile_id")),
            "host_id": _str(d.get("host_id")),
        }
        out.append(("job.failed", facts))
    return out


def maps_to_trigger(activity_type: str | None) -> bool:
    """Cheap pre-check so most activity (messages, pushes, heartbeats) never loads any rule."""
    t = activity_type or ""
    return t in MAPPED_TYPES or t in TASK_TRANSITION_TYPES or t.startswith("task.")


def conditions_match(conditions: dict[str, str], facts: dict[str, Any]) -> bool:
    return all(facts.get(key) == value for key, value in (conditions or {}).items())


def task_number(text: str | None) -> int | None:
    match = TASK_NUMBER_RE.search(text or "")
    return int(match.group(1)) if match else None
