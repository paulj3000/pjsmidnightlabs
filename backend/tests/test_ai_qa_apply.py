"""v0.7 AI QA Manager (PML04) against the real Recommendation store, executors and QA data model: proposals are stored
pending in the run's own account; applying an approved one (Assisted mode, by a person) creates exactly the
documented DRAFT records through the existing QA code -- AI-drafted test cases with no result, a draft plan --
without duplicates; plus visual QA authorization, the AI QA settings and dashboard routes, and the deterministic
coverage-report parser (measured numbers only)."""

from __future__ import annotations

import json

import pytest
from ai_pm_helpers import call
from ai_qa_helpers import allow_visual, inputs
from qa_helpers import qa

from ai_engine import features, routing
from ai_engine.engine import run_feature_sync
from ai_engine.errors import AiEngineError
from ai_engine.features import ContextRequest
from ai_engine.testing import enable_simulated
from ai_features import _qa_common, _qa_settings, executors, qa_visual
from ai_features import recommendations as store
from shared.errors import ApiError

OWNER = "owner@example.com"


def run(env, feature, run_input=None):
    return run_feature_sync(
        env["account_id"],
        actor="user-a",
        feature=feature,
        input=inputs(env, feature) if run_input is None else run_input,
        project_id=env["project_id"],
    )


def stored(env, run_id, account_id=None):
    items, _ = store.list_recommendations(account_id or env["account_id"], {"source_run_id": run_id, "limit": "100"})
    return items


def apply(env, rec):
    store.approve(env["account_id"], rec["recommendation_id"], OWNER, expected_hash=rec["approval_hash"])
    applied = store.apply(env["account_id"], rec["recommendation_id"], OWNER)
    assert applied["status"] == "executed", applied.get("error")
    return applied["result"]


def case(env, case_id):
    status, body = qa("GET", "/cases/{caseId}", env["project_id"], params={"caseId": case_id})
    assert status == 200, body
    return body["data"]


# ---------------------------------------------------------------- real store + executors


@pytest.mark.parametrize(
    "feature",
    [
        "qa.test_plan",
        "qa.test_cases",
        "qa.manual_assistant",
        "qa.regression",
        "qa.coverage",
        "qa.defect_analysis",
        "qa.failure_analysis",
    ],
)
def test_proposals_are_stored_pending_and_executable(qa_env, feature):
    result = run(qa_env, feature)
    assert result["status"] == "succeeded", result
    ids = result["links"]["recommendation_ids"]
    assert ids and "recommendations_refused" not in result["links"], result["links"]
    items = stored(qa_env, result["run_id"])
    assert sorted(i["recommendation_id"] for i in items) == sorted(ids)
    for item in items:
        assert item["status"] == "proposed" and item["feature"] == feature and item["simulated"] is True
        executors.check_supported(store.get_item(qa_env["account_id"], item["recommendation_id"]))
    assert stored(qa_env, result["run_id"], qa_env["other_account"]) == []


def test_advisory_mode_cannot_apply(qa_env):
    result = run(qa_env, "qa.test_cases")
    rec = stored(qa_env, result["run_id"])[0]
    with pytest.raises(ApiError):
        store.approve(qa_env["account_id"], rec["recommendation_id"], OWNER, expected_hash=rec["approval_hash"])


def test_applied_test_cases_are_ai_drafts_without_results(qa_env):
    enable_simulated(qa_env["account_id"], mode="assisted")
    req_id = qa_env["approved"]["requirement_id"]
    result = run(qa_env, "qa.test_cases", {"requirement_id": req_id, "max_cases": 2})
    rec = stored(qa_env, result["run_id"])[0]
    assert rec["action"]["type"] == "create_test_cases"
    out = apply(qa_env, rec)
    created = out["created"][0]
    new = case(qa_env, created["id"])
    assert set(new["tags"]) >= {"ai-generated", "needs-review"}
    assert (
        new["metadata"]["review_status"] == "draft"
        and new["metadata"]["ai_recommendation_id"] == rec["recommendation_id"]
    )
    assert new["metadata"]["ai_run_id"] == result["run_id"]
    assert new["requirements"] == [req_id]  # linked to its originating requirement
    assert new.get("latest_result") in (None, "not_run")  # never passed
    assert new["status"] == "active" and len(new["steps"]) == 2

    # the same case proposed again is skipped (no duplicate in the case library)
    again = store.create(
        qa_env["account_id"],
        kind="qa_plan",
        title="dup",
        summary="",
        action={"type": "create_test_cases", "params": {"cases": [{"title": new["title"]}]}},
        targets=[{"type": "project", "id": qa_env["project_id"], "version": None}],
        evidence=[],
        risks=[],
        costs=None,
        expected_outcome="",
        impact="low",
        project_id=qa_env["project_id"],
        source_run_id=None,
        feature="qa.test_cases",
    )
    out = apply(qa_env, again)
    assert out["created"] == [] and out["skipped"][0]["reason"] == "duplicate_title"


def test_applied_test_plan_is_a_draft_plan_with_draft_cases(qa_env):
    enable_simulated(qa_env["account_id"], mode="assisted")
    result = run(qa_env, "qa.test_plan")
    rec = next(r for r in stored(qa_env, result["run_id"]) if r["action"]["type"] == "create_plan_with_cases")
    out = apply(qa_env, rec)
    plan_ref, *cases = out["created"]
    assert plan_ref["type"] == "qa_plan" and plan_ref["status"] == "draft"
    status, body = qa("GET", "/plans/{planId}", qa_env["project_id"], params={"planId": plan_ref["id"]})
    assert status == 200 and body["data"]["status"] == "draft"
    assert body["data"]["target_release"] == "1.2"
    for c in cases:
        assert c["id"] in body["data"]["description"]
        assert case(qa_env, c["id"]).get("latest_result") in (None, "not_run")


def test_executor_refuses_results_and_non_draft_plans(qa_env):
    base = {"kind": "qa_plan", "project_id": qa_env["project_id"], "targets": []}
    bad = [
        {"type": "create_test_cases", "params": {"cases": [{"title": "x", "latest_result": "passed"}]}},
        {"type": "create_test_cases", "params": {"cases": []}},
        {
            "type": "create_plan_with_cases",
            "params": {"cases": [{"title": "x"}], "plan": {"name": "p", "status": "ready"}},
        },
        {"type": "create_test_cases", "params": {"cases": [{"title": f"c{i}"} for i in range(31)]}},
    ]
    for action in bad:
        with pytest.raises(ApiError) as err:
            executors.check_supported({**base, "action": action})
        assert err.value.code == "executor_invalid_action"
    described = executors.describe(
        {**base, "action": {"type": "create_test_cases", "params": {"cases": [{"title": "x"}]}}}
    )
    assert described["executor"]["supported"] is True and "no result" in described["what_changes"][0]


# ---------------------------------------------------------------- visual QA authorization


def test_visual_qa_is_off_by_default_and_per_project(qa_env):
    payload = {"evidence_ids": [qa_env["evidence_id"]]}
    result = run(qa_env, "qa.visual_review", payload)
    assert result["status"] == "failed" and result["error"]["code"] == "ai_visual_qa_not_authorized"
    assert result["usage"]["total_tokens"] == 0 and result["output"] is None
    # enabled, but for another project only
    _qa_settings.update(qa_env["account_id"], {"visual_qa_enabled": True, "visual_qa_project_ids": []}, "user-a")
    result = run(qa_env, "qa.visual_review", payload)
    assert result["error"]["code"] == "ai_visual_qa_not_authorized"
    allow_visual(qa_env["account_id"], qa_env["project_id"])
    assert run(qa_env, "qa.visual_review", payload)["status"] == "succeeded"


def test_visual_qa_refuses_external_providers_unless_allowed(qa_env, monkeypatch):
    allow_visual(qa_env["account_id"], qa_env["project_id"])
    real = routing.resolve

    def external(*a, **k):
        route = real(*a, **k)
        route.candidates.append(routing.Candidate("openai", "some-model", {}, None, 1000))
        return route

    monkeypatch.setattr(routing, "resolve", external)
    req = ContextRequest(
        qa_env["account_id"], qa_env["project_id"], {"evidence_ids": [qa_env["evidence_id"]]}, qa_visual.NAME
    )
    with pytest.raises(AiEngineError) as err:
        qa_visual.build_context(req)
    assert err.value.code == "ai_visual_qa_external_provider"
    allow_visual(qa_env["account_id"], qa_env["project_id"], visual_qa_allow_external_providers=True)
    assert qa_visual.build_context(req)


def test_visual_qa_data_handling_limits(qa_env):
    allow_visual(qa_env["account_id"], qa_env["project_id"], visual_qa_max_bytes=1024)
    req = ContextRequest(
        qa_env["account_id"], qa_env["project_id"], {"evidence_ids": [qa_env["evidence_id"]]}, qa_visual.NAME
    )
    items = qa_visual.build_context(req)
    policy = items[0].data
    assert policy["image_content_included"] is False and policy["evidence_included"] == 0
    assert policy["evidence_skipped"][0]["reason"].startswith("larger")
    allow_visual(qa_env["account_id"], qa_env["project_id"], visual_qa_max_bytes=5 * 1024 * 1024)
    items = {i.ref: i.data for i in qa_visual.build_context(req)}
    data = items[f"evidence:{qa_env['evidence_id']}"]
    assert "description" not in data and data["content_included"] is False  # tester notes excluded by default
    assert not any("url" in k or "s3" in k or k == "key" for k in data)  # never an object location or link
    allow_visual(qa_env["account_id"], qa_env["project_id"], visual_qa_include_notes=True)
    items = {i.ref: i.data for i in qa_visual.build_context(req)}
    assert "description" in items[f"evidence:{qa_env['evidence_id']}"]


# ---------------------------------------------------------------- routes: AI QA settings + dashboard


def test_qa_settings_route_defaults_validation_and_isolation(qa_env):
    status, body = call("GET /v1/ai/qa/settings")
    assert status == 200
    data = body["data"]
    assert data["visual_qa_enabled"] is False and data["visual_qa_project_ids"] == []
    assert data["visual_qa_allow_external_providers"] is False and data["visual_qa_include_notes"] is False
    status, body = call("PUT /v1/ai/qa/settings", body={"visual_qa_project_ids": [qa_env["other_project"]]})
    assert status == 422
    status, body = call("PUT /v1/ai/qa/settings", body={"visual_qa_max_evidence": 99, "nope": 1})
    assert status == 422 and {i["field"] for i in body["error"]["details"]} >= {"visual_qa_max_evidence", "nope"}
    status, body = call(
        "PUT /v1/ai/qa/settings",
        body={"visual_qa_enabled": True, "visual_qa_project_ids": [qa_env["project_id"]], "version": 0},
    )
    assert status == 200 and body["data"]["version"] == 1
    status, body = call("PUT /v1/ai/qa/settings", body={"visual_qa_enabled": False, "version": 0})
    assert status == 409
    status, body = call("GET /v1/ai/qa/settings", sub="user-b")
    assert body["data"]["visual_qa_enabled"] is False  # another account is untouched


def test_dashboard_separates_measured_facts_from_ai_findings(qa_env):
    status, body = call("GET /v1/ai/qa/projects/{projectId}/dashboard", path_params={"projectId": qa_env["project_id"]})
    assert status == 200, body
    data = body["data"]
    measured = data["measured"]
    assert [r["requirement_id"] for r in measured["untested_requirements"]] == [qa_env["untested"]["requirement_id"]]
    failed = measured["failed_automated_tests"]
    assert len(failed) == 1 and failed[0]["report_id"] == qa_env["failed_report"]
    assert [t["name"] for t in failed[0]["failed_tests"]] == ["test_home"]
    needing = {d["defect_id"] for d in measured["defects_requiring_analysis"]}
    assert qa_env["defect"]["defect_id"] in needing
    assert measured["defects_awaiting_retest"] == [] and data["ai"]["recommended_tests"] == []
    assert data["visual_qa"] == {"enabled": False, "external_providers_allowed": False}

    run(qa_env, "qa.defect_analysis")
    run(qa_env, "qa.test_cases")
    status, body = call("GET /v1/ai/qa/projects/{projectId}/dashboard", path_params={"projectId": qa_env["project_id"]})
    data = body["data"]
    needing = {d["defect_id"] for d in data["measured"]["defects_requiring_analysis"]}
    assert qa_env["defect"]["defect_id"] not in needing  # an AI analysis exists now
    ai = data["ai"]
    assert ai["recommended_tests"] and all(r["label"] == "Simulated" for r in ai["recommended_tests"])
    assert ai["proposed_tasks"] and {r["feature"] for r in ai["recent_analyses"]} == {
        "qa.defect_analysis",
        "qa.test_cases",
    }
    assert all(r["simulated"] is True for r in ai["recent_analyses"])
    # nothing from the other account leaks in, and its project is not found
    assert qa_env["other_account"] not in json.dumps(data)
    status, _ = call("GET /v1/ai/qa/projects/{projectId}/dashboard", path_params={"projectId": qa_env["other_project"]})
    assert status == 404
    status, body = call(
        "GET /v1/ai/qa/projects/{projectId}/dashboard", sub="user-b", path_params={"projectId": qa_env["other_project"]}
    )
    assert status == 200 and body["data"]["ai"]["recommended_tests"] == []


# ---------------------------------------------------------------- coverage parser (measured numbers only)

LCOV = """TN:
SF:src/home/list.ts
DA:1,1
DA:2,0
LF:4
LH:3
BRF:2
BRH:1
end_of_record
SF:src/engine/movement.ts
LF:0
LH:0
end_of_record
"""
COBERTURA = """<?xml version="1.0" ?>
<coverage line-rate="0.5"><packages><package><classes>
<class filename="app/game.py"><lines><line number="1" hits="1"/><line number="2" hits="0"
condition-coverage="50% (1/2)"/></lines></class></classes></package></packages></coverage>"""
COVERAGE_PY = json.dumps(
    {"files": {"app/a.py": {"summary": {"num_statements": 10, "covered_lines": 7}}}, "totals": {"percent_covered": 70}}
)
ISTANBUL = json.dumps(
    {
        "total": {"lines": {"total": 99, "covered": 1}},
        "src/a.ts": {"lines": {"total": 20, "covered": 5}, "branches": {}},
    }
)


def test_coverage_parsers_compute_measured_percentages():
    lcov = _qa_common.parse_coverage("lcov", LCOV)
    assert (lcov["lines_total"], lcov["lines_covered"], lcov["line_percent"]) == (4, 3, 75.0)
    assert lcov["branch_percent"] == 50.0
    empty = next(f for f in lcov["per_file"] if f["path"] == "src/engine/movement.ts")
    assert empty["line_percent"] is None  # no measurable lines: never 0 or 100
    cob = _qa_common.parse_coverage("cobertura_xml", COBERTURA)
    assert (cob["lines_total"], cob["lines_covered"], cob["branches_total"], cob["branches_covered"]) == (2, 1, 2, 1)
    py = _qa_common.parse_coverage("coverage_py_json", COVERAGE_PY)
    assert py["line_percent"] == 70.0
    ist = _qa_common.parse_coverage("istanbul_summary", ISTANBUL)
    assert ist["files"] == 1 and ist["line_percent"] == 25.0  # the report's own "total" is not trusted as a file
    for fmt, bad in [
        ("cobertura_xml", '<!DOCTYPE x [<!ENTITY e "x">]><coverage/>'),
        ("lcov", "nothing here"),
        ("istanbul_summary", "[1, 2]"),
    ]:
        with pytest.raises(_qa_common.CoverageError):
            _qa_common.parse_coverage(fmt, bad)


def test_coverage_run_stores_parser_numbers_not_model_numbers(qa_env, recs):
    result = run(qa_env, "qa.coverage", {"report_format": "lcov", "report": LCOV})
    assert result["status"] == "succeeded", result.get("error")
    measured = result["links"]["measured_coverage"]
    assert measured["line_percent"] == 75.0 and measured["basis"].startswith("measured")
    refs = {p["ref"] for p in result["provenance"]}
    assert {"metric:coverage_report", "coverage_file:0", "metric:qa_facts"} <= refs
    assert {g["basis"] for g in result["output"]["gaps"]} <= {"measured", "inferred"}
    no_report = run(qa_env, "qa.coverage", {})
    assert "measured_coverage" not in no_report["links"]


def test_feature_list_includes_the_qa_features(qa_env):
    _status, body = call("GET /v1/ai/features")
    names = {f["name"] for f in body["data"]["items"]}
    assert {f.name for f in features.list_features() if f.subsystem == "qa"} <= names


# ---------------------------------------------------------------- requirement links (v0.7 security review fix)


def test_model_requirement_refs_outside_the_context_never_become_links(qa_env):
    known = qa_env["approved"]["requirement_id"]
    foreign = qa_env["other_requirement"]["requirement_id"]
    outcome = features.RunOutcome(
        account_id=qa_env["account_id"],
        run_id="airun_x",
        feature="qa.test_cases",
        project_id=qa_env["project_id"],
        output={},
        simulated=True,
        provider="simulated",
        model="simulated",
        refs=(f"requirement:{known}", "case:x"),
        actor="user-a",
        mode="assisted",
    )
    payload = _qa_common.ai_case_payload(
        {"title": "t", "requirement_refs": [f"requirement:{known}", f"requirement:{foreign}"], "evidence_refs": []},
        outcome,
    )
    assert payload["requirements"] == [known]


def test_executor_links_only_requirements_of_the_project(qa_env):
    enable_simulated(qa_env["account_id"], mode="assisted")
    known = qa_env["approved"]["requirement_id"]
    foreign = qa_env["other_requirement"]["requirement_id"]
    rec = store.create(
        qa_env["account_id"],
        kind="qa_plan",
        title="Cases with requirement links",
        summary="",
        action={
            "type": "create_test_cases",
            "params": {"cases": [{"title": "Linked case", "requirements": [known, foreign, "req_missing"]}]},
        },
        targets=[{"type": "project", "id": qa_env["project_id"], "version": None}],
        evidence=[],
        risks=[],
        costs=None,
        expected_outcome="",
        impact="low",
        project_id=qa_env["project_id"],
        source_run_id=None,
        feature="qa.test_cases",
    )
    out = apply(qa_env, rec)
    assert case(qa_env, out["created"][0]["id"])["requirements"] == [known]
    assert {s["id"] for s in out["skipped"] if s["type"] == "requirement_link"} == {foreign, "req_missing"}


# ---------------------------------------------------------------- tester notes setting (v0.7 security review fix)


@pytest.mark.parametrize("feature", ["qa.defect_analysis", "qa.manual_assistant"])
def test_evidence_tester_notes_follow_the_include_notes_setting(qa_env, feature):
    from ai_features import qa_defect_analysis, qa_manual_assistant

    builder = {"qa.defect_analysis": qa_defect_analysis, "qa.manual_assistant": qa_manual_assistant}[feature]
    run_input = {**inputs(qa_env, feature), "defect_id": qa_env["defect"]["defect_id"]}
    req = ContextRequest(qa_env["account_id"], qa_env["project_id"], run_input, feature)
    ref = f"evidence:{qa_env['evidence_id']}"

    evidence = {i.ref: i.data for i in builder.build_context(req)}[ref]
    assert "description" not in evidence  # default: tester notes are not sent to a model

    _qa_settings.update(qa_env["account_id"], {"visual_qa_include_notes": True}, "user-a")
    evidence = {i.ref: i.data for i in builder.build_context(req)}[ref]
    assert evidence["description"]  # included only once the owner allowed it
