"""Stored notifications derived from activity events that no subsystem notifies about directly.

Called fail-safe from ``activity.service.record_activity`` after the event is committed. Only a small, fixed
mapping; types that already have a direct producer (``job.*`` from execution, ``host.offline`` from host health,
``budget.*`` from the budget workstream) are deliberately not mapped here, so nothing is notified twice.

=================================================  ======================  ==========
activity                                           notification            severity
=================================================  ======================  ==========
``agent.status_changed`` to ``failed``             ``agent.failed``        critical
``github.workflow_run.completed`` failure/timeout  ``github.check_failed`` warning
``qa.defect_created`` with severity ``critical``   ``defect.critical``     critical
``work.task_transitioned`` to ``blocked``          ``task.blocked``        warning
``work.task_transitioned`` to ``ready_for_qa``     ``task.ready_for_qa``   info
``<provider>.sync.conflict`` / ``.sync.status_not_applied``  ``sync.failed``  warning
=================================================  ======================  ==========

Every derived notification carries an idempotency key built from the activity event id, so a replay of the
same event never notifies twice. Events caused by a workflow rule are skipped (a rule's own ``notify`` action
decides what to tell the user).
"""

from __future__ import annotations

import json
from typing import Any

from . import store

FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})


def _details(item: dict[str, Any]) -> dict[str, Any]:
    try:
        parsed = json.loads(item.get("details_json") or "{}")
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def derive(item: dict[str, Any]) -> tuple[str, str, str | None] | None:
    """(notification type, severity, link) for an activity item, or None."""
    etype = str(item.get("type") or "")
    d = _details(item)
    project_ids = item.get("project_ids") or []
    project_id = sorted(project_ids)[0] if len(project_ids) == 1 else None
    if etype == "agent.status_changed" and d.get("to") == "failed":
        return "agent.failed", "critical", f"/agents/{item['agent_id']}" if item.get("agent_id") else None
    if etype == "github.workflow_run.completed" and d.get("conclusion") in FAILED_CONCLUSIONS:
        return "github.check_failed", "warning", item.get("url")
    if etype == "qa.defect_created" and d.get("severity") == "critical":
        link = f"/qa/defects/{d['defect_id']}?project={project_id}" if d.get("defect_id") and project_id else None
        return "defect.critical", "critical", link
    if etype == "work.task_transitioned" and d.get("task_id") and project_id:
        link = f"/tasks/{d['task_id']}?project={project_id}"
        if d.get("to") == "blocked":
            return "task.blocked", "warning", link
        if d.get("to") == "ready_for_qa":
            return "task.ready_for_qa", "info", link
    if etype.endswith(".sync.conflict") or etype.endswith(".sync.status_not_applied"):
        return "sync.failed", "warning", "/integrations/conflicts"
    return None


def notify_for(account_id: str, item: dict[str, Any]) -> dict[str, Any] | None:
    if item.get("origin") == "rule":
        return None
    derived = derive(item)
    if derived is None:
        return None
    ntype, severity, link = derived
    project_ids = item.get("project_ids") or []
    return store.notify(
        account_id,
        ntype,
        severity,
        item.get("title") or ntype,
        body=item.get("summary"),
        project_id=sorted(project_ids)[0] if len(project_ids) == 1 else None,
        link=link,
        idempotency_key=f"activity:{item.get('event_id')}:{ntype}",
        origin="system",
    )
