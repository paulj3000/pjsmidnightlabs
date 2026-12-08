"""Apply executors of the AI QA Manager recommendations (PML04, v0.7). Registered into the Recommendation Center's
executor table by ``ai_features.executors`` (additive: new ``action.type`` values of the existing ``qa_plan`` kind).

=================  =======================  =========================================================================
kind               action.type              effect
=================  =======================  =========================================================================
qa_plan            create_test_cases        ``qa.cases.create_case`` for each proposed case (max 30), marked as
                                            AI drafts (tags ``ai-generated`` + ``needs-review``, metadata
                                            ``review_status=draft``); a case whose title matches an existing active
                                            case is skipped (no duplicates); requirement links are kept only for
                                            requirements of the account's project (others reported as skipped)
qa_plan            create_plan_with_cases   the same cases, plus ``qa.plans.create_plan`` -- a ``draft`` plan whose
                                            description lists the created case ids (linking cases into a plan uses
                                            DynamoDB BatchWriteItem, which the AI API role deliberately lacks; the
                                            owner adds them in the QA Manager, as for v0.6 regression plans)
=================  =======================  =========================================================================

The QA data model (v0.3) has no "draft" status for test cases (``active`` / ``archived``), so AI-generated cases are
marked by tags and metadata instead and carry **no result**: their latest result stays ``not_run`` until a person
executes them in a QA run. Nothing here creates a run, records an execution result, marks anything passed or
transitions a defect. Every field is copied through an allowlist and validated again by the existing QA validators
exactly as a user's request (tenant checks, field limits).
"""

from __future__ import annotations

from typing import Any

from shared.errors import ApiError

MAX_CASES = 30
CASE_FIELDS = (
    "title",
    "description",
    "preconditions",
    "steps",
    "expected_result",
    "priority",
    "test_type",
    "feature",
    "requirements",
)
PLAN_FIELDS = (
    "name",
    "description",
    "priority",
    "subsystem",
    "feature",
    "acceptance_criteria",
    "prerequisites",
    "target_release",
)
AI_TAGS = ["ai-generated", "needs-review"]


def _refuse(message: str) -> ApiError:
    return ApiError(422, "executor_invalid_action", message)


def _norm(title: Any) -> str:
    return " ".join(str(title or "").lower().split())


def _cases(params: dict[str, Any]) -> list[dict[str, Any]]:
    cases = params.get("cases")
    if not isinstance(cases, list) or not cases:
        raise _refuse("Propose at least one test case.")
    if len(cases) > MAX_CASES:
        raise _refuse(f"At most {MAX_CASES} test cases can be created by one recommendation.")
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("title"), str) or not case["title"].strip():
            raise _refuse("Every proposed test case needs a title.")
        if case.get("latest_result") or case.get("result") or case.get("status"):
            raise _refuse("AI cannot set a test result or status: proposed cases start as not run.")
    return cases


def check_cases(item: dict[str, Any]) -> None:
    from ai_features.executors import _params

    _cases(_params(item))


def check_plan_with_cases(item: dict[str, Any]) -> None:
    from ai_features.executors import _params

    params = _params(item)
    _cases(params)
    plan = params.get("plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("name"), str) or not plan["name"].strip():
        raise _refuse("A proposed test plan needs a name.")
    if plan.get("status") not in (None, "draft"):
        raise _refuse("AI can only propose draft test plans.")


def _metadata(item: dict[str, Any], case: dict[str, Any]) -> dict[str, str]:
    source = case.get("source") if isinstance(case.get("source"), dict) else {}
    meta = {
        "ai_generated": "true",
        "review_status": "draft",
        "ai_recommendation_id": str(item.get("recommendation_id") or "")[:100],
        "ai_run_id": str(item.get("source_run_id") or source.get("ai_run_id") or "")[:100],
        "ai_feature": str(item.get("feature") or "")[:100],
    }
    refs = [str(r) for r in case.get("evidence_refs") or [] if isinstance(r, str)]
    if refs:
        meta["ai_evidence_refs"] = ",".join(refs)[:500]
    return {k: v for k, v in meta.items() if v}


def _project_requirement_ids(account_id: str, project_id: str, cases: list[dict[str, Any]]) -> set[str]:
    """Ids of the requirements of this account's project (read only when a proposed case names any)."""
    if not any(case.get("requirements") for case in cases):
        return set()
    from work.requirements import load_requirements

    return {
        str(r["requirement_id"])
        for r in load_requirements(account_id, project_id)
        if r.get("requirement_id") and r.get("account_id", account_id) == account_id
    }


def _create_cases(account_id: str, item: dict[str, Any], actor: str) -> tuple[list[dict], list[dict]]:
    from ai_features.executors import _params, _pick
    from qa import common
    from qa.cases import create_case, load_cases

    params = _params(item)
    pk = common.project_pk(account_id, item["project_id"])
    existing = {_norm(c.get("title")) for c in load_cases(account_id, pk) if c.get("status", "active") == "active"}
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    cases = _cases(params)
    known_requirements = _project_requirement_ids(account_id, item["project_id"], cases)
    for case in cases:
        title_key = _norm(case.get("title"))
        if title_key in existing:
            skipped.append({"type": "qa_case", "title": str(case.get("title"))[:200], "reason": "duplicate_title"})
            continue
        payload = _pick(case, CASE_FIELDS)
        payload["steps"] = [
            {k: v for k, v in s.items() if k in ("instruction", "expected_result") and v}
            for s in payload.get("steps") or []
            if isinstance(s, dict)
        ]
        if "requirements" in payload:  # only requirements of this account's project are ever linked
            requested = payload["requirements"] if isinstance(payload["requirements"], list) else []
            payload["requirements"] = [r for r in requested if isinstance(r, str) and r in known_requirements]
            skipped.extend(
                {"type": "requirement_link", "id": str(r)[:100], "reason": "requirement_not_found"}
                for r in requested
                if not (isinstance(r, str) and r in known_requirements)
            )
        payload["tags"] = list(AI_TAGS)
        payload["metadata"] = _metadata(item, case)
        payload["change_note"] = f"Created from AI recommendation {item.get('recommendation_id')}"[:500]
        new = create_case(account_id, item["project_id"], payload, actor)
        existing.add(title_key)
        created.append({"type": "qa_case", "id": new.get("case_id"), "title": new.get("title")})
    return created, skipped


def create_test_cases(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    created, skipped = _create_cases(account_id, item, actor)
    out: dict[str, Any] = {
        "created": created,
        "note": "Test cases were created as AI drafts (tags ai-generated, needs-review). They have no result until "
        "someone executes them in a QA run.",
    }
    if skipped:
        out["skipped"] = skipped
    return out


def create_plan_with_cases(account_id: str, item: dict[str, Any], actor: str) -> dict[str, Any]:
    from ai_features.executors import _params, _pick
    from qa.plans import create_plan

    created, skipped = _create_cases(account_id, item, actor)
    plan_params = _params(item).get("plan") or {}
    payload = _pick(plan_params, PLAN_FIELDS)
    ids = [c["id"] for c in created if c.get("id")]
    description = str(payload.get("description") or "")
    if ids:
        description = (
            (description + "\n\n" if description else "")
            + "AI-drafted test cases to add to this plan in the QA Manager: "
            + ", ".join(ids)
        )
    if description:
        payload["description"] = description[:5000]
    payload["status"] = "draft"
    payload["metadata"] = {
        "ai_generated": "true",
        "review_status": "draft",
        "ai_recommendation_id": str(item.get("recommendation_id") or "")[:100],
    }
    plan = create_plan(account_id, item["project_id"], payload, actor)
    out: dict[str, Any] = {
        "created": [{"type": "qa_plan", "id": plan.get("plan_id"), "status": plan.get("status")}, *created],
        "note": "A draft test plan and AI-drafted test cases were created. Add the listed cases to the plan in the QA "
        "Manager; no case has a result until it is executed.",
    }
    if skipped:
        out["skipped"] = skipped
    return out


def register(ops: list, op_cls: type, checks: dict, what_changes: dict, perm_user: str) -> None:
    """Add the QA executors to the Recommendation Center tables (called once by ``ai_features.executors``)."""
    ops.extend(
        [
            op_cls(
                "qa_plan",
                "create_test_cases",
                "Create AI-drafted test cases (not run)",
                (perm_user, "QA test case create (project)"),
                run=create_test_cases,
            ),
            op_cls(
                "qa_plan",
                "create_plan_with_cases",
                "Create a draft QA plan with AI-drafted test cases",
                (perm_user, "QA plan create (project)", "QA test case create (project)"),
                run=create_plan_with_cases,
            ),
        ]
    )
    checks[("qa_plan", "create_test_cases")] = check_cases
    checks[("qa_plan", "create_plan_with_cases")] = check_plan_with_cases
    what_changes[("qa_plan", "create_test_cases")] = (
        "New test cases are created as AI drafts (tagged ai-generated, needs-review), with no result."
    )
    what_changes[("qa_plan", "create_plan_with_cases")] = (
        "A draft QA plan '{title}' and its AI-drafted test cases (no results) are created."
    )
