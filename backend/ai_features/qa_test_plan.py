"""§28 AI test plan generation (``qa.test_plan``) and test case generation (``qa.test_cases``).

Both read the project's requirements (with acceptance criteria and linked cases), tasks, previously reported defects,
existing test plans and cases, recent GitHub activity, knowledge-base documents (architecture notes, release
objectives) and measured QA facts, and draft:

* ``qa.test_plan`` -- a proposed test plan (objectives, scope, preconditions, environments, test data, manual and
  automated test recommendations, regression/security/performance/accessibility/compatibility tests, expected
  outcomes, acceptance criteria) with its test cases;
* ``qa.test_cases`` -- test cases for one requirement or a described feature.

Nothing is created until a person approves: ``on_result`` proposes **pending** ``qa_plan`` recommendations whose
executors create a *draft* plan and AI-drafted test cases through the existing QA code (``ai_features._qa_executors``):
tagged ``ai-generated``/``needs-review``, linked to their originating requirements (``requirements``) and evidence
(metadata), and never with a result. Cases the model marks as duplicates of existing cases are not proposed, and the
executor skips a case whose title matches an existing active case.
"""

from __future__ import annotations

from typing import Any

from ai_engine import ContextNeed, FeatureSpec, PromptTemplate, SimulationInput, register_feature
from ai_engine.errors import AiEngineError
from ai_engine.features import ContextItem, ContextRequest, RunOutcome
from ai_features import _qa_common as qa

PLAN_NAME = "qa.test_plan"
CASES_NAME = "qa.test_cases"
TEST_AREAS = ("functional", "regression", "security", "performance", "accessibility", "compatibility")

PLAN_INPUT = qa.input_schema(
    {
        "objective": {"type": "string", "minLength": 5, "maxLength": 2000},
        "release": qa.text(100),
        "scope": qa.text(2000),
        "requirement_ids": {"type": "array", "items": qa.text(40), "maxItems": 20},
        "focus_areas": {"type": "array", "items": qa.enum(*TEST_AREAS), "maxItems": 6},
    },
    required=("objective",),
)
CASES_INPUT = qa.input_schema(
    {
        "requirement_id": qa.text(40),
        "feature_description": qa.text(4000),
        "focus_areas": {"type": "array", "items": qa.enum(*TEST_AREAS), "maxItems": 6},
        "max_cases": {"type": "integer", "minimum": 1, "maximum": 20},
    }
)
AUTOMATION = qa.obj(
    {"title": qa.text(200), "level": qa.enum("unit", "integration", "end_to_end"), "reason": qa.text(600)}
)
PLAN = qa.obj(
    {
        "name": qa.text(200),
        "objectives": qa.STRINGS,
        "scope": qa.text(2000),
        "out_of_scope": qa.STRINGS,
        "preconditions": qa.STRINGS,
        "environments": qa.STRINGS,
        "test_data": qa.STRINGS,
        "expected_outcomes": qa.STRINGS,
        "acceptance_criteria": qa.STRINGS,
        "priority": qa.enum(*qa.PRIORITIES),
    }
)
PLAN_OUTPUT = qa.obj(
    {
        "summary": qa.text(1500),
        "plan": PLAN,
        "test_cases": qa.array(qa.TEST_CASE, 25),
        "automated_test_recommendations": qa.array(AUTOMATION, 10),
        "regression_cases": qa.array(qa.EXISTING_CASE, 20),
        "missing_information": qa.STRINGS,
        "limitations": qa.nullable_text(600),
    }
)
CASES_OUTPUT = qa.obj(
    {
        "summary": qa.text(1500),
        "test_cases": qa.array(qa.TEST_CASE, 20),
        "missing_information": qa.STRINGS,
        "limitations": qa.nullable_text(600),
    }
)

GENERATION_RULES = (
    " Write test cases a tester can execute: clear preconditions, numbered steps with an expected result each, and "
    "an overall expected result. Give each case a test_type and priority. Link each case to the requirement(s) it "
    "verifies in requirement_refs (requirement:<id> refs from the data) and cite its sources in evidence_refs. "
    "Before proposing a case, compare it with the existing qa_case items: when an existing case already covers it, "
    "set duplicate_of to that qa_case ref instead of writing a near copy. Never state that any test passed; every "
    "proposed case is unexecuted."
)
PLAN_PROMPT = PromptTemplate(
    template_id=PLAN_NAME,
    version="1",
    system=qa.SYSTEM_BASE + " For this feature you are a test planner drafting a test plan for the owner to review.",
    task=(
        "Draft a test plan for the objective in the request input, using the project's requirements and acceptance "
        "criteria, tasks, previously reported defects, existing test plans and cases, recent GitHub activity, "
        "knowledge documents and the metric:qa_facts item. Fill the plan: objectives, scope and out of scope, "
        "preconditions, required environments, test data, expected outcomes and acceptance criteria. Propose manual "
        "test cases covering the functional behaviour and, where relevant, regression, security, performance, "
        "accessibility and compatibility tests (test_type), and recommend automated tests by level."
        + GENERATION_RULES
        + " List existing cases worth re-running as regression_cases (case_ref = qa_case:<id>, with the reason). "
        "Report gaps in missing_information."
    ),
)
CASES_PROMPT = PromptTemplate(
    template_id=CASES_NAME,
    version="1",
    system=qa.SYSTEM_BASE + " For this feature you are a test designer drafting test cases for the owner to review.",
    task=(
        "Draft test cases for the requirement named in the request input (its requirement item is listed first, "
        "with acceptance criteria) or, when no requirement is named, for the feature description in the input. "
        "Cover every acceptance criterion, the main flow, failure paths and edge cases, and the focus areas if given."
        + GENERATION_RULES
        + " Report ambiguous or missing acceptance criteria in missing_information."
    ),
)


def _requirement_ids(req: ContextRequest) -> tuple[str, ...]:
    ids = req.input.get("requirement_ids") or ([req.input["requirement_id"]] if req.input.get("requirement_id") else [])
    return tuple(str(i) for i in ids)


def build_context(req: ContextRequest) -> list[ContextItem]:
    """Requirements (named ones first, with acceptance criteria), existing cases and plans, measured QA facts. Named
    requirement ids must belong to the authenticated account's project (else the run fails as not found)."""
    project_id = qa.builder_request_project(req)
    if req.feature == CASES_NAME and not req.input.get("requirement_id") and not req.input.get("feature_description"):
        raise AiEngineError(422, "ai_input_invalid", "Name a requirement_id or give a feature_description.")
    ids = _requirement_ids(req)
    for requirement_id in ids:
        qa.check_requirement(req.account_id, project_id, requirement_id)
    return [
        qa.qa_facts_item(req.account_id, project_id),
        *qa.requirement_items(req.account_id, project_id, ids=ids, limit=30),
        *qa.case_items(req.account_id, project_id, limit=60),
        *qa.plan_items(req.account_id, project_id, limit=20),
    ]


def _sim_cases(sim: SimulationInput, count: int) -> list[dict[str, Any]]:
    reqs = qa.refs_of(sim.refs, "requirement:")
    cases = qa.refs_of(sim.refs, "qa_case:")
    out = []
    kinds = [("functional", "high"), ("security", "high"), ("accessibility", "medium"), ("regression", "medium")]
    for idx in range(count):
        test_type, priority = kinds[idx % len(kinds)]
        out.append(
            {
                "key": f"TC{idx + 1}",
                "title": f"Simulated: {test_type} check {idx + 1}",
                "description": "Simulated test case for development and tests; review and edit before use.",
                "test_type": test_type,
                "priority": priority,
                "preconditions": "Simulated: a signed-in test account exists.",
                "steps": [
                    {"instruction": "Simulated: open the feature.", "expected_result": "The feature is shown."},
                    {"instruction": "Simulated: perform the main action.", "expected_result": "The action succeeds."},
                ],
                "expected_result": "Simulated: the behaviour matches the requirement.",
                "requirement_refs": reqs[:1],
                "duplicate_of": cases[0] if idx == count - 1 and cases else None,
                "evidence_refs": reqs[:1],
            }
        )
    return out


def simulate_plan(sim: SimulationInput) -> dict[str, Any]:
    cases = qa.refs_of(sim.refs, "qa_case:")
    return {
        "summary": "Simulated test plan draft.",
        "plan": {
            "name": "Simulated test plan",
            "objectives": ["Simulated: verify the requested objective."],
            "scope": "Simulated scope.",
            "out_of_scope": [],
            "preconditions": ["Simulated: staging environment available."],
            "environments": ["staging"],
            "test_data": ["Simulated: one test account per role."],
            "expected_outcomes": ["Simulated: every case is executed and its result recorded by a person."],
            "acceptance_criteria": ["Simulated: no open critical defect."],
            "priority": "high",
        },
        "test_cases": _sim_cases(sim, 3),
        "automated_test_recommendations": [
            {"title": "Simulated: API contract test", "level": "integration", "reason": "Simulated reason."}
        ],
        "regression_cases": [
            {"case_ref": c, "reason": "Simulated: shares the affected feature.", "evidence_refs": [c]}
            for c in cases[:2]
        ],
        "missing_information": ["Simulated: release objectives were not provided."],
        "limitations": qa.SIMULATED_NOTE,
    }


def simulate_cases(sim: SimulationInput) -> dict[str, Any]:
    count = int(sim.input.get("max_cases") or 3)
    return {
        "summary": "Simulated test case draft.",
        "test_cases": _sim_cases(sim, min(count, 4)),
        "missing_information": ["Simulated: expected error messages are not specified."],
        "limitations": qa.SIMULATED_NOTE,
    }


def _plan_params(plan: dict[str, Any], output: dict[str, Any], release: Any) -> dict[str, Any]:
    def lines(name: str) -> str:
        return "\n".join(f"- {x}" for x in plan.get(name) or [])

    description = "\n\n".join(
        part
        for part in (
            output.get("summary") or "",
            "Objectives:\n" + lines("objectives") if plan.get("objectives") else "",
            "Scope: " + str(plan.get("scope") or "") if plan.get("scope") else "",
            "Out of scope:\n" + lines("out_of_scope") if plan.get("out_of_scope") else "",
            "Environments:\n" + lines("environments") if plan.get("environments") else "",
            "Test data:\n" + lines("test_data") if plan.get("test_data") else "",
            "Expected outcomes:\n" + lines("expected_outcomes") if plan.get("expected_outcomes") else "",
            "Automated test recommendations:\n"
            + "\n".join(
                f"- [{a.get('level')}] {a.get('title')}: {a.get('reason')}"
                for a in output.get("automated_test_recommendations") or []
            )
            if output.get("automated_test_recommendations")
            else "",
        )
        if part
    )
    return {
        "name": plan.get("name"),
        "description": description[:4000],
        "priority": plan.get("priority"),
        "prerequisites": lines("preconditions")[:5000] or None,
        "acceptance_criteria": lines("acceptance_criteria")[:5000] or None,
        "target_release": str(release)[:100] if release else None,
    }


def on_result_plan(outcome: RunOutcome) -> dict[str, Any]:
    """One pending ``qa_plan`` recommendation (draft plan + AI-drafted, non-duplicate cases) and, when the plan names
    existing regression cases, one pending ``regression_tests`` recommendation."""
    project_id = outcome.project_id
    if not project_id:
        return {"recommendation_ids": []}
    out = outcome.output
    plan = out.get("plan") or {}
    run_input = qa.run_input(outcome)
    cases = [qa.ai_case_payload(c, outcome) for c in qa.new_cases(out.get("test_cases") or [], outcome.refs)]
    evidence = sorted({r for c in out.get("test_cases") or [] for r in c.get("evidence_refs") or []})
    proposals: list[dict[str, Any]] = []
    if cases:
        proposals.append(
            {
                "kind": "qa_plan",
                "title": f"Draft test plan: {plan.get('name')}",
                "summary": str(out.get("summary") or ""),
                "action": {
                    "type": "create_plan_with_cases",
                    "params": {
                        "plan": _plan_params(plan, out, run_input.get("release")),
                        "cases": cases[:30],
                        "source": {"ai_run_id": outcome.run_id, "feature": outcome.feature},
                    },
                },
                "targets": [qa.project_target(project_id)],
                "evidence": evidence,
                "risks": ["AI-drafted test cases may miss behaviour; review every step before executing them."],
                "expected_outcome": f"A draft test plan and {len(cases[:30])} AI-drafted test case(s), none of them "
                "executed or passed.",
                "impact": "low",
            }
        )
    regression = [r for r in out.get("regression_cases") or [] if r.get("case_ref") in set(outcome.refs)]
    if regression:
        proposals.append(_regression_proposal(outcome, regression, f"Regression for: {plan.get('name')}"))
    return qa.propose_all(outcome, proposals)


def _regression_proposal(outcome: RunOutcome, regression: list[dict[str, Any]], name: str) -> dict[str, Any]:
    case_ids = [r["case_ref"].split(":", 1)[1] for r in regression][:50]
    reasons = "\n".join(f"- {r['case_ref'].split(':', 1)[1]}: {r.get('reason')}" for r in regression[:20])
    return {
        "kind": "regression_tests",
        "title": f"Re-run {len(case_ids)} existing test case(s)",
        "summary": "AI-recommended regression tests (not exhaustive):\n" + reasons,
        "action": {
            "type": "create_regression_plan",
            "params": {"name": name[:200], "description": reasons[:4000], "case_ids": case_ids},
        },
        "targets": [qa.project_target(str(outcome.project_id))],
        "evidence": sorted({r["case_ref"] for r in regression} | {e for r in regression for e in r["evidence_refs"]}),
        "risks": [
            "AI-recommended regression coverage is never exhaustive; the rule-based Regression Manager and "
            "your own judgement still apply."
        ],
        "expected_outcome": "A draft regression plan listing the recommended existing cases.",
        "impact": "low",
    }


def on_result_cases(outcome: RunOutcome) -> dict[str, Any]:
    """One pending ``qa_plan`` / ``create_test_cases`` recommendation per generated, non-duplicate case, so each case
    is reviewed, edited or rejected on its own."""
    project_id = outcome.project_id
    if not project_id:
        return {"recommendation_ids": []}
    proposals = []
    for case in qa.new_cases(outcome.output.get("test_cases") or [], outcome.refs):
        payload = qa.ai_case_payload(case, outcome)
        proposals.append(
            {
                "kind": "qa_plan",
                "title": f"New {case.get('test_type')} test case: {case.get('title')}",
                "summary": str(case.get("description") or ""),
                "action": {"type": "create_test_cases", "params": {"cases": [payload]}},
                "targets": [qa.project_target(project_id)],
                "evidence": list(case.get("evidence_refs") or []) + list(case.get("requirement_refs") or []),
                "risks": [],
                "expected_outcome": "One AI-drafted test case (tagged needs-review, not run).",
                "impact": "low",
            }
        )
    return qa.propose_all(outcome, proposals)


CONTEXT = (
    ContextNeed("project", required=True),
    ContextNeed("tasks", limit=30, priority=30),
    ContextNeed("defects", limit=30, params={"open_only": False}, priority=40),
    ContextNeed("github_activity", limit=15, priority=20),
    ContextNeed("knowledge", limit=3, priority=35),
)

PLAN_SPEC = register_feature(
    FeatureSpec(
        name=PLAN_NAME,
        title="Test plan generation",
        description="Drafts a test plan with test cases from requirements, tasks, defects and existing tests",
        input_schema=PLAN_INPUT,
        output_schema=PLAN_OUTPUT,
        prompt=PLAN_PROMPT,
        context=CONTEXT,
        route_class="structured",
        max_output_tokens=12000,
        max_context_tokens=24000,
        requires_project=True,
        simulated_output=simulate_plan,
        context_builder=build_context,
        context_builder_priority=80,
        on_result=on_result_plan,
        subsystem=qa.SUBSYSTEM,
    )
)
CASES_SPEC = register_feature(
    FeatureSpec(
        name=CASES_NAME,
        title="Test case generation",
        description="Drafts test cases for a requirement or feature; proposes each for review",
        input_schema=CASES_INPUT,
        output_schema=CASES_OUTPUT,
        prompt=CASES_PROMPT,
        context=(ContextNeed("project", required=True), ContextNeed("knowledge", limit=3, priority=35)),
        route_class="structured",
        max_output_tokens=10000,
        max_context_tokens=16000,
        requires_project=True,
        simulated_output=simulate_cases,
        context_builder=build_context,
        context_builder_priority=80,
        on_result=on_result_cases,
        subsystem=qa.SUBSYSTEM,
    )
)
