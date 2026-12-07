"""Task Manager dependencies: validation, gating, audited overrides, cycle detection (incl. cross-project), graph."""

from __future__ import annotations

import itertools

from work_helpers import create_project, create_task, transition, work

from backend_helpers import dash
from shared import db
from work import dependencies
from work.common import new_id
from work.keys import work_partition


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def add(project, task_id, prereq_id, sub="user-a", **body):
    return work(
        "POST",
        "/tasks/{taskId}/dependencies",
        project,
        sub,
        params={"taskId": task_id},
        body={"task_id": prereq_id, **body},
    )


def deps_of(project, task_id, sub="user-a"):
    return work("GET", "/tasks/{taskId}/dependencies", project, sub, params={"taskId": task_id})


def force_status(project, task_id, status, sub="user-a"):
    account = account_of(sub)
    db.platform_table().update_item(
        Key={"pk": work_partition(account, project), "sk": f"TASK#{task_id}"},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": status},
    )


def test_add_list_and_satisfaction(aws):
    pid = create_project()
    a, b = create_task(pid, title="a"), create_task(pid, title="b")
    status, body = add(pid, a["task_id"], b["task_id"])
    assert status == 201, body
    assert body["data"]["type"] == "prerequisite" and body["data"]["satisfied"] is False
    assert body["data"]["cross_project"] is False and body["data"]["task"]["key"] == "TASK-2"
    data = deps_of(pid, a["task_id"])[1]["data"]
    assert [d["task"]["task_id"] for d in data["prerequisites"]] == [b["task_id"]] and data["dependents"] == []
    data = deps_of(pid, b["task_id"])[1]["data"]
    assert [d["task"]["task_id"] for d in data["dependents"]] == [a["task_id"]]
    assert data["dependents"][0]["satisfied"] is False
    unsatisfied = dependencies.unsatisfied(account_of(), pid, a["task_id"])
    assert [u["task_id"] for u in unsatisfied] == [b["task_id"]]
    transition(pid, a["task_id"], "ready_for_development")
    detail = work("GET", "/tasks/{taskId}", pid, params={"taskId": a["task_id"]})[1]["data"]
    assert [t["task_id"] for t in detail["blocked_by"]] == [b["task_id"]]
    entry = next(t for t in detail["allowed_transitions"] if t["to"] == "in_development")
    assert entry["allowed"] is False and entry["override_possible"] is False
    force_status(pid, b["task_id"], "verified")
    assert dependencies.unsatisfied(account_of(), pid, a["task_id"]) == []
    assert deps_of(pid, a["task_id"])[1]["data"]["prerequisites"][0]["satisfied"] is True
    history = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": a["task_id"]})[1]["data"]["items"]
    assert history[1]["type"] == "link" and "dependencies" in history[1]["changes"]


def test_dependency_validation(aws):
    pid = create_project()
    a, b = create_task(pid, title="a"), create_task(pid, title="b")
    status, body = add(pid, a["task_id"], a["task_id"])
    assert status == 422
    assert add(pid, a["task_id"], "junk")[0] == 422
    assert add(pid, a["task_id"], b["task_id"], type="depends")[0] == 422
    assert add(pid, a["task_id"], b["task_id"], extra=1)[0] == 422
    assert add(pid, a["task_id"], new_id("task"))[0] == 404
    assert add(pid, a["task_id"], b["task_id"])[0] == 201
    status, body = add(pid, a["task_id"], b["task_id"], type="related")
    assert status == 409 and body["error"]["code"] == "dependency_exists"


def test_dependency_limit(aws, monkeypatch):
    monkeypatch.setattr("work.common.MAX_DEPENDENCIES_PER_TASK", 2)
    pid = create_project()
    a = create_task(pid, title="a")
    others = [create_task(pid, title=f"p{i}") for i in range(3)]
    assert add(pid, a["task_id"], others[0]["task_id"])[0] == 201
    assert add(pid, a["task_id"], others[1]["task_id"])[0] == 201
    status, body = add(pid, a["task_id"], others[2]["task_id"])
    assert status == 409 and body["error"]["code"] == "dependency_limit_reached"


def test_gating_blocks_work_statuses_and_ready_for_qa(aws):
    pid = create_project()
    a, b = create_task(pid, title="a", acceptance_criteria=["x"]), create_task(pid, title="b")
    add(pid, a["task_id"], b["task_id"], type="blocks")
    assert transition(pid, a["task_id"], "ready_for_development")[0] == 200  # not a gated status
    for target in ("assigned", "in_development"):
        status, body = transition(pid, a["task_id"], target)
        assert status == 409 and body["error"]["code"] == "dependencies_incomplete", target
        assert "TASK-2" in body["error"]["message"]
    force_status(pid, b["task_id"], "completed")
    assert transition(pid, a["task_id"], "in_development")[0] == 200
    force_status(pid, b["task_id"], "in_development")  # prerequisite reopened
    status, body = transition(pid, a["task_id"], "ready_for_qa")
    assert status == 409 and body["error"]["code"] == "dependencies_incomplete"


def test_related_edges_never_gate(aws):
    pid = create_project()
    a, b = create_task(pid, title="a"), create_task(pid, title="b")
    add(pid, a["task_id"], b["task_id"], type="related")
    for to in ("ready_for_development", "in_development"):
        assert transition(pid, a["task_id"], to)[0] == 200


def test_override_requires_policy_reason_and_is_audited(aws):
    pid = create_project()
    a, b = create_task(pid, title="a"), create_task(pid, title="b")
    add(pid, a["task_id"], b["task_id"])
    transition(pid, a["task_id"], "ready_for_development")
    status, body = transition(pid, a["task_id"], "in_development", override=True, reason="urgent")
    assert status == 409 and body["error"]["code"] == "dependencies_incomplete"
    assert "does not allow" in body["error"]["message"]
    assert work("PUT", "/work/settings", pid, body={"allow_dependency_override": True})[0] == 200
    detail = work("GET", "/tasks/{taskId}", pid, params={"taskId": a["task_id"]})[1]["data"]
    entry = next(t for t in detail["allowed_transitions"] if t["to"] == "in_development")
    assert entry["allowed"] is False and entry["override_possible"] is True
    status, body = transition(pid, a["task_id"], "in_development", override=True)
    assert status == 422 and body["error"]["details"][0]["field"] == "reason"
    status, body = transition(pid, a["task_id"], "in_development")
    assert status == 409  # override must be explicit
    status, body = transition(pid, a["task_id"], "in_development", override=True, reason="Hotfix needed today")
    assert status == 200 and body["data"]["status"] == "in_development"
    history = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": a["task_id"]})[1]["data"]["items"]
    assert history[0]["type"] == "transition" and history[0]["override"] is True
    assert history[0]["reason"] == "Hotfix needed today"
    audit = dash("GET /v1/audit")[1]["data"]["items"]
    record = next(r for r in audit if r["action"] == "work.task_dependency_override")
    assert record["target_id"] == a["task_id"] and record["details"]["unsatisfied"] == ["TASK-2"]
    # non-user actors can never override
    from shared.errors import ApiError
    from work import tasks

    c = create_task(pid, title="c", status="ready_for_development")
    add(pid, c["task_id"], b["task_id"])
    try:
        tasks.transition_task(
            account_of(), pid, c["task_id"], "in_development", "bot", actor_type="agent", override=True, reason="r"
        )
        raise AssertionError("expected dependencies_incomplete")
    except ApiError as exc:
        assert exc.code == "dependencies_incomplete"


def test_direct_and_indirect_cycles(aws):
    pid = create_project()
    a, b, c = (create_task(pid, title=t) for t in ("a", "b", "c"))
    assert add(pid, a["task_id"], b["task_id"])[0] == 201  # a waits for b
    status, body = add(pid, b["task_id"], a["task_id"])  # direct cycle
    assert status == 409 and body["error"]["code"] == "dependency_cycle"
    assert body["error"]["details"][0]["path"] == ["TASK-2", "TASK-1", "TASK-2"]
    assert add(pid, b["task_id"], c["task_id"], type="blocks")[0] == 201  # b waits for c
    status, body = add(pid, c["task_id"], a["task_id"])  # c -> a -> b -> c
    assert status == 409 and body["error"]["code"] == "dependency_cycle"
    assert body["error"]["details"][0]["path"] == ["TASK-3", "TASK-1", "TASK-2", "TASK-3"]
    # a non-gating edge may close a loop: it never blocks anyone
    assert add(pid, c["task_id"], a["task_id"], type="related")[0] == 201


def test_cross_project_dependencies_and_cycle(aws):
    p1, p2 = create_project(), create_project(name="Second")
    a = create_task(p1, title="a")
    b = create_task(p2, title="b")
    status, body = add(p1, a["task_id"], b["task_id"], project_id=p2)
    assert status == 201 and body["data"]["cross_project"] is True
    account = account_of()
    reverse = db.platform_table().get_item(
        Key={"pk": work_partition(account, p2), "sk": f"RDEP#{b['task_id']}#{a['task_id']}"}
    )
    assert reverse.get("Item", {}).get("dependent_project_id") == p1
    data = deps_of(p2, b["task_id"])[1]["data"]
    assert data["dependents"][0]["task"]["task_id"] == a["task_id"] and data["dependents"][0]["cross_project"]
    status, body = add(p2, b["task_id"], a["task_id"], project_id=p1)
    assert status == 409 and body["error"]["code"] == "dependency_cycle"
    assert transition(p1, a["task_id"], "ready_for_development")[0] == 200
    status, body = transition(p1, a["task_id"], "in_development")
    assert status == 409 and body["error"]["code"] == "dependencies_incomplete"
    graph = work("GET", "/dependency-graph", p1)[1]["data"]
    nodes = {n["task_id"]: n for n in graph["nodes"]}
    assert nodes[b["task_id"]]["cross_project"] is True and nodes[a["task_id"]]["cross_project"] is False
    assert graph["edges"] == [{"from": b["task_id"], "to": a["task_id"], "type": "prerequisite", "satisfied": False}]
    graph2 = work("GET", "/dependency-graph", p2)[1]["data"]
    assert {n["task_id"] for n in graph2["nodes"]} == {a["task_id"], b["task_id"]}
    assert len(graph2["edges"]) == 1


def test_cross_account_prerequisite_is_not_found(aws):
    pid = create_project()
    a = create_task(pid)
    pb = create_project("user-b", name="B")
    tb = create_task(pb, "user-b")
    status, _ = add(pid, a["task_id"], tb["task_id"], project_id=pb)
    assert status == 404
    status, _ = add(pid, a["task_id"], tb["task_id"])  # same id, own project: not found
    assert status == 404
    assert add(pid, a["task_id"], a["task_id"], project_id="prj_garbage")[0] == 404


def test_remove_dependency(aws):
    p1, p2 = create_project(), create_project(name="Second")
    a, b = create_task(p1, title="a"), create_task(p2, title="b")
    add(p1, a["task_id"], b["task_id"], project_id=p2)
    params = {"taskId": a["task_id"], "prerequisiteTaskId": b["task_id"]}
    status, body = work("DELETE", "/tasks/{taskId}/dependencies/{prerequisiteTaskId}", p1, params=params)
    assert status == 200 and body["data"] == {"deleted": True}
    assert deps_of(p1, a["task_id"])[1]["data"]["prerequisites"] == []
    assert deps_of(p2, b["task_id"])[1]["data"]["dependents"] == []
    assert work("DELETE", "/tasks/{taskId}/dependencies/{prerequisiteTaskId}", p1, params=params)[0] == 404
    bad = {"taskId": a["task_id"], "prerequisiteTaskId": "junk"}
    assert work("DELETE", "/tasks/{taskId}/dependencies/{prerequisiteTaskId}", p1, params=bad)[0] == 404


def test_cycle_search_is_bounded(aws, monkeypatch):
    monkeypatch.setattr(dependencies, "MAX_DFS_NODES", 2)
    pid = create_project()
    ts = [create_task(pid, title=f"t{i}") for i in range(5)]
    for left, right in itertools.pairwise(ts):
        assert add(pid, left["task_id"], right["task_id"])[0] == 201
    status, body = add(pid, ts[-1]["task_id"], create_task(pid, title="x")["task_id"])
    assert status == 201
    status, body = add(pid, create_task(pid, title="y")["task_id"], ts[0]["task_id"])
    assert status == 409 and body["error"]["code"] == "dependency_graph_too_large"


def test_cross_account_isolation_every_dependency_route(aws):
    pid = create_project()
    a, b = create_task(pid, title="a"), create_task(pid, title="b")
    add(pid, a["task_id"], b["task_id"])
    create_project("user-b", name="B")
    calls = [
        ("GET", "/tasks/{taskId}/dependencies", {"taskId": a["task_id"]}, None),
        ("POST", "/tasks/{taskId}/dependencies", {"taskId": a["task_id"]}, {"task_id": b["task_id"]}),
        (
            "DELETE",
            "/tasks/{taskId}/dependencies/{prerequisiteTaskId}",
            {"taskId": a["task_id"], "prerequisiteTaskId": b["task_id"]},
            None,
        ),
        ("GET", "/dependency-graph", {}, None),
    ]
    for method, path, params, body in calls:
        status, resp = work(method, path, pid, "user-b", params=params, body=body)
        assert status == 404, (method, path, resp)
    assert len(deps_of(pid, a["task_id"])[1]["data"]["prerequisites"]) == 1
