"""AI QA dashboard data (PML04, v0.7, spec section 51).

One read-only, account-scoped summary per project that keeps two things strictly apart:

* ``measured`` -- facts from stored records: untested requirements, failed automated tests (as reported by CI),
  defects that have no AI analysis yet, defects awaiting retest, case/result counts. Nothing here comes from a model.
* ``ai`` -- AI output: open recommendations proposed by the ``qa.*`` features (recommended QA tests, suggested
  regression tests, AI-generated QA plans, corrective tasks) and recent ``qa.*`` analyses, each with its
  ``simulated`` flag / ``Simulated`` label. AI findings are never shown as verified defects or measured results.

Code review findings, security findings and release readiness recommendations are owned by the code review module
(PML05) and the QA Manager's deterministic release readiness; the dashboard links to them (``related``).

Every read is keyed by the authenticated account; the project must belong to it (404 otherwise).
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.conditions import Key

from ai_features import _qa_common as qa
from shared import db

OPEN_RECOMMENDATION_STATUSES = ("draft", "proposed", "awaiting_approval", "approved")
ANALYSIS_STATUSES = ("open", "triaged", "reopened", "assigned")
RETEST_STATUSES = ("ready_for_retest", "retesting")
MAX_LIST = 20


def _qa_runs(account_id: str, project_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """The account's newest AI runs of ``qa.*`` features for this project (one bounded query, newest first)."""
    from ai_engine import runs

    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(runs.partition(account_id)) & Key("sk").begins_with("RUN#"),
        ScanIndexForward=False,
        Limit=limit,
    )
    return [
        i
        for i in resp.get("Items", [])
        if i.get("account_id") == account_id
        and i.get("project_id") == project_id
        and str(i.get("feature") or "").startswith("qa.")
    ]


def _recommendations(account_id: str, project_id: str) -> list[dict[str, Any]]:
    from ai_features import recommendations as recs

    items, _ = recs.list_recommendations(
        account_id, {"project_id": project_id, "status": ",".join(OPEN_RECOMMENDATION_STATUSES), "limit": "100"}
    )
    return [r for r in items if str(r.get("feature") or "").startswith("qa.")]


def dashboard(account_id: str, project_id: str) -> dict[str, Any]:
    from ai_engine import runs as ai_runs
    from ai_features import _qa_settings
    from qa.common import require_project

    require_project(account_id, project_id)  # 404 for unknown or foreign projects
    facts = qa.qa_facts_item(account_id, project_id).data
    untested_ids = set(facts.get("requirement_ids_without_linked_cases") or [])
    untested = [
        {"requirement_id": i.data["requirement_id"], "key": i.data.get("key"), "title": i.data.get("title")}
        for i in qa.requirement_items(account_id, project_id, limit=200)
        if i.data["requirement_id"] in untested_ids
    ][:MAX_LIST]

    failed_reports = []
    seen_suites: set[str] = set()
    for report in qa.load_reports(account_id, project_id, limit=30):
        suite = str(report.get("suite") or "")
        if suite in seen_suites:
            continue
        seen_suites.add(suite)  # latest report per suite only
        if report.get("outcome") != "failed":
            continue
        failed = qa.failed_results(account_id, project_id, report["report_id"], limit=10)
        failed_reports.append(
            {
                **{k: v for k, v in qa.report_data(report).items() if k != "workflow_conclusion"},
                "failed_tests": [
                    {"index": int(r.get("index") or 0), "name": qa.clip(r.get("name"), 300), "status": r.get("status")}
                    for r in failed
                ],
            }
        )

    qa_runs = _qa_runs(account_id, project_id)
    analysed = {
        str((r.get("input") or {}).get("defect_id"))
        for r in qa_runs
        if r.get("feature") == "qa.defect_analysis" and r.get("status") in ("queued", "running", "succeeded")
    }
    defects = qa.load_defects(account_id, project_id)

    def brief(d: dict[str, Any]) -> dict[str, Any]:
        return {k: d.get(k) for k in ("defect_id", "key", "severity", "status")} | {
            "title": qa.clip(d.get("title"), 200)
        }

    rank = {s: i for i, s in enumerate(qa.DEFECT_SEVERITIES)}
    defects.sort(key=lambda d: (rank.get(d.get("severity"), 9), str(d.get("updated_at") or "")))
    needs_analysis = [
        brief(d) for d in defects if d.get("status") in ANALYSIS_STATUSES and d["defect_id"] not in analysed
    ]
    awaiting_retest = [brief(d) for d in defects if d.get("status") in RETEST_STATUSES]

    recommendations = _recommendations(account_id, project_id)

    def rec_view(r: dict[str, Any]) -> dict[str, Any]:
        keys = ("recommendation_id", "kind", "title", "status", "feature", "impact", "simulated", "created_at")
        out = {k: r.get(k) for k in keys}
        out["action_type"] = (r.get("action") or {}).get("type")
        out["label"] = "Simulated" if r.get("simulated") else None
        return out

    views = [rec_view(r) for r in recommendations]
    settings = _qa_settings.get_settings(account_id)
    return {
        "project_id": project_id,
        "measured": {
            "label": "Measured: from stored QA records and CI reports. Not produced by AI.",
            "facts": {k: v for k, v in facts.items() if k != "requirement_ids_without_linked_cases"},
            "untested_requirements": untested,
            "failed_automated_tests": failed_reports[:5],
            "defects_requiring_analysis": needs_analysis[:MAX_LIST],
            "defects_awaiting_retest": awaiting_retest[:MAX_LIST],
        },
        "ai": {
            "label": "AI findings: advisory proposals and analyses. Not verified defects or test results.",
            "recommended_tests": [
                v for v in views if v["kind"] == "qa_plan" and v["action_type"] == "create_test_cases"
            ][:MAX_LIST],
            "qa_plans": [v for v in views if v["kind"] == "qa_plan" and v["action_type"] != "create_test_cases"][
                :MAX_LIST
            ],
            "regression_tests": [v for v in views if v["kind"] == "regression_tests"][:MAX_LIST],
            "proposed_defects": [v for v in views if v["kind"] == "defect"][:MAX_LIST],
            "proposed_tasks": [v for v in views if v["kind"] == "task"][:MAX_LIST],
            "recent_analyses": [
                {
                    k: v
                    for k, v in ai_runs.public_run(r, full=False).items()
                    if k in ("run_id", "feature", "status", "simulated", "label", "created_at", "finished_at")
                }
                for r in qa_runs[:10]
            ],
        },
        "visual_qa": {
            "enabled": bool(settings["visual_qa_enabled"]) and project_id in settings["visual_qa_project_ids"],
            "external_providers_allowed": bool(settings["visual_qa_allow_external_providers"]),
        },
        "related": {
            "code_review": "Code review and security findings are shown on the Code Review dashboard.",
            "release_readiness": "Release readiness is decided by the QA Manager's deterministic gates and an "
            "authorized person; AI analyses are advisory.",
        },
    }
