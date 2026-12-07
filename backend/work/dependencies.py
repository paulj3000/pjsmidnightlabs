"""Task Manager: task dependencies (prerequisites, blocking and related edges) and the dependency graph.

An edge "task A depends on task B" is stored twice:

* ``DEP#<A>#<B>`` in A's project partition (read when checking whether A may start), and
* ``RDEP#<B>#<A>`` in B's project partition (read to list B's dependents).

``prerequisite`` and ``blocks`` edges *gate* A: A may not enter a development status
(or ``ready_for_qa``) until B is ``verified``/``completed``. ``related`` edges never gate.
Edges may cross projects only inside the authenticated account (every project id is
checked with ``require_project``). A new gating edge that would close a cycle is
rejected with ``409 dependency_cycle``; the depth-first search is bounded.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity
from shared.errors import ApiError, conflict, not_found, validation_error
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .keys import DEP, RDEP, TASK, work_partition

MAX_DFS_NODES = 1000
MAX_GRAPH_EXTERNAL = 200


def _tasks():
    from . import tasks  # lazy: tasks imports this module

    return tasks


def _edge_key(task_id: str, prerequisite_id: str) -> str:
    return f"{DEP}{task_id}#{prerequisite_id}"


def prerequisite_edges(account_id: str, project_id: str, task_id: str) -> list[dict[str, Any]]:
    """Every outgoing edge of a task (bounded by ``MAX_DEPENDENCIES_PER_TASK`` writes)."""
    pk = work_partition(account_id, project_id)
    items = c.load_all(pk, f"{DEP}{task_id}#", maximum=c.MAX_DEPENDENCIES_PER_TASK * 2)
    return [i for i in items if i.get("account_id") == account_id]


def dependent_edges(account_id: str, project_id: str, task_id: str) -> list[dict[str, Any]]:
    pk = work_partition(account_id, project_id)
    items = c.load_all(pk, f"{RDEP}{task_id}#", maximum=c.MAX_ITEMS_LOADED)
    return [i for i in items if i.get("account_id") == account_id]


def _load_task(account_id: str, project_id: str, task_id: str) -> dict[str, Any] | None:
    item = c.get_item(work_partition(account_id, project_id), f"{TASK}{task_id}")
    if not item or item.get("account_id") != account_id:
        return None
    return item


def _missing_summary(project_id: str, task_id: str) -> dict[str, Any]:
    return {"task_id": task_id, "project_id": project_id, "key": None, "title": "(unavailable task)", "status": None}


def is_gating(edge: dict[str, Any]) -> bool:
    return edge.get("type") in c.GATING_DEPENDENCY_TYPES


def unsatisfied(account_id: str, project_id: str, task_id: str) -> list[dict[str, Any]]:
    """Summaries of the task's gating prerequisites that are not yet verified/completed."""
    out: list[dict[str, Any]] = []
    for edge in prerequisite_edges(account_id, project_id, task_id):
        if not is_gating(edge):
            continue
        pre_project = edge.get("prerequisite_project_id") or project_id
        pre = _load_task(account_id, pre_project, edge["prerequisite_task_id"])
        if pre is None:
            out.append(_missing_summary(pre_project, edge["prerequisite_task_id"]))
        elif pre.get("status") not in c.DONE_STATUSES:
            out.append(_tasks().summary(pre))
    return out


def _dependency_view(
    account_id: str, project_id: str, task: dict[str, Any] | None, edge_type: str, other_project: str, task_id: str
) -> dict[str, Any]:
    if task is None:
        summary = _missing_summary(other_project, task_id)
        done = False
    else:
        summary = _tasks().summary(task)
        done = task.get("status") in c.DONE_STATUSES
    return {
        "task": summary,
        "type": edge_type,
        "cross_project": other_project != project_id,
        "satisfied": done or edge_type not in c.GATING_DEPENDENCY_TYPES,
    }


def dependencies_of(account_id: str, project_id: str, task: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    task_id = task["task_id"]
    prerequisites = []
    for edge in prerequisite_edges(account_id, project_id, task_id):
        pre_project = edge.get("prerequisite_project_id") or project_id
        pre = _load_task(account_id, pre_project, edge["prerequisite_task_id"])
        prerequisites.append(
            _dependency_view(account_id, project_id, pre, edge["type"], pre_project, edge["prerequisite_task_id"])
        )
    dependents = []
    this_done = task.get("status") in c.DONE_STATUSES
    for edge in dependent_edges(account_id, project_id, task_id)[: c.MAX_ITEMS_LOADED]:
        dep_project = edge.get("dependent_project_id") or project_id
        dep = _load_task(account_id, dep_project, edge["task_id"])
        view = _dependency_view(account_id, project_id, dep, edge["type"], dep_project, edge["task_id"])
        view["satisfied"] = this_done or edge["type"] not in c.GATING_DEPENDENCY_TYPES
        dependents.append(view)
    return {"prerequisites": prerequisites, "dependents": dependents}


def find_cycle(
    account_id: str, start: tuple[str, str], target: tuple[str, str], *, limit: int | None = None
) -> list[tuple[str, str]] | None:
    """Path ``start -> ... -> target`` along gating edges, or None. Bounded by ``limit`` visited nodes."""
    limit = MAX_DFS_NODES if limit is None else limit
    stack: list[tuple[tuple[str, str], list[tuple[str, str]]]] = [(start, [start])]
    seen: set[tuple[str, str]] = set()
    while stack:
        node, path = stack.pop()
        if node == target:
            return path
        if node in seen:
            continue
        seen.add(node)
        if len(seen) > limit:
            raise conflict(
                "The dependency graph is too large to verify that this edge does not create a cycle.",
                "dependency_graph_too_large",
            )
        project_id, task_id = node
        for edge in prerequisite_edges(account_id, project_id, task_id):
            if not is_gating(edge):
                continue
            nxt = (edge.get("prerequisite_project_id") or project_id, edge["prerequisite_task_id"])
            if nxt not in seen:
                stack.append((nxt, [*path, nxt]))
    return None


def cycle_error(message: str, path: list[str]) -> ApiError:
    return ApiError(409, "dependency_cycle", message, [{"field": "cycle", "issue": " -> ".join(path), "path": path}])


def _label(account_id: str, node: tuple[str, str]) -> str:
    task = _load_task(account_id, node[0], node[1])
    return str(task.get("key")) if task and task.get("key") else node[1]


def add_dependency(account_id: str, project_id: str, task_id: str, payload: Any, actor: str) -> dict[str, Any]:
    t = _tasks()
    payload = c.body_object(payload)
    task = t.get_task(account_id, project_id, task_id, consistent=True)
    issues = c.Issues()
    for key in payload:
        if key not in ("task_id", "project_id", "type"):
            issues.add(key, "unknown field")
    pre_id = payload.get("task_id")
    if not c.is_id("task", pre_id):
        issues.add("task_id", "must be a task id")
    pre_project = payload.get("project_id") or project_id
    if not isinstance(pre_project, str):
        issues.add("project_id", "must be a project id")
    edge_type = c.choice(payload, "type", c.DEPENDENCY_TYPES, issues, default="prerequisite")
    issues.raise_if_any()
    if pre_id == task_id and pre_project == project_id:
        raise validation_error([{"field": "task_id", "issue": "a task cannot depend on itself"}])
    if pre_project != project_id:
        c.require_project(account_id, pre_project)  # other accounts' projects are 404
    pre = _load_task(account_id, pre_project, pre_id)
    if pre is None:
        raise not_found("Prerequisite task not found.")
    existing = prerequisite_edges(account_id, project_id, task_id)
    if any(e["prerequisite_task_id"] == pre_id for e in existing):
        raise conflict("This dependency already exists.", "dependency_exists")
    if len(existing) >= c.MAX_DEPENDENCIES_PER_TASK:
        raise conflict(
            f"A task can have at most {c.MAX_DEPENDENCIES_PER_TASK} dependencies.", "dependency_limit_reached"
        )
    if edge_type in c.GATING_DEPENDENCY_TYPES:
        here = (project_id, task_id)
        path = find_cycle(account_id, (pre_project, pre_id), here)
        if path is not None:
            labels = [_label(account_id, here)] + [_label(account_id, n) for n in path]
            raise cycle_error("This dependency would create a circular dependency.", labels)
    at = now_iso()
    edge = {
        "pk": work_partition(account_id, project_id),
        "sk": _edge_key(task_id, pre_id),
        "account_id": account_id,
        "project_id": project_id,
        "task_id": task_id,
        "prerequisite_task_id": pre_id,
        "prerequisite_project_id": pre_project,
        "type": edge_type,
        "created_at": at,
        "created_by": actor[:200],
    }
    reverse = {
        "pk": work_partition(account_id, pre_project),
        "sk": f"{RDEP}{pre_id}#{task_id}",
        "account_id": account_id,
        "project_id": pre_project,
        "task_id": task_id,
        "dependent_project_id": project_id,
        "prerequisite_task_id": pre_id,
        "type": edge_type,
        "created_at": at,
        "created_by": actor[:200],
    }
    try:
        c.transact(
            [
                {
                    "Put": {
                        "TableName": c.table_name(),
                        "Item": c.attr(edge),
                        "ConditionExpression": "attribute_not_exists(sk)",
                    }
                },
                {"Put": {"TableName": c.table_name(), "Item": c.attr(reverse)}},
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise conflict("This dependency already exists.", "dependency_exists") from exc
        raise
    t.write_history(
        account_id,
        project_id,
        task_id,
        {
            "type": "link",
            "changes": {"dependencies": {"from": None, "to": f"{edge_type}:{pre.get('key') or pre_id}"}},
            "actor": actor,
            "actor_type": "user",
        },
    )
    record_activity(
        account_id,
        type="work.task_dependency_added",
        title=f"{task.get('key')} now depends on {pre.get('key')} ({edge_type})",
        project_ids=sorted({project_id, pre_project}),
        actor=actor,
        details={"task_id": task_id, "prerequisite_task_id": pre_id, "type": edge_type},
    )
    return _dependency_view(account_id, project_id, pre, edge_type, pre_project, pre_id)


def remove_dependency(account_id: str, project_id: str, task_id: str, prerequisite_id: str, actor: str) -> dict:
    task = _tasks().get_task(account_id, project_id, task_id)
    c.check_id("task", prerequisite_id, "Dependency")
    pk = work_partition(account_id, project_id)
    edge = c.get_item(pk, _edge_key(task_id, prerequisite_id), consistent=True)
    if not edge or edge.get("account_id") != account_id:
        raise not_found("Dependency not found.")
    pre_project = edge.get("prerequisite_project_id") or project_id
    c.transact(
        [
            {
                "Delete": {
                    "TableName": c.table_name(),
                    "Key": c.attr({"pk": pk, "sk": edge["sk"]}),
                    "ConditionExpression": "attribute_exists(sk)",
                }
            },
            {
                "Delete": {
                    "TableName": c.table_name(),
                    "Key": c.attr(
                        {"pk": work_partition(account_id, pre_project), "sk": f"{RDEP}{prerequisite_id}#{task_id}"}
                    ),
                }
            },
        ]
    )
    _tasks().write_history(
        account_id,
        project_id,
        task_id,
        {
            "type": "link",
            "changes": {"dependencies": {"from": f"{edge.get('type')}:{prerequisite_id}", "to": None}},
            "actor": actor,
            "actor_type": "user",
        },
    )
    record_activity(
        account_id,
        type="work.task_dependency_removed",
        title=f"Dependency removed from {task.get('key')}",
        project_ids=sorted({project_id, pre_project}),
        actor=actor,
        details={"task_id": task_id, "prerequisite_task_id": prerequisite_id},
    )
    return {"deleted": True}


def dependency_graph(account_id: str, project_id: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    t = _tasks()
    tasks = {i["task_id"]: i for i in t.load_tasks(account_id, project_id) if i.get("status") != "archived"}
    nodes: dict[str, dict[str, Any]] = {tid: {**t.summary(item), "cross_project": False} for tid, item in tasks.items()}
    edges: list[dict[str, Any]] = []
    external: dict[str, tuple[str, str]] = {}
    for edge in c.load_all(pk, DEP):
        if edge.get("account_id") != account_id or edge.get("task_id") not in tasks:
            continue
        pre_project = edge.get("prerequisite_project_id") or project_id
        pre_id = edge["prerequisite_task_id"]
        if pre_id not in tasks:
            external[pre_id] = (pre_project, pre_id)
        edges.append({"from": pre_id, "to": edge["task_id"], "type": edge["type"]})
    for edge in c.load_all(pk, RDEP):
        dep_project = edge.get("dependent_project_id") or project_id
        if edge.get("account_id") != account_id or dep_project == project_id:
            continue
        if edge.get("prerequisite_task_id") not in tasks:
            continue
        external[edge["task_id"]] = (dep_project, edge["task_id"])
        edges.append({"from": edge["prerequisite_task_id"], "to": edge["task_id"], "type": edge["type"]})
    truncated = len(external) > MAX_GRAPH_EXTERNAL
    for tid, (proj, _) in list(external.items())[:MAX_GRAPH_EXTERNAL]:
        item = _load_task(account_id, proj, tid)
        summary = t.summary(item) if item else _missing_summary(proj, tid)
        nodes[tid] = {**summary, "cross_project": proj != project_id}
    status_of = {tid: n.get("status") for tid, n in nodes.items()}
    out_edges = []
    for e in edges:
        if e["from"] not in nodes or e["to"] not in nodes:
            continue
        gating = e["type"] in c.GATING_DEPENDENCY_TYPES
        out_edges.append({**e, "satisfied": (not gating) or status_of.get(e["from"]) in c.DONE_STATUSES})
    return {"nodes": list(nodes.values()), "edges": out_edges, "truncated": truncated}


# ---------------------------------------------------------------- routes


def list_route(ctx):
    task = _tasks().get_task(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"))
    return ok(dependencies_of(ctx.account_id, ctx.path("projectId"), task))


def add_route(ctx):
    ctx.require_active()
    result = add_dependency(ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.json_body(), ctx.actor)
    return ok(result, 201)


def remove_route(ctx):
    ctx.require_active()
    return ok(
        remove_dependency(
            ctx.account_id, ctx.path("projectId"), ctx.path("taskId"), ctx.path("prerequisiteTaskId"), ctx.actor
        )
    )


def graph_route(ctx):
    return ok(dependency_graph(ctx.account_id, ctx.path("projectId")))


ROUTES: dict = {
    "GET /v1/projects/{projectId}/tasks/{taskId}/dependencies": list_route,
    "POST /v1/projects/{projectId}/tasks/{taskId}/dependencies": add_route,
    "DELETE /v1/projects/{projectId}/tasks/{taskId}/dependencies/{prerequisiteTaskId}": remove_route,
    "GET /v1/projects/{projectId}/dependency-graph": graph_route,
}

__all__ = ["ROUTES", "dependencies_of", "find_cycle", "unsatisfied"]
