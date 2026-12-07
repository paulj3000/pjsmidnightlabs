"""Deterministic workflow rules engine.

Flow for one activity event (``on_activity``, called fail-safe from ``activity.service.record_activity``):

1. Skip events caused by a rule (``origin == "rule"``) and anything recorded while a rule is running
   (loop prevention, depth 1).
2. Map the event onto catalogue triggers (``catalogue.match_triggers``); most event types map to none
   and cost nothing.
3. Load the account's enabled rules (one bounded query, at most 50 rules) and keep those whose trigger,
   project scope and exact-match conditions match.
4. Per rule: conditional put of the ``rule_id + event_id`` idempotency key (a redelivered event never
   runs a rule twice), build the action *plan* (reads only), then either
   * ``mode: automatic`` and a safe action (``notify``, ``reevaluate_blocked``, ``flag_jobs``) -> perform it, or
   * otherwise -> store a ``REC#`` recommendation that a user applies or dismisses.
   The outcome is written to the rule's execution history (``RULEEXEC#``, TTL 90 days).

``dry_run`` runs steps 2-4 for one rule and one supplied event without any write.
Applying a recommendation performs the action through the owning service with the *user* as actor.
"""

from __future__ import annotations

import contextvars
import logging
from typing import Any

from activity.service import record_activity, record_audit
from notifications import store as notifications
from shared.errors import ApiError
from shared.logs import get_logger, log
from shared.timeutil import now, now_iso, parse_iso

from . import adapters, catalogue, store

logger = get_logger("rules")

ROUTES: dict = {}

MAX_BLOCKED_REEVALUATED = 25
_IN_RULE: contextvars.ContextVar[bool] = contextvars.ContextVar("pml_in_rule", default=False)


def in_rule_context() -> bool:
    return _IN_RULE.get()


# ---------------------------------------------------------------- entry point


def on_activity(account_id: str, item: dict[str, Any]) -> None:
    """Evaluate rules for one recorded activity event. Never raises."""
    try:
        if not account_id or not isinstance(item, dict):
            return
        if item.get("origin") == "rule" or _IN_RULE.get():
            return  # loop prevention: rule-caused events never trigger rules
        if not catalogue.maps_to_trigger(item.get("type")):
            return
        event = catalogue.normalize_event(item)
        if not event["event_id"]:
            return
        token = _IN_RULE.set(True)
        try:
            evaluate(account_id, event)
        finally:
            _IN_RULE.reset(token)
    except Exception:
        logger.exception("rules evaluation failed")


def _scope_matches(rule: dict[str, Any], facts: dict[str, Any]) -> bool:
    project_id = rule.get("project_id")
    return not project_id or project_id in (facts.get("project_ids") or [])


def matching(rules: list[dict[str, Any]], event: dict[str, Any]) -> list[tuple[dict[str, Any], str, dict[str, Any]]]:
    out = []
    for trigger, facts in catalogue.match_triggers(event):
        for rule in rules:
            if rule.get("trigger") != trigger or not rule.get("enabled", True):
                continue
            if _scope_matches(rule, facts) and catalogue.conditions_match(rule.get("conditions") or {}, facts):
                out.append((rule, trigger, facts))
    return out


def evaluate(account_id: str, event: dict[str, Any]) -> list[dict[str, Any]]:
    triggers = catalogue.match_triggers(event)
    if not triggers:
        return []
    rules = [store.public_rule(r) for r in store.load_rules(account_id)]
    results = []
    for rule, trigger, facts in matching(rules, event):
        try:
            result = run_rule(account_id, rule, event, trigger, facts)
        except Exception as exc:
            log(logger, logging.WARNING, "rule failed", rule_id=rule.get("rule_id"), error=type(exc).__name__)
            continue
        if result:
            results.append(result)
    return results


def run_rule(
    account_id: str, rule: dict[str, Any], event: dict[str, Any], trigger: str, facts: dict[str, Any]
) -> dict[str, Any] | None:
    if not store.claim_execution(account_id, rule["rule_id"], event["event_id"]):
        return None  # idempotent: this rule already handled this event
    store.touch_rule(account_id, rule["rule_id"])
    try:
        plan = plan_action(account_id, rule, event, trigger, facts)
    except Exception as exc:
        return store.record_execution(account_id, rule, event, trigger, "failed", _failure(exc))
    if plan.get("skip"):
        return store.record_execution(account_id, rule, event, trigger, "skipped", plan["skip"])
    if plan["automatic"]:
        try:
            result = perform(account_id, plan, actor=f"rule:{rule['rule_id']}", by_user=False)
        except Exception as exc:
            return store.record_execution(account_id, rule, event, trigger, "failed", _failure(exc))
        return store.record_execution(account_id, rule, event, trigger, "applied", plan["title"], result=result)
    rec = store.create_recommendation(account_id, plan, event)
    return store.record_execution(
        account_id, rule, event, trigger, "recommended", plan["title"], recommendation_id=rec["recommendation_id"]
    )


def _failure(exc: Exception) -> str:
    if isinstance(exc, ApiError):
        return f"{exc.code}: {exc.message}"[:300]
    return f"error: {type(exc).__name__}"


# ---------------------------------------------------------------- planning (reads only)


def _task_link(project_id: str | None, task_id: str | None) -> str | None:
    if project_id and task_id:
        return f"/tasks/{task_id}?project={project_id}"
    return None


def _project_of(rule: dict[str, Any], facts: dict[str, Any]) -> str | None:
    if facts.get("project_id"):
        return facts["project_id"]
    if rule.get("project_id"):
        return rule["project_id"]
    ids = facts.get("project_ids") or []
    return ids[0] if len(ids) == 1 else None


def _resolve_task(account_id: str, rule: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any] | None:
    """The task an event is about: explicit ``task_id``, else ``TASK-n`` in a branch/title of a linked project."""
    project_id = _project_of(rule, facts)
    if facts.get("task_id") and project_id:
        task = adapters.get_task(account_id, project_id, facts["task_id"])
        return {**task, "project_id": project_id}
    number = catalogue.task_number(facts.get("branch")) or catalogue.task_number(facts.get("title"))
    if number is None:
        return None
    candidates = [rule["project_id"]] if rule.get("project_id") else (facts.get("project_ids") or [])[:5]
    for pid in candidates:
        for task in adapters.load_tasks(account_id, pid):
            if _int(task.get("number")) == number:
                return {**task, "project_id": pid}
    return None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _task_label(task: dict[str, Any]) -> str:
    return str(task.get("key") or (f"TASK-{task['number']}" if task.get("number") else task.get("task_id")))


def plan_action(
    account_id: str, rule: dict[str, Any], event: dict[str, Any], trigger: str, facts: dict[str, Any]
) -> dict[str, Any]:
    action = rule["action"]
    params = rule.get("parameters") or {}
    project_id = _project_of(rule, facts)
    plan: dict[str, Any] = {
        "rule_id": rule["rule_id"],
        "rule_name": rule.get("name"),
        "trigger": trigger,
        "action": action,
        "mode": rule.get("mode", "recommend"),
        "automatic": rule.get("mode") == "automatic" and action in catalogue.AUTOMATIC_ACTIONS,
        "project_id": project_id,
        "parameters": dict(params),
        "event_id": event.get("event_id"),
        "target": None,
        "link": None,
    }
    event_title = event.get("title") or trigger
    if action == "notify":
        ntype = params.get("notification_type") or catalogue.DEFAULT_NOTIFICATION_TYPE.get(trigger, "rule.notify")
        plan.update(
            title=params.get("message") or f"{rule.get('name')}: {event_title}",
            description=event_title,
            parameters={**params, "notification_type": ntype, "severity": params.get("severity") or "warning"},
            link=_task_link(project_id, facts.get("task_id")),
        )
    elif action == "recommend_transition":
        task = _resolve_task(account_id, rule, facts)
        if task is None:
            return {**plan, "skip": "no linked task found for this event"}
        to = params["to_status"]
        if task.get("status") == to:
            return {**plan, "skip": f"{_task_label(task)} is already {to}"}
        plan.update(
            project_id=task["project_id"],
            title=f"Move {_task_label(task)} to {to}",
            description=f"Triggered by: {event_title}",
            target={"type": "task", "id": task.get("task_id"), "project_id": task["project_id"]},
            link=_task_link(task["project_id"], task.get("task_id")),
            current_status=task.get("status"),
        )
    elif action == "recommend_corrective_task":
        if not project_id:
            return {**plan, "skip": "the event is not linked to a single project"}
        defect_id = facts.get("defect_id")
        target = (
            {"type": "defect", "id": defect_id, "project_id": project_id}
            if defect_id
            else {
                "type": "test_case",
                "id": facts.get("case_id") or facts.get("run_id") or "",
                "project_id": project_id,
                **({"run_id": facts["run_id"]} if facts.get("run_id") and facts.get("case_id") else {}),
            }
        )
        plan.update(
            title=f"Create a corrective task: {event_title}",
            description="A QA execution failed. Create a corrective task from its defect.",
            target=target,
            link=f"/qa/runs/{facts['run_id']}?project={project_id}" if facts.get("run_id") else None,
        )
    elif action == "reevaluate_blocked":
        if not project_id:
            return {**plan, "skip": "the event is not linked to a single project"}
        plan.update(
            title="Re-evaluate blocked tasks",
            description=f"Triggered by: {event_title}",
            target={"type": "project", "id": project_id, "project_id": project_id},
            link=f"/tasks/list?project={project_id}&blocked=true",
        )
    elif action == "flag_jobs":
        host_id = facts.get("host_id")
        if not host_id:
            return {**plan, "skip": "the event does not name a host"}
        plan.update(
            title="Flag active jobs on the offline host for investigation",
            description=f"Triggered by: {event_title}",
            target={"type": "host", "id": host_id, "project_id": None},
            link=f"/infrastructure/hosts/{host_id}",
        )
    elif action == "recommend_external_update":
        task_id = facts.get("task_id")
        target = None
        if task_id and project_id:
            target = {"type": "task", "id": task_id, "project_id": project_id}
        elif facts.get("defect_id") and project_id:
            target = {"type": "defect", "id": facts["defect_id"], "project_id": project_id}
        if target is None:
            return {**plan, "skip": "no linked task or defect found for this event"}
        plan.update(
            title=f"Update the linked external card: {event_title}",
            description="Review and send the update from the integration actions page. Nothing is written "
            "to the external service until you do.",
            target=target,
            link=f"/integrations?project={project_id}&{target['type']}={target['id']}",
        )
    else:  # pragma: no cover - the catalogue validation makes this unreachable
        return {**plan, "skip": "unknown action"}
    return plan


# ---------------------------------------------------------------- performing


def perform(account_id: str, plan: dict[str, Any], *, actor: str, by_user: bool) -> dict[str, Any]:
    """Carry out a planned action. Unsafe actions require ``by_user`` (a user applying a recommendation)."""
    action = plan["action"]
    if not by_user and action not in catalogue.AUTOMATIC_ACTIONS:
        raise ApiError(409, "approval_required", "This action requires a user to apply it.")
    params = plan.get("parameters") or {}
    if action == "notify":
        created = notifications.notify(
            account_id,
            params.get("notification_type") or "rule.notify",
            params.get("severity") or "warning",
            plan["title"],
            body=plan.get("description"),
            project_id=plan.get("project_id"),
            link=plan.get("link"),
            dedupe_key=f"rule:{plan['rule_id']}:{plan.get('event_id')}",
            origin="rule",
        )
        return {"notification_id": created["notification_id"] if created else None, "suppressed": created is None}
    if action == "reevaluate_blocked":
        return _reevaluate_blocked(account_id, plan)
    if action == "flag_jobs":
        return _flag_jobs(account_id, plan, actor)
    target = plan.get("target") or {}
    if action == "recommend_transition":
        task = adapters.transition_task(
            account_id,
            target["project_id"],
            target["id"],
            params["to_status"],
            actor,
            reason=f"Applied workflow rule recommendation ({plan.get('rule_name') or plan['rule_id']})",
        )
        return {"task_id": target["id"], "status": (task or {}).get("status", params["to_status"])}
    if action == "recommend_corrective_task":
        if target.get("type") == "test_case" and target.get("run_id"):
            # The failure was recorded before its defect: use the defect logged since from that execution.
            logged = adapters.execution_defect_ids(account_id, target["project_id"], target["run_id"], target["id"])
            if logged:
                target = {"type": "defect", "id": logged[-1], "project_id": target["project_id"]}
        if target.get("type") != "defect":
            raise ApiError(
                409, "defect_required", "Log a defect for this failure first, then create the corrective task from it."
            )
        result = adapters.create_corrective_task(account_id, target["project_id"], target["id"], actor)
        task = (result or {}).get("task") or {}
        return {
            "task_id": task.get("task_id"),
            "key": task.get("key"),
            "defect_id": target["id"],
            "created": bool((result or {}).get("created", True)),
        }
    if action == "recommend_external_update":
        # Never writes to an external service: the user continues on the integration actions page.
        return {"link": plan.get("link"), "external_write": False}
    raise ApiError(409, "not_available", "This action is not available.")


def _reevaluate_blocked(account_id: str, plan: dict[str, Any]) -> dict[str, Any]:
    project_id = plan["project_id"]
    tasks = adapters.load_tasks(account_id, project_id)
    blocked = [t for t in tasks if t.get("status") == "blocked"][:MAX_BLOCKED_REEVALUATED]
    ready: list[str] = []
    for task in blocked:
        if not adapters.unsatisfied(account_id, project_id, task["task_id"]):
            ready.append(task["task_id"])
            notifications.notify(
                account_id,
                "task.blocked",
                "info",
                f"{_task_label(task)} is blocked but its prerequisites are now complete",
                body="Review the task and move it out of Blocked if nothing else is holding it.",
                project_id=project_id,
                link=_task_link(project_id, task["task_id"]),
                dedupe_key=f"unblockable:{task['task_id']}",
                origin="rule",
            )
    return {"checked": len(blocked), "unblockable_task_ids": ready}


def _flag_jobs(account_id: str, plan: dict[str, Any], actor: str) -> dict[str, Any]:
    host_id = plan["target"]["id"]
    flagged = []
    for job in adapters.active_jobs_for_host(account_id, host_id):
        if adapters.flag_job(account_id, job["job_id"], "host offline", actor):
            flagged.append(job["job_id"])
    if flagged:
        record_activity(
            account_id,
            type="job.flagged",
            title=f"{len(flagged)} active job(s) flagged for investigation (host offline)",
            severity="warning",
            actor=actor,
            details={"host_id": host_id, "job_ids": flagged[:50]},
            origin="rule",
        )
        notifications.notify(
            account_id,
            "host.offline",
            "critical",
            f"{len(flagged)} active job(s) on an offline host need investigation",
            link=f"/infrastructure/hosts/{host_id}",
            dedupe_key=f"flag:{host_id}:{plan.get('event_id')}",
            origin="rule",
        )
    return {"host_id": host_id, "flagged_job_ids": flagged}


# ---------------------------------------------------------------- dry run


def dry_run(account_id: str, rule_id: str, payload: Any) -> dict[str, Any]:
    """Pure evaluation of one rule against a supplied event: no write of any kind."""
    from shared.errors import validation_error

    if not isinstance(payload, dict) or not isinstance(payload.get("event"), dict):
        raise validation_error([{"field": "event", "issue": "must be an object"}])
    raw = payload["event"]
    if not isinstance(raw.get("type"), str) or not raw["type"]:
        raise validation_error([{"field": "event.type", "issue": "required"}])
    rule = store.public_rule(store.get_rule_item(account_id, rule_id))
    event = catalogue.normalize_event({"event_id": "dry-run", **raw})
    would: list[str] = []
    reasons: list[str] = []
    triggers = [t for t, _ in catalogue.match_triggers(event)]
    if event.get("origin") == "rule":
        reasons.append("events caused by a rule never trigger rules")
        return _dry(rule, False, triggers, would, reasons)
    matches = matching([{**rule, "enabled": True}], event)
    if not matches:
        if rule["trigger"] not in triggers:
            reasons.append(f"the event does not fire trigger {rule['trigger']}")
        else:
            reasons.append("the event is outside the rule's project or conditions")
        return _dry(rule, False, triggers, would, reasons)
    if not rule.get("enabled", True):
        reasons.append("the rule is disabled: nothing would happen until it is enabled")
    _, trigger, facts = matches[0]
    try:
        plan = plan_action(account_id, rule, event, trigger, facts)
    except ApiError as exc:
        reasons.append(f"{exc.code}: {exc.message}")
        return _dry(rule, True, triggers, would, reasons)
    if plan.get("skip"):
        reasons.append(f"skipped: {plan['skip']}")
    elif plan["automatic"]:
        would.append(f"automatically {plan['action']}: {plan['title']}")
    else:
        would.append(f"recommend ({plan['action']}): {plan['title']}")
    result = _dry(rule, True, triggers, would if rule.get("enabled", True) else [], reasons)
    result["plan"] = {k: v for k, v in plan.items() if k not in {"event_id"}}
    result["would_if_enabled"] = would
    return result


def _dry(rule, matched, triggers, would, reasons) -> dict[str, Any]:
    return {
        "rule_id": rule["rule_id"],
        "matched": matched,
        "triggers": triggers,
        "would": would,
        "reasons": reasons,
        "writes": False,
    }


# ---------------------------------------------------------------- recommendations: apply / dismiss


def _stale_applying(item: dict[str, Any]) -> bool:
    try:
        started = parse_iso(item.get("applying_at") or "")
    except ValueError:
        return True
    return (now() - started).total_seconds() > store.STALE_APPLYING_SECONDS


def apply_recommendation(account_id: str, rec_id: str, actor: str) -> dict[str, Any]:
    item = store.get_recommendation_item(account_id, rec_id, consistent=True)
    status = item.get("status")
    if status == "applying" and not _stale_applying(item):
        raise ApiError(409, "recommendation_in_progress", "This recommendation is being applied.")
    if status not in ("pending", "applying"):
        raise ApiError(409, "recommendation_resolved", f"This recommendation was already {status}.")
    version = int(item.get("version", 1))
    store.set_recommendation_status(
        account_id,
        rec_id,
        from_statuses=("pending", "applying"),
        version=version,
        sets={"status": "applying", "applying_at": now_iso(), "applying_by": actor[:200]},
    )
    plan = {
        "rule_id": item.get("rule_id"),
        "rule_name": item.get("rule_name"),
        "action": item.get("kind"),
        "title": item.get("title"),
        "description": item.get("description"),
        "project_id": item.get("project_id"),
        "target": item.get("target"),
        "parameters": item.get("parameters") or {},
        "link": item.get("link"),
        "event_id": item.get("event_id"),
    }
    try:
        result = perform(account_id, plan, actor=actor, by_user=True)
    except Exception:
        store.set_recommendation_status(
            account_id, rec_id, from_statuses=("applying",), version=version + 1, sets={"status": "pending"}
        )
        raise
    store.set_recommendation_status(
        account_id,
        rec_id,
        from_statuses=("applying",),
        version=version + 1,
        sets={"status": "applied", "resolved_at": now_iso(), "resolved_by": actor[:200], "result": result},
    )
    record_audit(
        account_id,
        actor,
        "recommendation.applied",
        "recommendation",
        rec_id,
        {"kind": item.get("kind"), "rule_id": item.get("rule_id"), "target": item.get("target")},
    )
    return store.public_recommendation(store.get_recommendation_item(account_id, rec_id, consistent=True))


def dismiss_recommendation(account_id: str, rec_id: str, actor: str) -> dict[str, Any]:
    item = store.get_recommendation_item(account_id, rec_id, consistent=True)
    if item.get("status") != "pending":
        raise ApiError(409, "recommendation_resolved", f"This recommendation was already {item.get('status')}.")
    store.set_recommendation_status(
        account_id,
        rec_id,
        from_statuses=("pending",),
        version=int(item.get("version", 1)),
        sets={"status": "dismissed", "resolved_at": now_iso(), "resolved_by": actor[:200]},
    )
    record_audit(account_id, actor, "recommendation.dismissed", "recommendation", rec_id, {"kind": item.get("kind")})
    return store.public_recommendation(store.get_recommendation_item(account_id, rec_id, consistent=True))
