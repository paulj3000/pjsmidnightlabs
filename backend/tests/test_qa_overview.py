"""QA Manager overview, project summary and agent summary."""

from __future__ import annotations

from datetime import timedelta

from backend_helpers import dash
from qa import common
from qa.keys import qa_agent_gsi, qa_partition
from shared import db
from shared.timeutil import iso, now

SHA = "e" * 40


def new_project(sub="user-a", name="QA project"):
    status, body = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, body
    return body["data"]["project_id"]


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def put(project, sk, sub="user-a", **fields):
    account = account_of(sub)
    db.platform_table().put_item(
        Item={"pk": qa_partition(account, project), "sk": sk, "account_id": account, "project_id": project, **fields}
    )


def ago(days=0, hours=0):
    return iso(now() - timedelta(days=days, hours=hours))


def seed(project, sub="user-a"):
    """Two cases in a live plan (one passed, one never run), one archived case, a run with executions, etc."""
    plan_id = common.new_id("plan")
    put(
        project,
        f"PLAN#{plan_id}",
        sub,
        plan_id=plan_id,
        name="Checkout",
        status="in_progress",
        subsystem="payments",
        updated_at=ago(1),
        created_at=ago(2),
        version=1,
        case_count=2,
        assigned_testers=[],
    )
    cases = [common.new_id("case") for _ in range(3)]
    put(
        project,
        f"CASE#{cases[0]}",
        sub,
        case_id=cases[0],
        title="Pay",
        test_type="manual",
        status="active",
        latest_result="passed",
        latest_environment="staging",
        automated_test_id="suite::pay",
    )
    put(project, f"CASE#{cases[1]}", sub, case_id=cases[1], title="Refund", test_type="security", status="active")
    put(project, f"CASE#{cases[2]}", sub, case_id=cases[2], title="Old", test_type="manual", status="archived")
    for idx, case_id in enumerate(cases[:2]):
        put(project, f"PLANCASE#{plan_id}#{case_id}", sub, plan_id=plan_id, case_id=case_id, position=idx)
    run_id = common.new_id("run")
    put(
        project,
        f"RUN#{run_id}",
        sub,
        run_id=run_id,
        plan_id=plan_id,
        status="completed",
        environment="staging",
        commit_sha=SHA,
        started_at=ago(1, 1),
        completed_at=ago(1),
        counts={"total": 2, "passed": 1, "failed": 1},
    )
    for case_id, result in ((cases[0], "passed"), (cases[1], "failed")):
        put(
            project,
            f"EXEC#{run_id}#{case_id}",
            sub,
            run_id=run_id,
            case_id=case_id,
            result=result,
            finalized=True,
            finalized_at=ago(1),
            case_snapshot={"test_type": "manual" if result == "passed" else "security"},
        )
    active_run = common.new_id("run")
    put(
        project,
        f"RUN#{active_run}",
        sub,
        run_id=active_run,
        plan_id=plan_id,
        status="in_progress",
        environment="dev",
        started_at=ago(0, 1),
    )
    for key, severity, status in (
        ("DEF-1", "critical", "open"),
        ("DEF-2", "high", "retesting"),
        ("DEF-3", "low", "closed"),
    ):
        did = common.new_id("defect")
        put(
            project,
            f"DEFECT#{did}",
            sub,
            defect_id=did,
            key=key,
            severity=severity,
            status=status,
            environment="staging",
            updated_at=ago(1),
            title=key,
            priority="medium",
        )
    report_id = common.new_id("report")
    put(
        project,
        f"AREPORT#{report_id}",
        sub,
        report_id=report_id,
        suite="unit",
        branch="main",
        outcome="passed",
        pass_rate=100,
        received_at=ago(2),
        environment="staging",
        totals={"total": 1, "passed": 1},
    )
    rec_id = common.new_id("recommendation")
    put(project, f"RREC#{rec_id}", sub, recommendation_id=rec_id, status="proposed", created_at=ago(1))
    rc_id = common.new_id("release")
    put(
        project,
        f"RC#{rc_id}",
        sub,
        rc_id=rc_id,
        name="v2",
        status="in_progress",
        environment="staging",
        updated_at=ago(1),
        commits=[],
        gates=[],
        version=1,
    )
    return {"plan_id": plan_id, "cases": cases, "run_id": run_id}


def overview(sub="user-a", **query):
    status, body = dash("GET /v1/qa/overview", sub, query=query or None)
    assert status == 200, body
    return body["data"]


def test_empty_overview_has_null_percentages(aws):
    new_project()
    data = overview()
    assert data["latest_results"]["pass_rate"] is None and data["historical_results"]["pass_rate"] is None
    assert data["projects_included"] == 1 and data["partial"] is False and data["project_id"] is None
    assert len(data["manual_trend"]) == 14 and len(data["automated"]["trend"]) == 14
    assert data["awaiting_execution"] == 0


def test_nothing_ran_keeps_percentages_null(aws):
    project = new_project()
    plan_id = common.new_id("plan")
    put(project, f"PLAN#{plan_id}", plan_id=plan_id, name="P", status="ready")
    case_id = common.new_id("case")
    put(project, f"CASE#{case_id}", case_id=case_id, test_type="manual", status="active", latest_result="not_run")
    put(project, f"PLANCASE#{plan_id}#{case_id}", plan_id=plan_id, case_id=case_id)
    data = overview()
    assert data["latest_results"]["total"] == 1 and data["latest_results"]["not_run"] == 1
    assert data["latest_results"]["pass_rate"] is None
    assert data["awaiting_execution"] == 1


def test_overview_counts(aws):
    project = new_project()
    seed(project)
    data = overview()
    assert data["plans"] == {"total": 1, "by_status": {"in_progress": 1}}
    assert data["cases"] == {"total": 2, "by_type": {"manual": 1, "security": 1}}
    assert data["runs"] == {"active": 1, "completed_recent": 1}
    latest = data["latest_results"]
    assert latest["passed"] == 1 and latest["not_run"] == 1 and latest["pass_rate"] == 100.0
    hist = data["historical_results"]
    assert hist["total"] == 2 and hist["failed"] == 1 and hist["pass_rate"] == 50.0
    assert data["awaiting_execution"] == 1
    assert data["defects"] == {
        "open": 2,
        "critical_open": 1,
        "high_open": 1,
        "awaiting_retest": 1,
        "by_severity": {"critical": 1, "high": 1},
    }
    assert data["automated"]["reports_recent"] == 1
    assert data["automated"]["latest_outcomes"][0]["suite"] == "unit"
    assert sum(d["executions"] for d in data["manual_trend"]) == 2
    assert sum(d["passed"] for d in data["automated"]["trend"]) == 1
    assert data["regression"]["proposed"] == 1 and len(data["regression"]["recent"]) == 1
    assert data["readiness"][0]["name"] == "v2"


def test_overview_filters(aws):
    project = new_project()
    other = new_project(name="Other")
    seed(project)
    seed(other)
    assert overview()["cases"]["total"] == 4
    assert overview(project_id=project)["cases"]["total"] == 2
    data = overview(test_type="security")
    assert data["cases"]["total"] == 2 and data["historical_results"]["failed"] == 2
    assert data["historical_results"]["passed"] == 0
    data = overview(severity="critical")
    assert data["defects"]["open"] == 2 and data["defects"]["high_open"] == 0
    data = overview(environment="prod")
    assert data["runs"]["completed_recent"] == 0 and data["latest_results"]["pass_rate"] is None
    assert data["readiness"] == []
    assert overview(subsystem="payments")["plans"]["total"] == 2
    data = overview(subsystem="search")
    assert data["plans"]["total"] == 0 and data["cases"]["total"] == 0
    data = overview(**{"from": ago(30)[:10], "to": ago(5)[:10]})
    assert data["historical_results"]["total"] == 0 and data["automated"]["reports_recent"] == 0
    for bad in ({"environment": "moon"}, {"test_type": "x"}, {"severity": "x"}, {"from": "yesterday"}):
        assert dash("GET /v1/qa/overview", query=bad)[0] == 400


def test_overview_partial_when_projects_capped(aws, monkeypatch):
    from qa import overview as module

    monkeypatch.setattr(module, "MAX_PROJECTS", 1)
    new_project()
    new_project(name="Second")
    data = overview()
    assert data["projects_included"] == 1 and data["partial"] is True


def test_project_summary(aws):
    project = new_project()
    ids = seed(project)
    status, body = dash("GET /v1/qa/projects/{projectId}/summary", path_params={"projectId": project})
    assert status == 200, body
    data = body["data"]
    assert data["project_id"] == project
    assert [p["plan_id"] for p in data["plans"]] == [ids["plan_id"]]
    assert data["coverage"] == {
        "cases": 2,
        "cases_in_plans": 2,
        "automated_linked": 1,
        "by_type": {"manual": 1, "security": 1},
    }
    assert len(data["recent_runs"]) == 2
    assert [d["key"] for d in data["open_defects"]] == ["DEF-1", "DEF-2"]
    assert len(data["latest_automated"]) == 1 and len(data["readiness"]) == 1


def test_agent_summary_lists_plans_and_defects(aws):
    project = new_project()
    agent = "agt_" + "a" * 32
    account = account_of()
    plan_id = common.new_id("plan")
    put(
        project,
        f"PLAN#{plan_id}",
        plan_id=plan_id,
        name="Agent plan",
        status="ready",
        assigned_testers=[agent],
        gsi1pk=qa_agent_gsi(account, agent),
        gsi1sk=f"PLAN#{plan_id}",
    )
    status, body = dash("GET /v1/qa/agents/{agentId}", path_params={"agentId": agent})
    assert status == 200 and [p["plan_id"] for p in body["data"]["plans"]] == [plan_id]
    assert body["data"]["defects"] == [] and body["data"]["agent_id"] == agent
    assert dash("GET /v1/qa/agents/{agentId}", path_params={"agentId": "agt_XYZ"})[0] == 404


def test_account_isolation(aws):
    project = new_project()
    seed(project)
    new_project("user-b", "B")
    data = overview("user-b")
    assert data["cases"]["total"] == 0 and data["defects"]["open"] == 0 and data["projects_included"] == 1
    assert dash("GET /v1/qa/overview", "user-b", query={"project_id": project})[0] == 404
    assert dash("GET /v1/qa/projects/{projectId}/summary", "user-b", path_params={"projectId": project})[0] == 404
