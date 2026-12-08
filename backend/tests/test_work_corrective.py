"""Defect-to-task: corrective task creation, duplicate prevention and the retest flow (never closes defects)."""

from __future__ import annotations

import threading

import pytest
from work_helpers import create_project, work

from backend_helpers import dash
from qa import common as qa_c
from qa.keys import qa_partition
from shared import db
from shared.platform_keys import acct, repo_partition
from work import corrective
from work.keys import work_partition

QA = "/v1/qa/projects/{projectId}"


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def qa_call(method, path, project, sub="user-a", params=None, **kw):
    return dash(f"{method} {QA}{path}", sub, path_params={"projectId": project, **(params or {})}, **kw)


def create_defect(project, sub="user-a", **fields):
    account = account_of(sub)
    evid = qa_c.new_id("evidence")
    db.platform_table().put_item(
        Item={"pk": qa_partition(account, project), "sk": f"EVID#{evid}", "account_id": account, "evidence_id": evid}
    )
    payload = {
        "title": "Checkout button does nothing",
        "severity": "critical",
        "reproduction_steps": "1. Open cart\n2. Click checkout",
        "expected_behavior": "Payment page opens",
        "actual_behavior": "Nothing happens",
        "evidence_ids": [evid],
        "repository": "acme/shop",
        **fields,
    }
    status, body = qa_call("POST", "/defects", project, sub, body=payload)
    assert status == 201, body
    return body["data"]


def corrective_call(project, defect_id, sub="user-a", body=None):
    return qa_call(
        "POST", "/defects/{defectId}/corrective-task", project, sub, params={"defectId": defect_id}, body=body or {}
    )


def get_defect(project, defect_id, sub="user-a"):
    status, body = qa_call("GET", "/defects/{defectId}", project, sub, params={"defectId": defect_id})
    assert status == 200, body
    return body["data"]


def task_count(project, sub="user-a"):
    status, body = work("GET", "/tasks", project, sub, query={"limit": "100"})
    assert status == 200, body
    return len(items_of(body))


def items_of(body):
    """List payload (``{items: [...]}`` or a bare list, whichever the tasks module returns)."""
    data = body["data"]
    return data["items"] if isinstance(data, dict) else data


def set_task(project, task_id, sub="user-a", **fields):
    account = account_of(sub)
    db.platform_table().update_item(
        Key={"pk": work_partition(account, project), "sk": f"TASK#{task_id}"},
        UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(fields))),
        ExpressionAttributeNames={f"#k{i}": k for i, k in enumerate(fields)},
        ExpressionAttributeValues={f":v{i}": v for i, v in enumerate(fields.values())},
    )


def test_creates_corrective_task_from_defect(aws):
    pid = create_project()
    defect = create_defect(pid)
    status, body = corrective_call(pid, defect["defect_id"], body={"acceptance_criteria": ["No console errors"]})
    assert status == 201, body
    assert body["data"]["created"] is True
    task = body["data"]["task"]
    assert task["title"] == "Fix DEF-1: Checkout button does nothing"
    assert task["type"] == "defect" and task["priority"] == "critical" and task["severity"] == "critical"
    assert task["defect_ids"] == [defect["defect_id"]]
    assert task["repository"] == "acme/shop"
    assert "1. Open cart" in task["description"] and "Nothing happens" in task["description"]
    first, second = task["acceptance_criteria"]
    assert first["text"] == "Defect DEF-1 retest passes" and first["met"] is False
    assert first["evidence"]["ref"] == defect["evidence_ids"][0]
    assert second["text"] == "No console errors"
    updated = get_defect(pid, defect["defect_id"])
    assert updated["corrective_task_id"] == task["task_id"]
    assert updated["version"] == defect["version"] + 1
    assert updated["status"] == "open"  # creating a task never moves the defect
    assert any(h.get("fields") == ["corrective_task_id"] for h in updated["history"])


def test_from_failed_execution_links_test_case(aws):
    pid = create_project()
    status, body = qa_call(
        "POST", "/cases", pid, body={"title": "Pay", "steps": [{"instruction": "Pay", "expected_result": "Paid"}]}
    )
    case_id = body["data"]["case_id"]
    status, body = qa_call("POST", "/plans", pid, body={"name": "P", "case_ids": [case_id]})
    status, body = qa_call("POST", "/runs", pid, body={"plan_id": body["data"]["plan_id"], "environment": "staging"})
    run_id = body["data"]["run_id"]
    status, body = qa_call(
        "POST",
        "/runs/{runId}/executions/{caseId}/finalize",
        pid,
        params={"runId": run_id, "caseId": case_id},
        body={"result": "failed"},
    )
    assert status == 200, body
    status, body = qa_call("POST", "/defects", pid, body={"run_id": run_id, "case_id": case_id, "severity": "low"})
    assert status == 201, body
    status, body = corrective_call(pid, body["data"]["defect_id"])
    assert status == 201, body
    task = body["data"]["task"]
    assert task["test_case_ids"] == [case_id] and task["priority"] == "low"


def test_duplicate_requests_return_the_existing_task(aws):
    pid = create_project()
    defect = create_defect(pid)
    status, first = corrective_call(pid, defect["defect_id"])
    assert status == 201
    status, again = corrective_call(pid, defect["defect_id"], body={"priority": "low"})
    assert status == 200 and again["data"]["created"] is False
    assert again["data"]["task"]["task_id"] == first["data"]["task"]["task_id"]
    assert task_count(pid) == 1


def test_concurrent_request_during_creation_never_duplicates(aws, monkeypatch):
    """A second request arriving while the first is creating the task sees the claim and backs off."""
    from work import tasks

    pid = create_project()
    account = account_of()
    defect = create_defect(pid)
    monkeypatch.setattr(corrective, "CLAIM_WAIT_SECONDS", 0)
    original = tasks.create_task
    inner: dict = {}

    def racing_create(*args, **kwargs):
        try:
            corrective.create_corrective_task(account, pid, defect["defect_id"], {}, "other@example.com")
        except Exception as exc:
            inner["error"] = exc
        return original(*args, **kwargs)

    monkeypatch.setattr(tasks, "create_task", racing_create)
    task, created = corrective.create_corrective_task(account, pid, defect["defect_id"], {}, "a@example.com")
    assert created is True
    assert getattr(inner["error"], "code", None) == "corrective_task_in_progress"
    monkeypatch.setattr(tasks, "create_task", original)
    again, created = corrective.create_corrective_task(account, pid, defect["defect_id"], {}, "b@example.com")
    assert created is False and again["task_id"] == task["task_id"]
    assert task_count(pid) == 1


def test_parallel_threads_create_exactly_one_task(aws, monkeypatch):
    from backend_helpers import serialize_moto

    serialize_moto(monkeypatch)  # moto is not thread-safe; requests are atomic, threads race between them
    pid = create_project()
    account = account_of()
    defect = create_defect(pid)
    monkeypatch.setattr(corrective, "CLAIM_WAIT_SECONDS", 20)
    monkeypatch.setattr(corrective, "CLAIM_POLL_SECONDS", 0.05)
    results: list = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        try:
            results.append(corrective.create_corrective_task(account, pid, defect["defect_id"], {}, "a@example.com"))
        except Exception as exc:
            results.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(isinstance(r, tuple) for r in results), results
    assert sum(1 for _, created in results if created) == 1
    assert len({task["task_id"] for task, _ in results}) == 1
    assert task_count(pid) == 1


def test_failed_creation_releases_claim(aws):
    pid = create_project()
    defect = create_defect(pid)
    status, body = corrective_call(pid, defect["defect_id"], body={"assigned_agent_id": "agt_" + "0" * 32})
    assert status == 422, body  # unknown agent: rejected by task validation
    status, body = corrective_call(pid, defect["defect_id"])
    assert status == 201, body


def test_stale_claim_is_taken_over(aws):
    pid = create_project()
    account = account_of()
    defect = create_defect(pid)
    db.platform_table().put_item(
        Item={
            "pk": work_partition(account, pid),
            "sk": f"CORR#{defect['defect_id']}",
            "account_id": account,
            "defect_id": defect["defect_id"],
            "state": "pending",
            "claim_id": "dead",
            "claimed_at": "2020-01-01T00:00:00Z",
        }
    )
    status, body = corrective_call(pid, defect["defect_id"])
    assert status == 201, body


def test_validation_and_unknown_defect(aws):
    pid = create_project()
    defect = create_defect(pid)
    status, _ = corrective_call(pid, defect["defect_id"], body={"title": "x"})
    assert status == 422
    status, _ = corrective_call(pid, "def_" + "0" * 26)
    assert status == 404
    status, _ = corrective_call(pid, "nope")
    assert status == 404


def _ready_task(pid, sub="user-a", *, defect_status="in_development"):
    account = account_of(sub)
    defect = create_defect(pid, sub)
    if defect_status != "open":
        status, body = qa_call(
            "PATCH",
            "/defects/{defectId}",
            pid,
            sub,
            params={"defectId": defect["defect_id"]},
            body={"status": defect_status},
        )
        assert status == 200, body
    status, body = corrective_call(pid, defect["defect_id"], sub)
    task = body["data"]["task"]
    db.platform_table().put_item(
        Item={
            "pk": acct(account),
            "sk": "REPO#9",
            "account_id": account,
            "repo_id": 9,
            "full_name": "acme/shop",
            "tracked": True,
        }
    )
    db.platform_table().put_item(
        Item={
            "pk": repo_partition(account, 9),
            "sk": "PR#0000000011",
            "account_id": account,
            "number": 11,
            "merged": True,
        }
    )
    set_task(pid, task["task_id"], sub, pull_requests=[{"repository": "acme/shop", "number": 11}])
    return task, defect


def retest_get(pid, task_id, sub="user-a"):
    return work("GET", "/tasks/{taskId}/retest", pid, sub, params={"taskId": task_id})


def retest_post(pid, task_id, sub="user-a", **body):
    return work("POST", "/tasks/{taskId}/request-retest", pid, sub, params={"taskId": task_id}, body=body)


def test_retest_recommendation_and_request_never_close(aws):
    pid = create_project()
    task, defect = _ready_task(pid)
    status, body = retest_get(pid, task["task_id"])
    assert status == 200 and body["data"]["recommend"] is False  # task still in backlog
    status, body = retest_post(pid, task["task_id"])
    assert status == 409 and body["error"]["code"] == "task_not_ready_for_retest"
    set_task(pid, task["task_id"], status="ready_for_qa")
    status, body = retest_get(pid, task["task_id"])
    assert body["data"]["recommend"] is True
    assert body["data"]["defects"] == [
        {"defect_id": defect["defect_id"], "key": "DEF-1", "status": "in_development", "can_move": True}
    ]
    assert any("merged" in r for r in body["data"]["reasons"])
    status, body = retest_post(pid, task["task_id"], note="Fixed in #11")
    assert status == 200, body
    assert body["data"]["moved"][0]["status"] == "ready_for_retest"
    assert body["data"]["recommend"] is False  # nothing left to move
    after = get_defect(pid, defect["defect_id"])
    assert after["status"] == "ready_for_retest" and after.get("retest_result") is None
    assert "closed" not in [h.get("to_status") for h in after["history"]]
    status, body = retest_post(pid, task["task_id"])
    assert body["data"]["moved"] == [] and body["data"]["skipped"][0]["reason"] == "already awaiting retest"
    # Even a verified task never verifies or closes the defect.
    set_task(pid, task["task_id"], status="verified")
    retest_post(pid, task["task_id"])
    assert get_defect(pid, defect["defect_id"])["status"] == "ready_for_retest"
    status, body = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": task["task_id"]})
    assert any("Retest requested for DEF-1" in (h.get("reason") or "") for h in items_of(body))


def test_request_retest_skips_defects_that_cannot_move(aws):
    pid = create_project()
    task, defect = _ready_task(pid, defect_status="open")
    set_task(pid, task["task_id"], status="ready_for_qa")
    status, body = retest_get(pid, task["task_id"])
    assert body["data"]["recommend"] is False
    status, body = retest_post(pid, task["task_id"])
    assert status == 200 and body["data"]["moved"] == []
    assert "cannot move from open" in body["data"]["skipped"][0]["reason"]
    assert get_defect(pid, defect["defect_id"])["status"] == "open"


@pytest.mark.parametrize("sub", ["user-b"])
def test_cross_account_access_is_404(aws, sub):
    pid = create_project("user-a")
    task, defect = _ready_task(pid)
    dash("GET /v1/account", sub)
    status, _ = corrective_call(pid, defect["defect_id"], sub)
    assert status == 404
    status, _ = retest_get(pid, task["task_id"], sub)
    assert status == 404
    status, _ = retest_post(pid, task["task_id"], sub)
    assert status == 404
    own = create_project(sub, name="B")
    status, _ = corrective_call(own, defect["defect_id"], sub)
    assert status == 404
    status, _ = retest_get(own, task["task_id"], sub)
    assert status == 404
    assert get_defect(pid, defect["defect_id"])["status"] == "in_development"
