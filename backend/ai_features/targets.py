"""Target resolution for AI recommendations: read the CURRENT version of a resource a recommendation acts on, always
keyed by the authenticated account (never another tenant: every getter below re-checks the account). Used to bind
approvals to resource versions and to invalidate them when a resource changes (spec section 25)."""

from __future__ import annotations

from typing import Any

from shared.errors import ApiError


def _version(item: dict[str, Any] | None) -> int | None:
    if not item:
        return None
    return int(item.get("version", 1))


def current_version(account_id: str, project_id: str | None, target: dict[str, Any]) -> int | None:
    """The target's current version, or None when it does not exist in this account (or cannot be re-read)."""
    ttype = target.get("type")
    tid = target.get("id")
    pid = target.get("project_id") or project_id
    try:
        if ttype == "task" and pid:
            from work.tasks import get_task

            return _version(get_task(account_id, pid, tid, consistent=True))
        if ttype == "project":
            from projects.service import _get_item

            return _version(_get_item(account_id, tid, consistent=True))
        if ttype == "requirement" and pid:
            from work import common as wc
            from work.requirements import get_requirement_item

            item = get_requirement_item(wc.work_pk(account_id, pid), tid, consistent=True)
            return _version(item) if item.get("account_id") == account_id else None
        if ttype == "job":
            from execution.jobstore import get_job

            return _version(get_job(account_id, tid, consistent=True))
        if ttype == "agent_profile":
            from execution.profiles import get_agent_profile

            return _version(get_agent_profile(account_id, tid, consistent=True))
        if ttype == "defect" and pid:
            from qa import common as qc
            from qa.defects import _get_defect

            item = _get_defect(qc.project_pk(account_id, pid), tid, consistent=True)
            return _version(item) if item.get("account_id") == account_id else None
        if ttype == "qa_plan" and pid:
            from qa import common as qc
            from qa.plans import get_plan_item

            return _version(get_plan_item(account_id, qc.project_pk(account_id, pid), tid, consistent=True))
    except ApiError:
        return None
    return None  # unknown type with a captured version: fail closed (treated as drifted)


def exists(account_id: str, project_id: str | None, target: dict[str, Any]) -> bool:
    return current_version(account_id, project_id, target) is not None
