"""Apply executors of the Recommendation Center (v0.6, spec section 25).

An executor turns ONE approved recommendation into ONE call of the platform's existing code path, in-process, with
the approving user as the actor. The recommendation's ``action.params`` are model-produced DATA: every executor
copies only an allowlist of fields into the existing function, which validates them again exactly as it validates
a user's request (tenant checks, WIP limits, versions, workflow rules). Nothing here approves or dispatches an
execution job, changes Orchestrator or integration settings, or calls an external service.

Support matrix (``SUPPORT``; docs/ai/recommendations.md):

=================  ======================  ==========================================================================
kind               action.type             effect
=================  ======================  ==========================================================================
task               create_task             ``work.tasks.create_task`` -- a draft task in ``backlog``
requirement        create_requirement      ``work.requirements.create_requirement`` -- a ``draft`` requirement
priority_change    set_priority            ``work.tasks.update_task`` (priority, expected_version)
agent_assignment   assign_agent            ``work.tasks.update_task`` (assigned_agent_id = the profile's reporting
                                           agent); never creates or dispatches a job
project_status     set_status              ``projects.service.update_project`` (status, expected_version)
cancellation       cancel_task             ``work.tasks.transition_task`` -> ``cancelled`` (workflow rules apply)
cancellation       cancel_job              ``execution.jobs.cancel_job`` (existing cancel rules: a leased job is only
                                           *requested* to stop by its host)
execution_job      create_job              ``execution.jobs.create_job`` -- a ``draft`` job; a person must submit
                                           and approve it in the Orchestrator (gates untouched)
qa_plan            create_plan             ``qa.plans.create_plan`` -- a ``draft`` plan
defect             create_defect           ``qa.defects.create_defect``
regression_tests   create_regression_plan  ``qa.plans.create_plan`` -- a ``draft`` regression plan of existing cases
qa_plan            create_test_cases       v0.7: ``qa.cases.create_case`` -- AI-drafted cases (tagged, no result)
qa_plan            create_plan_with_cases  v0.7: a ``draft`` plan + AI-drafted cases (``ai_features._qa_executors``)
report             record_report           no platform change (the report is the recommendation itself)
report             notify_owner            ``notifications.store.notify`` (in-app notification)
external_sync      (any)                   refused: external writes disabled -> ``external_write_disabled``;
                                           enabled -> ``executor_not_supported`` (v0.6: the AI API has no access
                                           to integration credentials or the integration queue)
=================  ======================  ==========================================================================
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from shared.errors import ApiError

_PERM_USER = "Signed-in account user (approver)"


@dataclass(frozen=True)
class Op:
    kind: str
    op: str
    label: str
    permissions: tuple[str, ...]
    needs_project: bool = True
    target: str | None = None  # required target type
    run: Callable[[str, dict[str, Any], str], dict[str, Any]] | None = None
    describe: Callable[[dict[str, Any]], list[str]] | None = None


def _refuse(code: str, message: str, status: int = 409) -> ApiError:
    return ApiError(status, code, message)


def _plain(value: Any) -> Any:
    """DynamoDB values -> what the platform's services expect: Decimal becomes int when integral, float otherwise."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _params(item: dict[str, Any]) -> dict[str, Any]:
    return dict(_plain((item.get("action") or {}).get("params") or {}))


def _pick(params: dict[str, Any], allowed: tuple[str, ...]) -> dict[str, Any]:
    return {k: params[k] for k in allowed if k in params and params[k] is not None}


def _target(item: dict[str, Any], ttype: str) -> dict[str, Any]:
    for t in item.get("targets") or []:
        if t.get("type") == ttype:
            return t
    raise _refuse("executor_invalid_action", f"This recommendation names no {ttype} to act on.", 422)


def _note(item: dict[str, Any]) -> str:
    return f"AI recommendation {item.get('recommendation_id')}"


def _created(kind: str, entity_id: str | None, **extra: Any) -> dict[str, Any]:
    return {"created": [{"type": kind, "id": entity_id, **{k: v for k, v in extra.items() if v is not None}}]}


def _updated(kind: str, entity_id: str | None, **extra: Any) -> dict[str, Any]:
    return {"updated": [{"type": kind, "id": entity_id, **{k: v for k, v in extra.items() if v is not None}}]}


# ---------------------------------------------------------------- work items

TASK_FIELDS = (
    "title",
    "description",
    "type",
    "priority",
    "severity",
    "subsystem",
    "component",
    "labels",
    "acceptance_criteria",
    "requirement_ids",
    "repository",
    "estimate_hours",
)


def _create_task(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from work.tasks import create_task

    params = _params(item)
    payload = _pick(params, TASK_FIELDS)
    payload["status"] = "backlog"  # always a draft: never straight into development
    task = create_task(account_id, item["project_id"], payload, actor, source="user")
    return _created("task", task.get("task_id"), key=task.get("key"), status=task.get("status"))


def _check_create_task(item: dict[str, Any]) -> None:
    params = _params(item)
    if params.get("status") not in (None, "backlog"):
        raise _refuse("executor_invalid_action", "AI can only propose draft (backlog) tasks.", 422)
    if params.get("assigned_agent_id"):
        raise _refuse("executor_invalid_action", "Assignment is a separate agent_assignment recommendation.", 422)
    if not isinstance(params.get("title"), str) or not params["title"].strip():
        raise _refuse("executor_invalid_action", "A task needs a title.", 422)


REQUIREMENT_FIELDS = ("title", "description", "business_justification", "acceptance_criteria", "type", "priority")


def _create_requirement(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from work.requirements import create_requirement

    payload = _pick(_params(item), REQUIREMENT_FIELDS)
    req = create_requirement(account_id, item["project_id"], payload, actor)
    return _created("requirement", req.get("requirement_id"), key=req.get("key"), status=req.get("status"))


def _set_priority(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from work.tasks import update_task

    target = _target(item, "task")
    payload: dict[str, Any] = {"priority": _params(item).get("priority")}
    if target.get("version") is not None:
        payload["expected_version"] = int(target["version"])
    task = update_task(account_id, item["project_id"], target["id"], payload, actor)
    return _updated("task", target["id"], key=task.get("key"), priority=task.get("priority"))


def _check_priority(item: dict[str, Any]) -> None:
    from work.common import TASK_PRIORITIES

    if _params(item).get("priority") not in TASK_PRIORITIES:
        raise _refuse("executor_invalid_action", "priority must be one of: " + ", ".join(TASK_PRIORITIES), 422)


def _resolve_agent(account_id: str, item: dict[str, Any]) -> str:
    """The reporting agent id an assignment sets: given directly, or the agent profile's linked reporting agent."""
    from execution.profiles import find_agent_profile
    from shared.ids import AGENT_ID_RE

    params = _params(item)
    agent_id = params.get("assigned_agent_id")
    if isinstance(agent_id, str) and AGENT_ID_RE.match(agent_id):
        return agent_id
    profile_id = params.get("agent_profile_id")
    profile = find_agent_profile(account_id, profile_id) if isinstance(profile_id, str) else None
    if profile is None:
        raise _refuse("executor_invalid_action", "The recommended agent profile does not exist.", 422)
    if not profile.get("enabled", True):
        raise _refuse("agent_profile_disabled", "The recommended agent profile is disabled.")
    allowed = list(profile.get("project_ids") or [])
    if allowed and item.get("project_id") not in allowed:
        raise _refuse("agent_profile_not_allowed", "The agent profile is not allowed on this project.")
    reporting = profile.get("reporting_agent_id")
    if not reporting:
        raise _refuse(
            "agent_profile_unlinked",
            "The agent profile has no linked reporting agent, so the task cannot record it as assignee. Link one in "
            "the Orchestrator or use an execution job recommendation (created as a draft for your approval).",
        )
    return str(reporting)


def _assign_agent(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from work.tasks import update_task

    target = _target(item, "task")
    payload: dict[str, Any] = {"assigned_agent_id": _resolve_agent(account_id, item)}
    if target.get("version") is not None:
        payload["expected_version"] = int(target["version"])
    task = update_task(account_id, item["project_id"], target["id"], payload, actor)
    return _updated(
        "task",
        target["id"],
        key=task.get("key"),
        assigned_agent_id=task.get("assigned_agent_id"),
        agent_profile_id=_params(item).get("agent_profile_id"),
    )


def _check_assign(item: dict[str, Any]) -> None:
    params = _params(item)
    if not params.get("agent_profile_id") and not params.get("assigned_agent_id"):
        raise _refuse("executor_invalid_action", "An assignment needs agent_profile_id or assigned_agent_id.", 422)


def _set_project_status(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from projects.service import update_project

    target = _target(item, "project")
    if target["id"] != item.get("project_id"):
        raise _refuse("executor_invalid_action", "A status change must target the recommendation's project.", 422)
    payload: dict[str, Any] = {"status": _params(item).get("status")}
    if target.get("version") is not None:
        payload["expected_version"] = int(target["version"])
    project = update_project(account_id, target["id"], payload, actor)
    return _updated("project", target["id"], status=project.get("status"))


def _check_project_status(item: dict[str, Any]) -> None:
    from projects.service import PROJECT_STATUSES

    status = _params(item).get("status")
    if status not in PROJECT_STATUSES:
        raise _refuse("executor_invalid_action", "status must be a project status.", 422)
    if status == "archived" and item.get("impact") not in ("high", "irreversible"):
        raise _refuse("executor_invalid_action", "Archiving a project must be proposed as a high-impact action.", 422)


def _cancel_task(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from work.tasks import transition_task

    target = _target(item, "task")
    reason = str(_params(item).get("reason") or "")[:500] or _note(item)
    task = transition_task(
        account_id,
        item["project_id"],
        target["id"],
        "cancelled",
        actor,
        reason=reason,
        expected_version=int(target["version"]) if target.get("version") is not None else None,
    )
    return _updated("task", target["id"], key=task.get("key"), status=task.get("status"))


def _cancel_job(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from execution.jobs import cancel_job

    target = _target(item, "job")
    reason = str(_params(item).get("reason") or "")[:500] or _note(item)
    job = cancel_job(account_id, target["id"], {"reason": reason}, actor)
    return _updated("job", target["id"], status=job.get("status"), cancel_requested=job.get("cancel_requested"))


# ---------------------------------------------------------------- orchestrator (draft only)

JOB_FIELDS = ("agent_profile_id", "template_id", "prompt", "base_branch", "target_branch", "repository", "priority")


def _create_job(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from execution.jobs import create_job

    target = _target(item, "task")
    payload = _pick(_params(item), JOB_FIELDS)
    job = create_job(account_id, item["project_id"], target["id"], payload, actor)
    # Deliberately NOT submitted, approved or dispatched: the job stays a draft until a person submits it, and the
    # Orchestrator's approval, remote-execution, WIP, budget and emergency-stop gates then apply as for any job.
    return {
        **_created("job", job.get("job_id"), status=job.get("status"), task_id=target["id"]),
        "note": "Created as a draft job. Submit and approve it in the Orchestrator to run it.",
    }


def _check_job(item: dict[str, Any]) -> None:
    if not isinstance(_params(item).get("agent_profile_id"), str):
        raise _refuse("executor_invalid_action", "An execution job needs an agent_profile_id.", 422)


# ---------------------------------------------------------------- QA (drafts)

PLAN_FIELDS = (
    "name",
    "description",
    "priority",
    "subsystem",
    "feature",
    "acceptance_criteria",
    "prerequisites",
    "target_release",
)
DEFECT_FIELDS = (
    "title",
    "description",
    "severity",
    "priority",
    "environment",
    "reproduction_steps",
    "expected_behavior",
    "actual_behavior",
    "affected_version",
    "tags",
)


def _suggested_cases(params: dict[str, Any], description: Any) -> str | None:
    """Suggested case ids are written into the draft plan's description, not linked: linking cases uses DynamoDB
    BatchWriteItem, which the AI API role deliberately does not have (v0.6). The owner adds them in the QA Manager."""
    cases = [str(c)[:64] for c in params.get("case_ids") or [] if isinstance(c, str)][:50]
    text = str(description or "")
    if cases:
        text = (
            (text + "\n\n" if text else "") + "Suggested test cases (add them in the QA Manager): " + ", ".join(cases)
        )
    return text[:5000] or None


def _plan(account_id: str, item: dict[str, Any], actor: str, payload: dict[str, Any]) -> dict[str, Any]:
    from qa.plans import create_plan

    params = _params(item)
    payload["description"] = _suggested_cases(params, payload.get("description"))
    if payload["description"] is None:
        payload.pop("description")
    payload["status"] = "draft"
    plan = create_plan(account_id, item["project_id"], payload, actor)
    out = _created("qa_plan", plan.get("plan_id"), status=plan.get("status"))
    if params.get("case_ids"):
        out["note"] = "Draft plan created; the suggested test cases are listed in its description for you to add."
    return out


def _create_plan(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    return _plan(account_id, item, actor, _pick(_params(item), PLAN_FIELDS))


def _create_regression_plan(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    payload = _pick(_params(item), ("name", "description", "priority", "target_release"))
    name = str(payload.get("name") or item.get("title") or "Regression tests")
    payload["name"] = (name if name.lower().startswith("regression") else f"Regression: {name}")[:200]
    return _plan(account_id, item, actor, payload)


def _create_defect(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from qa.defects import create_defect

    payload = _pick(_params(item), DEFECT_FIELDS)
    defect = create_defect(account_id, item["project_id"], payload, actor)
    return _created("defect", defect.get("defect_id"), key=defect.get("key"), status=defect.get("status"))


# ---------------------------------------------------------------- reports


def _record_report(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    return {"note": "Report filed; no platform change was made."}


def _notify_owner(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from notifications.store import notify

    note = notify(
        account_id,
        "ai.recommendation",
        "info",
        str(item.get("title") or "AI report")[:200],
        body=str(item.get("summary") or "")[:1000] or None,
        project_id=item.get("project_id"),
        link=f"/ai/recommendations/{item.get('recommendation_id')}",
        dedupe_key=str(item.get("recommendation_id")),
    )
    return {"created": [{"type": "notification", "id": (note or {}).get("notification_id")}]}


# ---------------------------------------------------------------- registry


class _Safe(dict):
    def __missing__(self, key: str) -> str:
        return "?"


def _fmt(template: str, item: dict[str, Any]) -> str:
    values = _Safe({k: str(v)[:200] for k, v in _params(item).items() if isinstance(v, str | int | float)})
    values["title"] = str(item.get("title") or "")[:200]
    targets = item.get("targets") or []
    values["target"] = ", ".join(f"{t.get('type')} {t.get('label') or t.get('id')}" for t in targets[:3]) or "-"
    return template.format_map(values)


_OPS: list[Op] = [
    Op("task", "create_task", "Create a draft task", (_PERM_USER, "Task create (project)"), run=_create_task),
    Op(
        "requirement",
        "create_requirement",
        "Create a draft requirement",
        (_PERM_USER, "Requirement create (project)"),
        run=_create_requirement,
    ),
    Op(
        "priority_change",
        "set_priority",
        "Change a task's priority",
        (_PERM_USER, "Task edit (project)"),
        target="task",
        run=_set_priority,
    ),
    Op(
        "agent_assignment",
        "assign_agent",
        "Assign a task to an agent",
        (_PERM_USER, "Task edit (project)", "WIP limits of the project still apply"),
        target="task",
        run=_assign_agent,
    ),
    Op(
        "project_status",
        "set_status",
        "Change the project status",
        (_PERM_USER, "Project edit"),
        target="project",
        run=_set_project_status,
    ),
    Op(
        "cancellation",
        "cancel_task",
        "Cancel a task",
        (_PERM_USER, "Task workflow transition (project policy)"),
        target="task",
        run=_cancel_task,
    ),
    Op(
        "cancellation",
        "cancel_job",
        "Cancel an execution job",
        (_PERM_USER, "Orchestrator job cancel (existing cancel rules; running jobs are only asked to stop)"),
        needs_project=True,
        target="job",
        run=_cancel_job,
    ),
    Op(
        "execution_job",
        "create_job",
        "Create a DRAFT execution job",
        (
            _PERM_USER,
            "Orchestrator job create (draft only)",
            "Separate Orchestrator submit + approval before anything runs",
            "Remote execution, WIP limits, budgets and emergency stop unchanged",
        ),
        target="task",
        run=_create_job,
    ),
    Op("qa_plan", "create_plan", "Create a draft QA plan", (_PERM_USER, "QA plan create (project)"), run=_create_plan),
    Op("defect", "create_defect", "Create a defect", (_PERM_USER, "Defect create (project)"), run=_create_defect),
    Op(
        "regression_tests",
        "create_regression_plan",
        "Create a draft regression test plan",
        (_PERM_USER, "QA plan create (project)"),
        run=_create_regression_plan,
    ),
    Op(
        "report",
        "record_report",
        "File an informational report",
        (_PERM_USER,),
        needs_project=False,
        run=_record_report,
    ),
    Op(
        "report",
        "notify_owner",
        "Send an in-app notification",
        (_PERM_USER, "Notifications"),
        needs_project=False,
        run=_notify_owner,
    ),
]
OPS: dict[tuple[str, str], Op] = {(o.kind, o.op): o for o in _OPS}
CHECKS: dict[tuple[str, str], Callable[[dict[str, Any]], None]] = {
    ("task", "create_task"): _check_create_task,
    ("priority_change", "set_priority"): _check_priority,
    ("agent_assignment", "assign_agent"): _check_assign,
    ("project_status", "set_status"): _check_project_status,
    ("execution_job", "create_job"): _check_job,
}
# Read-only checks of current state, run before the recommendation moves to ``executing``: a refusal here leaves it
# approved (nothing changed) instead of failed.
PRECHECKS: dict[tuple[str, str], Callable[[str, dict[str, Any]], Any]] = {
    ("agent_assignment", "assign_agent"): _resolve_agent,
}
WHAT_CHANGES: dict[tuple[str, str], str] = {
    ("task", "create_task"): "A new task '{title}' is created in Backlog (draft).",
    ("requirement", "create_requirement"): "A new draft requirement '{title}' is created.",
    ("priority_change", "set_priority"): "Priority of {target} becomes {priority}.",
    ("agent_assignment", "assign_agent"): "{target} is assigned to agent profile {agent_profile_id}.",
    ("project_status", "set_status"): "Project status becomes {status}.",
    ("cancellation", "cancel_task"): "{target} is moved to Cancelled.",
    ("cancellation", "cancel_job"): "{target} is cancelled (a running job is only asked to stop).",
    ("execution_job", "create_job"): "A DRAFT job for {target} is created with agent profile {agent_profile_id}. "
    "It does not run until you submit and approve it in the Orchestrator.",
    ("qa_plan", "create_plan"): "A draft QA plan '{name}' is created.",
    ("defect", "create_defect"): "A defect '{title}' is recorded.",
    ("regression_tests", "create_regression_plan"): "A draft regression test plan is created.",
    ("report", "record_report"): "Nothing changes: this is an informational report.",
    ("report", "notify_owner"): "An in-app notification is sent to you.",
}
SUPPORT: dict[str, dict[str, str]] = {
    **{f"{o.kind}.{o.op}": {"status": "supported", "effect": o.label} for o in _OPS},
    "external_sync.*": {
        "status": "refused",
        "effect": "Refused: external writes are disabled by default (external_write_disabled); when an owner has "
        "enabled them the AI API still cannot reach integration credentials in v0.6 (executor_not_supported).",
    },
}


def _op(item: dict[str, Any]) -> Op | None:
    return OPS.get((str(item.get("kind")), str((item.get("action") or {}).get("type"))))


def check_supported(item: dict[str, Any]) -> None:
    """Static validation (no reads): raise 422 ``executor_not_supported`` / ``executor_invalid_action``."""
    if item.get("kind") == "external_sync":
        return  # can be approved; refused at apply with the specific reason (see ``preflight``)
    op = _op(item)
    if op is None:
        raise _refuse(
            "executor_not_supported",
            f"Applying {item.get('kind')} / {(item.get('action') or {}).get('type')} is not supported in v0.6.",
            422,
        )
    if op.needs_project and not item.get("project_id"):
        raise _refuse("executor_invalid_action", "This action needs a project.", 422)
    if op.target:
        _target(item, op.target)
    check = CHECKS.get((op.kind, op.op))
    if check:
        check(item)


def preflight(account_id: str, item: dict[str, Any]) -> ApiError | None:
    """Dynamic refusals before anything changes (the recommendation stays approved)."""
    item = _plain(item)
    if item.get("kind") == "external_sync":
        return _external_sync_refusal(account_id, item)
    try:
        check_supported(item)
        precheck = PRECHECKS.get((str(item.get("kind")), str((item.get("action") or {}).get("type"))))
        if precheck:
            precheck(account_id, item)
    except ApiError as err:
        return err
    return None


def _external_sync_refusal(account_id: str, item: dict[str, Any]) -> ApiError:
    connection_id = _params(item).get("connection_id")
    connection = None
    if isinstance(connection_id, str):
        try:
            from integrations.store import get_connection

            connection = get_connection(account_id, connection_id)
        except ApiError:
            connection = None
    if not connection or connection.get("write_enabled") is not True or connection.get("status") != "active":
        return _refuse(
            "external_write_disabled",
            "External writes are disabled for this integration (the default). An owner must enable writes on the "
            "integration first; AI cannot enable them.",
        )
    return _refuse(
        "executor_not_supported",
        "External synchronization from AI recommendations is not supported in v0.6: use the task's integration "
        "panel to push the change yourself.",
        422,
    )


def execute(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    item = _plain(item)  # existing services never see DynamoDB Decimals (params, target versions)
    op = _op(item)
    if op is None or op.run is None:  # pragma: no cover - preflight refuses first
        raise _refuse("executor_not_supported", "Not supported.", 422)
    return op.run(account_id, item, actor)


def describe(item: dict[str, Any]) -> dict[str, Any]:
    """Preview data: what will change, required permissions and whether the executor supports the action."""
    key = (str(item.get("kind")), str((item.get("action") or {}).get("type")))
    op = OPS.get(key)
    if item.get("kind") == "external_sync":
        return {
            "what_changes": ["Would push this change to an external tool (Trello / GitHub Issues)."],
            "required_permissions": [_PERM_USER, "Integration write access (disabled by default)"],
            "executor": {"supported": False, "reason": SUPPORT["external_sync.*"]["effect"]},
        }
    if op is None:
        return {
            "what_changes": [],
            "required_permissions": [_PERM_USER],
            "executor": {"supported": False, "reason": "This action type is not supported in v0.6."},
        }
    reason = None
    try:
        check_supported(item)
    except ApiError as err:
        reason = err.message
    return {
        "what_changes": [_fmt(WHAT_CHANGES.get(key, op.label), item)],
        "required_permissions": list(op.permissions),
        "executor": {"supported": reason is None, "label": op.label, "reason": reason},
    }


# ---------------------------------------------------------------- v0.7 AI QA Manager (PML04)
# Draft test-case executors of the existing ``qa_plan`` kind (``create_test_cases``, ``create_plan_with_cases``); see
# ai_features/_qa_executors.py. Additive: no existing op changes.
from ai_features import _qa_executors  # noqa: E402

_QA_OPS: list[Op] = []
_qa_executors.register(_QA_OPS, Op, CHECKS, WHAT_CHANGES, _PERM_USER)
_OPS.extend(_QA_OPS)
OPS.update({(o.kind, o.op): o for o in _QA_OPS})
SUPPORT.update({f"{o.kind}.{o.op}": {"status": "supported", "effect": o.label} for o in _QA_OPS})
