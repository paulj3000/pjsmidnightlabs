"""§31 AI regression analysis (``qa.regression``).

Enhances the existing **rule-based** Regression Manager (``qa.regression``, v0.3) -- it never replaces it. The
deterministic rule and source-path matching runs first (either a stored regression recommendation named by id, or the
same matching over a manually supplied changed-file list) and is given to the model as a measured baseline
(``qa_regression:...``), together with existing cases, historical defects (open and closed), recent automated
failures, recent GitHub activity, tasks and knowledge documents (architecture notes).

The model identifies potentially affected subsystems, classified as directly affected, indirectly affected, possible
downstream effects or unknown impact, and recommends existing cases (with the reason for each) and new regression
tests. It must report incomplete source information; AI-recommended regression coverage is **never exhaustive** and
is presented that way. ``on_result`` proposes a pending ``regression_tests`` recommendation (draft regression plan
listing existing cases) and, for new tests, a pending ``qa_plan`` / ``create_test_cases`` recommendation.
"""

from __future__ import annotations

from typing import Any

from ai_engine import ContextNeed, FeatureSpec, PromptTemplate, SimulationInput, register_feature
from ai_engine.errors import AiEngineError
from ai_engine.features import ContextItem, ContextRequest, RunOutcome
from ai_features import _qa_common as qa
from ai_features.qa_test_plan import _regression_proposal

NAME = "qa.regression"
IMPACTS = ("direct", "indirect", "downstream", "unknown")
NOT_EXHAUSTIVE = "AI-recommended regression coverage is never exhaustive."

INPUT = qa.input_schema(
    {
        "regression_recommendation_id": qa.text(40),
        "changed_files": {"type": "array", "items": qa.text(500), "maxItems": 200},
        "repository": qa.text(201),
        "change_summary": qa.text(2000),
    }
)
AREA = qa.obj(
    {
        "name": qa.text(200),
        "impact": qa.enum(*IMPACTS),
        "reason": qa.text(800),
        "evidence_refs": qa.EVIDENCE,
    }
)
OUTPUT = qa.obj(
    {
        "summary": qa.text(1500),
        "affected_areas": qa.array(AREA, 20),
        "recommended_cases": qa.array(
            qa.obj(
                {
                    "case_ref": qa.text(200),
                    "impact": qa.enum(*IMPACTS),
                    "reason": qa.text(600),
                    "evidence_refs": qa.EVIDENCE,
                }
            ),
            30,
        ),
        "new_tests": qa.array(qa.TEST_CASE, 10),
        "information_limitations": qa.STRINGS,
        "coverage_statement": qa.text(600),
    }
)
PROMPT = PromptTemplate(
    template_id=NAME,
    version="1",
    system=qa.SYSTEM_BASE
    + " For this feature you are a regression analyst. You extend the platform's deterministic rule-based regression "
    "recommendation, you never replace it, and your recommendations are never exhaustive.",
    task=(
        "From the changed files and change summary in the request input and the rule-based baseline "
        "(qa_regression item: matched rules, recommended cases with reasons, unmatched files, whether changed-file "
        "data was complete), identify the potentially affected subsystems and classify each as direct (the change "
        "touches it), indirect (it uses a changed shared component), downstream (a possible later effect) or unknown "
        "(not enough information). For example, a change to a shared movement controller can affect movement, "
        "jumping, camera, collision, bridge crossings, transitions, scoring and mobile controls. Recommend existing "
        "cases (case_ref = qa_case:<id>) with the reason and impact class for each, use historical defects and "
        "earlier failures as evidence, and propose new regression tests only for uncovered areas (mark duplicates). "
        "When file lists, repository structure or dependency data are missing or partial, say so in "
        "information_limitations. coverage_statement must state that the recommendation is not exhaustive."
    ),
)


def build_context(req: ContextRequest) -> list[ContextItem]:
    """The rule-based baseline first (a stored regression recommendation of this project, or the same deterministic
    matching over the supplied file list), then cases, defects (open and closed) and automated reports."""
    from qa.regression import compute_recommendation, get_recommendation

    project_id = qa.builder_request_project(req)
    account_id = req.account_id
    rec_id = req.input.get("regression_recommendation_id")
    files = [str(f).strip().lstrip("/")[:500] for f in req.input.get("changed_files") or [] if str(f).strip()]
    if not rec_id and not files:
        raise AiEngineError(422, "ai_input_invalid", "Give regression_recommendation_id or changed_files.")
    pk = qa.partition(account_id, project_id)
    if rec_id:
        from shared.errors import ApiError

        try:
            rec = get_recommendation(account_id, project_id, str(rec_id))
        except ApiError as exc:
            raise qa.not_found("Regression recommendation") from exc
        baseline = {
            "source": "stored rule-based regression recommendation",
            "recommendation_id": rec.get("recommendation_id"),
            "repository": rec.get("repository"),
            "pull_number": rec.get("pull_number"),
            "changed_files": rec.get("changed_files", [])[:200],
            "changed_files_total": rec.get("changed_files_total"),
            "changed_files_source": rec.get("changed_files_source"),
            "coverage_complete": rec.get("coverage_complete"),
            "explanation": [qa.clip(x, 400) for x in rec.get("explanation", [])[:15]],
            "matched_rule_ids": rec.get("matched_rule_ids", [])[:20],
            "cases": [
                {"case_id": c.get("case_id"), "title": qa.clip(c.get("title"), 200), "reasons": c.get("reasons")}
                for c in rec.get("cases", [])[:50]
            ],
        }
        ref = f"qa_regression:{rec.get('recommendation_id')}"
    else:
        repository = req.input.get("repository")
        matched, cases, lines, stats = compute_recommendation(pk, repository, files)
        baseline = {
            "source": "deterministic rule and path matching over the changed files supplied with this request "
            "(not verified against GitHub)",
            "repository": repository,
            "changed_files": files[:200],
            "coverage_complete": False,
            "explanation": [qa.clip(x, 400) for x in lines[:15]],
            "matched_rule_ids": matched[:20],
            "unmatched_files": stats.get("unmatched"),
            "cases": [
                {"case_id": c.get("case_id"), "title": qa.clip(c.get("title"), 200), "reasons": c.get("reasons")}
                for c in cases[:50]
            ],
        }
        ref = "qa_regression:rule_based"
    return [
        ContextItem(ref, "regression_baseline", "qa.regression", baseline, project_id),
        *qa.case_items(account_id, project_id, limit=60),
        *qa.defect_items(account_id, project_id, limit=25),
        *qa.report_items(account_id, project_id, limit=5),
    ]


def simulate(sim: SimulationInput) -> dict[str, Any]:
    baseline = qa.refs_of(sim.refs, "qa_regression:")
    cases = qa.refs_of(sim.refs, "qa_case:")
    defects = qa.refs_of(sim.refs, "defect:")
    return {
        "summary": "Simulated regression analysis.",
        "affected_areas": [
            {
                "name": "Simulated: changed component",
                "impact": "direct",
                "reason": "Simulated: the changed files belong to it.",
                "evidence_refs": baseline[:1],
            },
            {
                "name": "Simulated: shared consumers",
                "impact": "indirect",
                "reason": "Simulated: uses the changed shared code.",
                "evidence_refs": baseline[:1],
            },
            {"name": "Simulated: other areas", "impact": "unknown", "reason": "Simulated.", "evidence_refs": []},
        ],
        "recommended_cases": [
            {"case_ref": c, "impact": "direct", "reason": "Simulated reason.", "evidence_refs": [c, *defects[:1]]}
            for c in cases[:3]
        ],
        "new_tests": [],
        "information_limitations": ["Simulated: repository structure and dependency data were not available."],
        "coverage_statement": NOT_EXHAUSTIVE + " " + qa.SIMULATED_NOTE,
    }


def on_result(outcome: RunOutcome) -> dict[str, Any]:
    project_id = outcome.project_id
    if not project_id:
        return {"recommendation_ids": []}
    known = set(outcome.refs)
    recommended = [
        {
            "case_ref": r["case_ref"],
            "reason": f"[{r.get('impact')}] {r.get('reason')}",
            "evidence_refs": r["evidence_refs"],
        }
        for r in outcome.output.get("recommended_cases") or []
        if r.get("case_ref") in known and r["case_ref"].startswith("qa_case:")
    ]
    proposals: list[dict[str, Any]] = []
    if recommended:
        proposals.append(_regression_proposal(outcome, recommended, "AI regression analysis"))
    cases = [qa.ai_case_payload(c, outcome) for c in qa.new_cases(outcome.output.get("new_tests") or [], outcome.refs)]
    if cases:
        proposals.append(
            {
                "kind": "qa_plan",
                "title": f"Add {len(cases)} new regression test case(s)",
                "summary": str(outcome.output.get("summary") or ""),
                "action": {"type": "create_test_cases", "params": {"cases": cases[:30]}},
                "targets": [qa.project_target(project_id)],
                "evidence": sorted({r for c in outcome.output.get("new_tests") or [] for r in c["evidence_refs"]}),
                "risks": [NOT_EXHAUSTIVE],
                "expected_outcome": "AI-drafted regression test cases (needs-review, not run).",
                "impact": "low",
            }
        )
    return qa.propose_all(outcome, proposals)


SPEC = register_feature(
    FeatureSpec(
        name=NAME,
        title="Regression analysis",
        description="Extends the rule-based regression recommendation with affected-area analysis (never exhaustive)",
        input_schema=INPUT,
        output_schema=OUTPUT,
        prompt=PROMPT,
        context=(
            ContextNeed("project", required=True),
            ContextNeed("tasks", limit=20, priority=25),
            ContextNeed("github_activity", limit=20, priority=30),
            ContextNeed("knowledge", limit=3, priority=35),
        ),
        route_class="deep",
        max_output_tokens=8000,
        max_context_tokens=24000,
        requires_project=True,
        simulated_output=simulate,
        context_builder=build_context,
        context_builder_priority=85,
        on_result=on_result,
        subsystem=qa.SUBSYSTEM,
    )
)
