from __future__ import annotations

import pytest
from qa_helpers import create_case, create_plan, create_project, create_run, finalize, qa

from backend_helpers import dash
from shared import db

AGENT = "agt_" + "a" * 32
AGENT2 = "agt_" + "b" * 32


def get_plan(pid, plan_id, sub="user-a"):
    return qa("GET", "/plans/{planId}", pid, sub, params={"planId": plan_id})


def test_create_plan_with_cases_and_detail(aws):
    pid = create_project()
    c1, c2 = create_case(pid, title="One"), create_case(pid, title="Two")
    plan = create_plan(
        pid,
        [c2["case_id"], c1["case_id"]],
        description="Release 1",
        priority="high",
        assigned_testers=["alice@example.com"],
        environment="staging",
        repository="acme/app",
        target_branch="main",
        metadata={"release": "1.0"},
    )
    assert plan["plan_id"].startswith("tpl_") and plan["status"] == "draft" and plan["case_count"] == 2
    assert plan["progress"]["total"] == 2 and plan["progress"]["not_run"] == 2
    assert plan["progress"]["pass_rate"] is None and plan["progress"]["run_count"] == 0
    status, body = get_plan(pid, plan["plan_id"])
    assert status == 200
    detail = body["data"]
    assert [c["case_id"] for c in detail["cases"]] == [c2["case_id"], c1["case_id"]]
    assert detail["cases"][0]["position"] == 1 and detail["cases"][0]["case"]["title"] == "Two"
    activity = dash("GET /v1/activity", query={"category": "qa"})[1]["data"]["items"]
    assert any(e["type"] == "qa.plan_created" for e in activity)


@pytest.mark.parametrize(
    "payload,field",
    [
        ({}, "name"),
        ({"name": "p", "status": "archived"}, "status"),
        ({"name": "p", "priority": "x"}, "priority"),
        ({"name": "p", "environment": "qa"}, "environment"),
        ({"name": "p", "assigned_testers": [f"t{i}" for i in range(51)]}, "assigned_testers"),
        ({"name": "p", "repository": "bad"}, "repository"),
        ({"name": "p", "target_branch": "../x"}, "target_branch"),
        ({"name": "p", "case_ids": ["nope"]}, "case_ids[0]"),
        ({"name": "p", "case_ids": ["tc_" + "0" * 26]}, "case_ids[0]"),
        ({"name": "p", "unknown": 1}, "unknown"),
    ],
)
def test_validation(aws, payload, field):
    pid = create_project()
    status, body = qa("POST", "/plans", pid, body=payload)
    assert status == 422, body
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_archived_case_cannot_join(aws):
    pid = create_project()
    cid = create_case(pid)["case_id"]
    qa("POST", "/cases/{caseId}/archive", pid, params={"caseId": cid})
    status, body = qa("POST", "/plans", pid, body={"name": "p", "case_ids": [cid]})
    assert status == 422 and body["error"]["details"][0]["issue"] == "test case is archived"


def test_update_archive_and_concurrency(aws):
    pid = create_project()
    plan = create_plan(pid)
    pp = {"planId": plan["plan_id"]}
    status, body = qa("PATCH", "/plans/{planId}", pid, params=pp, body={"status": "ready", "expected_version": 1})
    assert status == 200 and body["data"]["status"] == "ready" and body["data"]["version"] == 2
    status, body = qa("PATCH", "/plans/{planId}", pid, params=pp, body={"name": "x", "expected_version": 1})
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, body = qa("PATCH", "/plans/{planId}", pid, params=pp, body={"case_ids": []})
    assert status == 422
    status, body = qa("POST", "/plans/{planId}/archive", pid, params=pp)
    assert status == 200 and body["data"]["status"] == "archived" and body["data"]["archived_at"]
    status, body = qa("PATCH", "/plans/{planId}", pid, params=pp, body={"status": "draft"})
    assert status == 200 and "archived_at" not in body["data"]
    actions = {a["action"] for a in dash("GET /v1/audit")[1]["data"]["items"]}
    assert {"qa.plan_created", "qa.plan_updated", "qa.plan_archived"} <= actions


def _plan_item(pid, plan_id):
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    from qa.keys import qa_partition

    return db.platform_table().get_item(Key={"pk": qa_partition(account_id, pid), "sk": f"PLAN#{plan_id}"})[
        "Item"
    ], account_id


def test_agent_tester_gsi(aws):
    pid = create_project()
    plan = create_plan(pid, assigned_testers=["bob", AGENT, AGENT2])
    item, account_id = _plan_item(pid, plan["plan_id"])
    assert item["gsi1pk"] == f"ACCT#{account_id}#QAAGENT#{AGENT}"
    assert item["gsi1sk"] == f"PLAN#{plan['plan_id']}"
    pp = {"planId": plan["plan_id"]}
    qa("PATCH", "/plans/{planId}", pid, params=pp, body={"assigned_testers": [AGENT2]})
    item, _ = _plan_item(pid, plan["plan_id"])
    assert item["gsi1pk"].endswith(AGENT2)
    qa("PATCH", "/plans/{planId}", pid, params=pp, body={"assigned_testers": ["bob"]})
    item, _ = _plan_item(pid, plan["plan_id"])
    assert "gsi1pk" not in item and "gsi1sk" not in item


def test_set_cases_pinning_and_limits(aws):
    pid = create_project()
    c1, c2, c3 = (create_case(pid, title=t) for t in ("A", "B", "C"))
    qa("PATCH", "/cases/{caseId}", pid, params={"caseId": c1["case_id"]}, body={"title": "A2"})
    plan = create_plan(pid, [c1["case_id"], c2["case_id"]])
    pp = {"planId": plan["plan_id"]}
    status, body = qa(
        "PUT",
        "/plans/{planId}/cases",
        pid,
        params=pp,
        body={"case_ids": [c3["case_id"], c1["case_id"]], "pinned_versions": {c1["case_id"]: 1}, "expected_version": 1},
    )
    assert status == 200, body
    detail = body["data"]
    assert detail["case_count"] == 2 and detail["version"] == 2
    assert [c["case_id"] for c in detail["cases"]] == [c3["case_id"], c1["case_id"]]
    assert detail["cases"][1]["pinned_version"] == 1 and "pinned_version" not in detail["cases"][0]
    # Pinned version must exist; ids must be in case_ids; stale versions conflict.
    bad = qa(
        "PUT",
        "/plans/{planId}/cases",
        pid,
        params=pp,
        body={"case_ids": [c1["case_id"]], "pinned_versions": {c1["case_id"]: 9}},
    )
    assert bad[0] == 422
    bad = qa(
        "PUT",
        "/plans/{planId}/cases",
        pid,
        params=pp,
        body={"case_ids": [c1["case_id"]], "pinned_versions": {c2["case_id"]: 1}},
    )
    assert bad[0] == 422
    bad = qa("PUT", "/plans/{planId}/cases", pid, params=pp, body={"case_ids": [c1["case_id"]], "expected_version": 1})
    assert bad[0] == 409
    bad = qa("PUT", "/plans/{planId}/cases", pid, params=pp, body={"case_ids": [c1["case_id"], c1["case_id"]]})
    assert bad[0] == 422
    bad = qa("PUT", "/plans/{planId}/cases", pid, params=pp, body={"case_ids": ["tc_" + "1" * 26] * 501})
    assert bad[0] == 422
    status, body = qa("PUT", "/plans/{planId}/cases", pid, params=pp, body={"case_ids": []})
    assert status == 200 and body["data"]["cases"] == [] and body["data"]["case_count"] == 0


def test_list_filters_sort_cursor_and_progress(aws):
    pid = create_project()
    cases = [create_case(pid, title=f"Case {i}") for i in range(3)]
    p1 = create_plan(pid, [c["case_id"] for c in cases], name="Alpha", priority="low")
    p2 = create_plan(pid, name="Beta checkout", priority="critical", description="payments")
    p3 = create_plan(pid, name="Gamma")
    qa("POST", "/plans/{planId}/archive", pid, params={"planId": p3["plan_id"]})
    run = create_run(pid, p1["plan_id"])
    finalize(pid, run["run_id"], cases[0]["case_id"], result="passed")
    finalize(pid, run["run_id"], cases[1]["case_id"], result="skipped")

    def names(query):
        status, body = qa("GET", "/plans", pid, query=query)
        assert status == 200, body
        return [p["name"] for p in body["data"]["items"]], body

    found, body = names({})
    assert set(found) == {"Alpha", "Beta checkout"}
    assert found[0] == "Alpha"  # newest updated first (the run moved Alpha to in_progress)
    alpha = next(p for p in body["data"]["items"] if p["name"] == "Alpha")
    progress = alpha["progress"]
    assert progress["total"] == 3 and progress["passed"] == 1 and progress["skipped"] == 1
    assert progress["not_run"] == 1 and progress["pass_rate"] == 50.0
    assert progress["run_count"] == 1 and progress["last_run_id"] == run["run_id"] and progress["last_run_at"]
    assert alpha["status"] == "in_progress"
    assert names({"status": "archived"})[0] == ["Gamma"]
    assert set(names({"status": "all"})[0]) == {"Alpha", "Beta checkout", "Gamma"}
    assert names({"q": "PAYMENTS"})[0] == ["Beta checkout"]
    assert names({"sort": "priority"})[0] == ["Beta checkout", "Alpha"]
    assert names({"sort": "name"})[0] == ["Alpha", "Beta checkout"]
    _status, body = qa("GET", "/plans", pid, query={"sort": "name", "limit": "1"})
    cursor = body["pagination"]["next_cursor"]
    _status, body = qa("GET", "/plans", pid, query={"sort": "name", "limit": "1", "cursor": cursor})
    assert [p["name"] for p in body["data"]["items"]] == ["Beta checkout"]
    assert qa("GET", "/plans", pid, query={"cursor": "tampered!"})[0] == 400
    assert qa("GET", "/plans", pid, query={"status": "bogus"})[0] == 422
    detail = get_plan(pid, p1["plan_id"])[1]["data"]
    by_case = {c["case_id"]: c for c in detail["cases"]}
    assert by_case[cases[0]["case_id"]]["latest_result"] == "passed"
    assert by_case[cases[0]["case_id"]]["latest_run_id"] == run["run_id"]
    assert "latest_result" not in by_case[cases[2]["case_id"]]
    assert p2["progress"]["pass_rate"] is None


def test_duplicate_preserves_history(aws):
    pid = create_project()
    c1, c2 = create_case(pid, title="One"), create_case(pid, title="Two")
    source = create_plan(pid, [c1["case_id"], c2["case_id"]], name="Source", assigned_testers=[AGENT], feature="Login")
    qa(
        "PUT",
        "/plans/{planId}/cases",
        pid,
        params={"planId": source["plan_id"]},
        body={"case_ids": [c1["case_id"], c2["case_id"]], "pinned_versions": {c2["case_id"]: 1}},
    )
    run = create_run(pid, source["plan_id"])
    finalize(pid, run["run_id"], c1["case_id"], result="failed")
    status, body = qa("POST", "/plans/{planId}/duplicate", pid, params={"planId": source["plan_id"]}, body={})
    assert status == 201, body
    copy = body["data"]
    assert copy["plan_id"] != source["plan_id"] and copy["name"] == "Copy of Source"
    assert copy["status"] == "draft" and copy["source_plan_id"] == source["plan_id"]
    assert copy["feature"] == "Login" and copy["assigned_testers"] == [AGENT] and copy["case_count"] == 2
    assert copy["progress"]["run_count"] == 0
    copy_detail = get_plan(pid, copy["plan_id"])[1]["data"]
    assert [c["case_id"] for c in copy_detail["cases"]] == [c1["case_id"], c2["case_id"]]
    assert copy_detail["cases"][1]["pinned_version"] == 1
    # Source and its run are untouched.
    src = get_plan(pid, source["plan_id"])[1]["data"]
    assert src["progress"]["run_count"] == 1 and src["progress"]["failed"] == 1
    status, body = qa("GET", "/runs/{runId}", pid, params={"runId": run["run_id"]})
    assert body["data"]["plan_id"] == source["plan_id"]
    runs = qa("GET", "/runs", pid, query={"plan_id": copy["plan_id"]})[1]["data"]["items"]
    assert runs == []
    status, body = qa(
        "POST", "/plans/{planId}/duplicate", pid, params={"planId": source["plan_id"]}, body={"name": "Named copy"}
    )
    assert body["data"]["name"] == "Named copy"
    assert any(a["action"] == "qa.plan_duplicated" for a in dash("GET /v1/audit")[1]["data"]["items"])


def test_create_plan_from_recommendation_helper(aws):
    from qa import plans

    pid = create_project()
    cid = create_case(pid)["case_id"]
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    rec_id = "rrc_" + "0" * 26
    plan = plans.create_plan_from_recommendation(
        account_id,
        pid,
        name="Regression",
        case_ids=[cid],
        recommendation={"recommendation_id": rec_id},
        actor="tester",
    )
    assert plan["recommendation_id"] == rec_id and plan["case_count"] == 1 and plan["status"] == "ready"


def test_isolation(aws):
    pid = create_project()
    cid = create_case(pid)["case_id"]
    plan = create_plan(pid, [cid])
    pp = {"planId": plan["plan_id"]}
    pid_b = create_project("user-b", "B")
    assert get_plan(pid, plan["plan_id"], "user-b")[0] == 404
    assert qa("GET", "/plans", pid, "user-b")[0] == 404
    assert qa("PATCH", "/plans/{planId}", pid, "user-b", params=pp, body={"name": "x"})[0] == 404
    assert qa("POST", "/plans/{planId}/archive", pid, "user-b", params=pp)[0] == 404
    assert qa("POST", "/plans/{planId}/duplicate", pid, "user-b", params=pp, body={})[0] == 404
    assert qa("PUT", "/plans/{planId}/cases", pid, "user-b", params=pp, body={"case_ids": []})[0] == 404
    # Account B cannot see A's plan through its own project, nor add A's cases.
    assert get_plan(pid_b, plan["plan_id"], "user-b")[0] == 404
    status, _body = qa("POST", "/plans", pid_b, "user-b", body={"name": "p", "case_ids": [cid]})
    assert status == 422
    assert get_plan(pid, plan["plan_id"])[1]["data"]["case_count"] == 1
