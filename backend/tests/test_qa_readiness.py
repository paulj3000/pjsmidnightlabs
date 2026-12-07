"""QA Manager release readiness: strict gate evaluation against the release commits, approval rules."""

from __future__ import annotations

import pytest

from backend_helpers import dash
from qa import common
from qa.keys import qa_partition
from shared import db

SHA = "c" * 40
OTHER = "d" * 40
BASE = "/v1/qa/projects/{projectId}/releases"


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


def seed_plan(project, name="Checkout"):
    plan_id = common.new_id("plan")
    put(project, f"PLAN#{plan_id}", plan_id=plan_id, name=name, status="ready")
    return plan_id


def seed_run(project, plan_id, results, *, commit=SHA, env="staging", completed_at="2026-12-01T10:00:00.000Z"):
    run_id = common.new_id("run")
    put(
        project,
        f"RUN#{run_id}",
        run_id=run_id,
        plan_id=plan_id,
        status="completed",
        commit_sha=commit,
        environment=env,
        completed_at=completed_at,
    )
    for idx, result in enumerate(results):
        case_id = common.new_id("case")
        finalized = result != "unfinalized"
        put(
            project,
            f"EXEC#{run_id}#{case_id}",
            run_id=run_id,
            case_id=case_id,
            result="passed" if not finalized else result,
            finalized=finalized,
            case_snapshot={"title": f"Case {idx}"},
        )
    return run_id


def seed_report(project, suite, outcome, *, commit=SHA, received_at="2026-12-01T10:00:00.000Z"):
    report_id = common.new_id("report")
    put(
        project,
        f"AREPORT#{report_id}",
        report_id=report_id,
        suite=suite,
        outcome=outcome,
        commit_sha=commit,
        repository="acme/web",
        received_at=received_at,
    )
    return report_id


def gate(kind, required=True, **config):
    return {"type": kind, "required": required, "config": config}


def create_rc(project, gates=None, sub="user-a", **fields):
    payload = {
        "name": "v1.0",
        "environment": "staging",
        "commits": [{"repository": "acme/web", "commit_sha": SHA, "pull_number": 5}],
        **fields,
    }
    if gates is not None:
        payload["gates"] = gates
    status, body = dash(f"POST {BASE}", sub, path_params={"projectId": project}, body=payload)
    assert status == 201, body
    return body["data"]


def assess(project, rc_id, sub="user-a"):
    status, body = dash(f"POST {BASE}/{{rcId}}/assess", sub, path_params={"projectId": project, "rcId": rc_id})
    assert status == 200, body
    return body["data"]


def decide(project, rc_id, decision, sub="user-a", **extra):
    return dash(
        f"POST {BASE}/{{rcId}}/decision",
        sub,
        path_params={"projectId": project, "rcId": rc_id},
        body={"decision": decision, **extra},
    )


def result_of(assessment, kind):
    return next(r for r in assessment["results"] if r["type"] == kind)


# ---------------------------------------------------------------- CRUD


def test_create_uses_default_gates_and_validates_commits(aws):
    project = new_project()
    rc = create_rc(project)
    assert rc["status"] == "not_assessed"
    assert [g["gate_id"] for g in rc["gates"]] == [f"g{i + 1}" for i in range(len(rc["gates"]))]
    assert {g["type"] for g in rc["gates"]} >= {"manual_plans", "owner_approval"}
    for commits in (
        [{"repository": "acme/web", "commit_sha": "abc1234"}],
        [{"repository": "bad repo", "commit_sha": SHA}],
        [{"repository": "acme/web", "commit_sha": SHA, "pull_number": 0}],
        [{"repository": "acme/web", "commit_sha": SHA}] * 21,
    ):
        status, body = dash(
            f"POST {BASE}",
            path_params={"projectId": project},
            body={"name": "x", "environment": "dev", "commits": commits},
        )
        assert status == 422, commits
    status, body = dash(f"POST {BASE}", path_params={"projectId": project}, body={"name": "x"})
    assert status == 422 and body["error"]["details"][0]["field"] == "environment"


def test_patch_with_concurrency_and_reset(aws):
    project = new_project()
    rc = create_rc(project, [gate("defect_threshold")])
    assert assess(project, rc["rc_id"])["status"] == "ready_for_approval"
    path = {"projectId": project, "rcId": rc["rc_id"]}
    status, body = dash(f"PATCH {BASE}/{{rcId}}", path_params=path, body={"notes": "hi", "expected_version": 1})
    assert status == 409
    status, body = dash(f"PATCH {BASE}/{{rcId}}", path_params=path, body={"notes": "hi", "expected_version": 2})
    assert status == 200 and body["data"]["status"] == "ready_for_approval"
    status, body = dash(
        f"PATCH {BASE}/{{rcId}}", path_params=path, body={"commits": [{"repository": "acme/web", "commit_sha": OTHER}]}
    )
    assert body["data"]["status"] == "not_assessed" and "latest_assessment_id" not in body["data"]
    assert decide(project, rc["rc_id"], "approve")[0] == 409


# ---------------------------------------------------------------- manual plans


def test_manual_plan_results_on_other_commits_never_count(aws):
    project = new_project()
    plan_id = seed_plan(project)
    seed_run(project, plan_id, ["passed", "passed"], commit=OTHER)
    seed_run(project, plan_id, ["passed"], env="prod")
    rc = create_rc(project, [gate("manual_plans", plan_ids=[plan_id])])
    result = result_of(assess(project, rc["rc_id"]), "manual_plans")
    assert result["result"] == "incomplete"
    seed_run(project, plan_id, ["passed", "not_applicable"], commit=SHA[:10])
    assessment = assess(project, rc["rc_id"])
    assert result_of(assessment, "manual_plans")["result"] == "passed"
    assert assessment["status"] == "ready_for_approval"
    assert assessment["commits"] == [{"repository": "acme/web", "commit_sha": SHA, "pull_number": 5}]


@pytest.mark.parametrize(
    "results,expected",
    [
        (["passed", "failed"], "failed"),
        (["passed", "blocked"], "failed"),
        (["passed", "skipped"], "incomplete"),
        (["passed", "not_run"], "incomplete"),
        (["passed", "unfinalized"], "incomplete"),
        (["not_applicable"], "incomplete"),
    ],
)
def test_manual_plan_strictness(aws, results, expected):
    project = new_project()
    plan_id = seed_plan(project)
    seed_run(project, plan_id, results)
    rc = create_rc(project, [gate("manual_plans", plan_ids=[plan_id])])
    assessment = assess(project, rc["rc_id"])
    result = result_of(assessment, "manual_plans")
    assert result["result"] == expected, result
    assert assessment["status"] == ("blocked" if expected == "failed" else "in_progress")
    if expected == "failed":
        assert any("Case 1" in d for d in result["details"])


def test_latest_run_wins_and_no_plans_is_incomplete(aws):
    project = new_project()
    plan_id = seed_plan(project)
    seed_run(project, plan_id, ["failed"], completed_at="2026-12-01T10:00:00.000Z")
    seed_run(project, plan_id, ["passed"], completed_at="2026-12-02T10:00:00.000Z")
    rc = create_rc(project, [gate("manual_plans", plan_ids=[plan_id]), gate("manual_plans")])
    results = assess(project, rc["rc_id"])["results"]
    assert [r["result"] for r in results] == ["passed", "incomplete"]
    assert results[1]["summary"] == "No plans configured"


# ---------------------------------------------------------------- unknown never passes


def test_missing_evidence_is_unknown_never_passed(aws):
    project = new_project()
    rc = create_rc(
        project,
        [gate("automated_suites"), gate("github_checks"), gate("code_review", min_approvals=1), gate("owner_approval")],
        commits=[{"repository": "acme/web", "commit_sha": SHA}],
    )
    assessment = assess(project, rc["rc_id"])
    assert [r["result"] for r in assessment["results"]] == ["unknown", "unknown", "unknown", "incomplete"]
    assert assessment["status"] == "in_progress"
    assert decide(project, rc["rc_id"], "approve")[0] == 409


def test_automated_suites_strict_to_commit(aws):
    project = new_project()
    seed_report(project, "unit", "passed", commit=OTHER)
    rc = create_rc(project, [gate("automated_suites", suites=["unit", "e2e"])])
    assert result_of(assess(project, rc["rc_id"]), "automated_suites")["result"] == "unknown"
    seed_report(project, "unit", "failed", received_at="2026-12-01T09:00:00.000Z")
    seed_report(project, "unit", "passed", received_at="2026-12-01T11:00:00.000Z")
    seed_report(project, "e2e", "no_tests")
    assert result_of(assess(project, rc["rc_id"]), "automated_suites")["result"] == "incomplete"
    seed_report(project, "e2e", "passed", received_at="2026-12-02T00:00:00.000Z")
    assert result_of(assess(project, rc["rc_id"]), "automated_suites")["result"] == "passed"
    seed_report(project, "e2e", "failed", received_at="2026-12-03T00:00:00.000Z")
    assessment = assess(project, rc["rc_id"])
    assert result_of(assessment, "automated_suites")["result"] == "failed" and assessment["status"] == "blocked"


def test_automated_all_reported_mode(aws):
    project = new_project()
    seed_report(project, "unit", "passed")
    seed_report(project, "lint", "passed")
    rc = create_rc(project, [gate("automated_suites")])
    assert result_of(assess(project, rc["rc_id"]), "automated_suites")["result"] == "passed"


# ---------------------------------------------------------------- GitHub checks and reviews


def seed_github(account, *, conclusion="success", sha=SHA, approvals=1, changes=False, head=SHA):
    from github import store

    store.save_repository(account, {"id": 99, "full_name": "acme/web", "name": "web"}, 1, tracked=True, access="active")
    store.save_check_run(
        account, 99, {"id": 1, "name": "build", "status": "completed", "conclusion": conclusion, "head_sha": sha}
    )
    store.save_check_run(
        account, 99, {"id": 2, "name": "lint", "status": "completed", "conclusion": "skipped", "head_sha": sha}
    )
    store.save_pull_request(
        account,
        99,
        {"number": 5, "title": "Release", "state": "open", "updated_at": "2026-12-01T00:00:00Z", "head": {"sha": head}},
    )
    for idx in range(approvals):
        store.save_review(
            account,
            99,
            5,
            {"user": {"login": f"r{idx}"}, "state": "APPROVED", "submitted_at": f"2026-12-01T0{idx}:00:00Z"},
        )
    if changes:
        store.save_review(
            account,
            99,
            5,
            {"user": {"login": "x"}, "state": "CHANGES_REQUESTED", "submitted_at": "2026-12-01T05:00:00Z"},
        )


def test_github_checks_and_review_pass(aws):
    project = new_project()
    seed_github(account_of())
    rc = create_rc(project, [gate("github_checks"), gate("code_review", min_approvals=1)])
    assessment = assess(project, rc["rc_id"])
    assert result_of(assessment, "github_checks")["result"] == "passed"
    assert result_of(assessment, "code_review")["result"] == "passed"
    # Named checks require success: skipped does not count.
    rc2 = create_rc(project, [gate("github_checks", check_names=["build", "lint"])], name="v1.1")
    assert result_of(assess(project, rc2["rc_id"]), "github_checks")["result"] == "failed"
    rc3 = create_rc(project, [gate("github_checks", check_names=["deploy-preview"])], name="v1.2")
    assert result_of(assess(project, rc3["rc_id"]), "github_checks")["result"] == "unknown"


def test_github_checks_on_other_commit_dont_count(aws):
    project = new_project()
    seed_github(account_of(), sha=OTHER)
    rc = create_rc(project, [gate("github_checks")])
    assert result_of(assess(project, rc["rc_id"]), "github_checks")["result"] == "unknown"


def test_failed_checks_and_review_states(aws):
    project = new_project()
    seed_github(account_of(), conclusion="failure", changes=True)
    rc = create_rc(project, [gate("github_checks"), gate("code_review", min_approvals=1)])
    assessment = assess(project, rc["rc_id"])
    assert result_of(assessment, "github_checks")["result"] == "failed"
    assert result_of(assessment, "code_review")["result"] == "failed"
    assert assessment["status"] == "blocked"


def test_review_needs_enough_approvals_on_release_head(aws):
    project = new_project()
    seed_github(account_of(), approvals=1)
    rc = create_rc(project, [gate("code_review", min_approvals=2)])
    assert result_of(assess(project, rc["rc_id"]), "code_review")["result"] == "incomplete"


def test_review_at_different_head_incomplete(aws):
    project = new_project()
    seed_github(account_of(), head=OTHER)
    rc = create_rc(project, [gate("code_review", min_approvals=1)])
    assert result_of(assess(project, rc["rc_id"]), "code_review")["result"] == "incomplete"


def test_other_accounts_github_data_never_used(aws):
    project = new_project()
    new_project("user-b", "B")
    seed_github(account_of("user-b"))
    rc = create_rc(project, [gate("github_checks"), gate("code_review")])
    assert [r["result"] for r in assess(project, rc["rc_id"])["results"]] == ["unknown", "unknown"]


# ---------------------------------------------------------------- defects / regression / typed gates


def test_defect_threshold(aws):
    project = new_project()
    rc = create_rc(project, [gate("defect_threshold", max_critical=0, max_high=1)])
    put(project, "DEFECT#def_" + "1" * 26, defect_id="def_" + "1" * 26, key="DEF-1", severity="high", status="open")
    put(
        project,
        "DEFECT#def_" + "2" * 26,
        defect_id="def_" + "2" * 26,
        key="DEF-2",
        severity="critical",
        status="closed",
    )
    assert result_of(assess(project, rc["rc_id"]), "defect_threshold")["result"] == "passed"
    put(
        project,
        "DEFECT#def_" + "3" * 26,
        defect_id="def_" + "3" * 26,
        key="DEF-3",
        severity="critical",
        status="reopened",
    )
    result = result_of(assess(project, rc["rc_id"]), "defect_threshold")
    assert result["result"] == "failed" and "DEF-3" in result["details"][0]


def test_regression_gate(aws):
    project = new_project()
    rc = create_rc(project, [gate("regression")])
    assert result_of(assess(project, rc["rc_id"]), "regression")["result"] == "incomplete"
    plan_id = seed_plan(project, "Regression")
    rec_id = common.new_id("recommendation")
    put(
        project,
        f"RREC#{rec_id}",
        recommendation_id=rec_id,
        status="approved",
        commit_sha=SHA,
        coverage_complete=False,
        explanation=["No changed files"],
        plan_id=plan_id,
        created_at="2026-12-01T00:00:00.000Z",
    )
    result = result_of(assess(project, rc["rc_id"]), "regression")
    assert result["result"] == "incomplete" and "coverage" in result["summary"].lower()
    rec2 = common.new_id("recommendation")
    put(
        project,
        f"RREC#{rec2}",
        recommendation_id=rec2,
        status="approved",
        commit_sha=SHA,
        coverage_complete=True,
        plan_id=plan_id,
        created_at="2026-12-02T00:00:00.000Z",
    )
    assert result_of(assess(project, rc["rc_id"]), "regression")["result"] == "incomplete"  # plan not run yet
    seed_run(project, plan_id, ["passed"])
    assert result_of(assess(project, rc["rc_id"]), "regression")["result"] == "passed"
    # A recommendation for another commit never counts.
    project2 = new_project(name="Two")
    rc2 = create_rc(project2, [gate("regression")])
    rec3 = common.new_id("recommendation")
    put(project2, f"RREC#{rec3}", recommendation_id=rec3, status="approved", commit_sha=OTHER, coverage_complete=True)
    assert result_of(assess(project2, rc2["rc_id"]), "regression")["result"] == "incomplete"


def test_security_and_performance_gates(aws):
    project = new_project()
    seed_report(project, "zap", "passed")
    rc = create_rc(
        project,
        [gate("security", suites=["zap"]), gate("performance", required=False), gate("owner_approval")],
    )
    assessment = assess(project, rc["rc_id"])
    assert result_of(assessment, "security")["result"] == "passed"
    assert result_of(assessment, "performance")["result"] == "incomplete"
    assert assessment["status"] == "ready_for_approval"  # non-required incomplete gate does not block


# ---------------------------------------------------------------- approval


def test_approval_only_when_ready_and_reset_by_new_assessment(aws):
    project = new_project()
    rc = create_rc(project, [gate("defect_threshold"), gate("owner_approval")])
    status, body = decide(project, rc["rc_id"], "approve")
    assert status == 409 and body["error"]["code"] == "not_ready"
    assessment = assess(project, rc["rc_id"])
    assert assessment["status"] == "ready_for_approval"
    assert result_of(assessment, "owner_approval")["result"] == "incomplete"
    status, body = decide(project, rc["rc_id"], "approve", notes="Ship it")
    assert status == 200, body
    approval = body["data"]
    assert approval["decision"] == "approved" and approval["assessment_id"] == assessment["assessment_id"]
    assert approval["actor"]
    path = {"projectId": project, "rcId": rc["rc_id"]}
    detail = dash(f"GET {BASE}/{{rcId}}", path_params=path)[1]["data"]
    assert detail["status"] == "approved" and detail["approvals"][0]["approval_id"] == approval["approval_id"]
    assert detail["latest_assessment"]["assessment_id"] == assessment["assessment_id"]
    # Any later assessment resets the approved status.
    assert assess(project, rc["rc_id"])["status"] == "ready_for_approval"
    assert dash(f"GET {BASE}/{{rcId}}", path_params=path)[1]["data"]["status"] == "ready_for_approval"
    assert len(dash(f"GET {BASE}/{{rcId}}/assessments", path_params=path)[1]["data"]["items"]) == 2


def test_reject_always_allowed_and_blocked_cannot_be_approved(aws):
    project = new_project()
    put(project, "DEFECT#def_" + "4" * 26, defect_id="def_" + "4" * 26, key="DEF-4", severity="critical", status="open")
    rc = create_rc(project, [gate("defect_threshold")])
    status, body = decide(project, rc["rc_id"], "reject")
    assert status == 200 and body["data"]["decision"] == "rejected"
    assert assess(project, rc["rc_id"])["status"] == "blocked"
    assert decide(project, rc["rc_id"], "approve")[0] == 409
    assert decide(project, rc["rc_id"], "maybe")[0] == 422
    status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"status": "blocked"})
    assert [r["rc_id"] for r in body["data"]["items"]] == [rc["rc_id"]]


def test_account_isolation(aws):
    project = new_project()
    rc = create_rc(project, [gate("defect_threshold")])
    new_project("user-b", "B")
    path = {"projectId": project, "rcId": rc["rc_id"]}
    assert dash(f"GET {BASE}/{{rcId}}", "user-b", path_params=path)[0] == 404
    assert dash(f"PATCH {BASE}/{{rcId}}", "user-b", path_params=path, body={"notes": "x"})[0] == 404
    assert dash(f"POST {BASE}/{{rcId}}/assess", "user-b", path_params=path)[0] == 404
    assert decide(project, rc["rc_id"], "reject", sub="user-b")[0] == 404
    assert dash(f"GET {BASE}", "user-b", path_params={"projectId": project})[0] == 404
