"""Thin, monkeypatchable wrappers around the services rules read from or act through.

The engine never touches another module's storage directly except for the bounded job lookup and the
additive ``investigation_flag`` attribute below. Task changes always go through ``work.tasks`` (with the
*user* who applied the recommendation as actor), corrective tasks through ``work.corrective``.
When a v0.4 function is not available in this deployment the wrapper raises ``409 not_available``.
"""

from __future__ import annotations

import importlib
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from execution.common import LEASED_STATUSES
from execution.keys import JOB, jobs_partition
from shared import db
from shared.errors import ApiError
from shared.timeutil import now_iso

MAX_JOBS_SCANNED = 1000  # bounded read of one account's job partition
MAX_FLAGGED = 50


def _fn(module: str, name: str):
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:  # pragma: no cover - module always exists in this repository
        raise ApiError(409, "not_available", "This action is not available yet.") from exc
    fn = getattr(mod, name, None)
    if not callable(fn):
        raise ApiError(409, "not_available", "This action is not available yet.")
    return fn


def get_task(account_id: str, project_id: str, task_id: str) -> dict[str, Any]:
    return _fn("work.tasks", "get_task")(account_id, project_id, task_id)


def load_tasks(account_id: str, project_id: str) -> list[dict[str, Any]]:
    return _fn("work.tasks", "load_tasks")(account_id, project_id)


def transition_task(account_id: str, project_id: str, task_id: str, to: str, actor: str, *, reason: str) -> dict:
    """Always ``actor_type="user"``: only called when a signed-in user applies a recommendation."""
    return _fn("work.tasks", "transition_task")(
        account_id, project_id, task_id, to, actor, actor_type="user", reason=reason
    )


def unsatisfied(account_id: str, project_id: str, task_id: str) -> list[dict[str, Any]]:
    return _fn("work.dependencies", "unsatisfied")(account_id, project_id, task_id)


def create_corrective_task(account_id: str, project_id: str, defect_id: str, actor: str) -> dict[str, Any]:
    """``work.corrective.create_corrective_task(account_id, project_id, defect_id, payload, actor)`` returns
    ``(task, created)``; normalised here to ``{"task": ..., "created": ...}``. Idempotent per defect."""
    result = _fn("work.corrective", "create_corrective_task")(account_id, project_id, defect_id, {}, actor)
    if isinstance(result, tuple):
        task, created = result
        return {"task": task, "created": bool(created)}
    return result if isinstance(result, dict) else {}


def execution_defect_ids(account_id: str, project_id: str, run_id: str, case_id: str) -> list[str]:
    """Defects logged from one QA execution (``EXEC#<run>#<case>.defect_ids``), newest last. One bounded read."""
    from qa.common import get_item, is_id
    from qa.keys import EXEC, qa_partition

    if not is_id("run", run_id) or not is_id("case", case_id):
        return []
    item = get_item(qa_partition(account_id, project_id), f"{EXEC}{run_id}#{case_id}", consistent=True)
    if not item or item.get("account_id", account_id) != account_id:
        return []
    return [d for d in item.get("defect_ids") or [] if isinstance(d, str)]


def active_jobs_for_host(account_id: str, host_id: str) -> list[dict[str, Any]]:
    """Leased jobs on ``host_id`` (bounded query of the account's job partition)."""
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(jobs_partition(account_id)) & Key("sk").begins_with(JOB),
    }
    found: list[dict[str, Any]] = []
    seen = 0
    while seen < MAX_JOBS_SCANNED:
        resp = table.query(**kwargs)
        for item in resp.get("Items", []):
            seen += 1
            if (
                item.get("account_id", account_id) == account_id
                and item.get("host_id") == host_id
                and item.get("status") in LEASED_STATUSES
            ):
                found.append(item)
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return found[:MAX_FLAGGED]


def flag_job(account_id: str, job_id: str, reason: str, by: str) -> bool:
    """Add an ``investigation_flag`` to a job. Changes no status and no version (additive attribute)."""
    try:
        db.platform_table().update_item(
            Key={"pk": jobs_partition(account_id), "sk": JOB + job_id},
            UpdateExpression="SET investigation_flag = :f",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeValues={":f": {"at": now_iso(), "reason": reason[:300], "by": by[:200]}},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True
