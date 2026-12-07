"""AI release readiness on top of the deterministic Release Readiness Manager (spec section 43).

The QA Manager's release candidates and assessments (``qa/readiness.py``) stay the only authority: their quality
gates are evaluated deterministically, and only the owner's approval decision there approves a release. This module

* starts an advisory AI analysis (``review.release_readiness``) of one release candidate -- it never runs, changes
  or replaces a deterministic assessment and never records an approval;
* returns both side by side: the deterministic result (authoritative) and the AI analysis (advisory), with the AI's
  recommended decision **clamped** so it can never be more permissive than the gates allow
  (``effective_ai_recommendation``; ``conflicts_with_gates`` marks every attempted override).

Storage: ``ACCT#<a>#AIREVIEW`` / ``READINESS#<project_id>#<rc_id>`` holds the ids of the advisory runs (newest
first). Nothing here deploys, merges or writes to GitHub.
"""

from __future__ import annotations

from typing import Any

from ai_features._review import store
from shared import db
from shared.timeutil import now_iso

FEATURE = "review.release_readiness"
DECISIONS = (
    "do_not_release",
    "insufficient_information",
    "release_after_blockers_resolved",
    "ready_for_owner_decision",
)
RANK = {name: idx for idx, name in enumerate(DECISIONS)}
AUTHORITY = (
    "Only the deterministic quality gates and the owner's approval decision in the QA Manager decide a release. "
    "The AI assessment is advisory: it is never an approval and can never override a failed required gate."
)


def _sk(project_id: str, rc_id: str) -> str:
    return f"READINESS#{project_id}#{rc_id}"


def _release(account_id: str, project_id: str, rc_id: str) -> dict[str, Any]:
    from qa.readiness import release_detail

    return release_detail(account_id, project_id, rc_id)  # 404 for unknown/foreign projects and candidates


def gate_ceiling(assessment: dict[str, Any] | None) -> str:
    """The most permissive decision the deterministic result allows."""
    if not assessment:
        return "insufficient_information"
    results = assessment.get("results") or []
    if assessment.get("status") == "blocked" or any(
        r.get("required", True) and r.get("result") == "failed" for r in results
    ):
        return "do_not_release"
    if assessment.get("status") == "ready_for_approval":
        return "ready_for_owner_decision"
    return "release_after_blockers_resolved"


def clamp(ai_decision: str | None, assessment: dict[str, Any] | None) -> tuple[str, bool]:
    ceiling = gate_ceiling(assessment)
    if ai_decision not in RANK:
        return ceiling if ceiling != "ready_for_owner_decision" else "insufficient_information", False
    if RANK[ai_decision] > RANK[ceiling]:
        return ceiling, True
    return ai_decision, False


def start(account_id: str, project_id: str, rc_id: str, actor: str) -> dict[str, Any]:
    from ai_engine import runs

    _release(account_id, project_id, rc_id)
    run = runs.enqueue_run(account_id, actor=actor, feature=FEATURE, input={"rc_id": rc_id}, project_id=project_id)
    pk = store.partition(account_id)
    db.platform_table().update_item(
        Key={"pk": pk, "sk": _sk(project_id, rc_id)},
        UpdateExpression="SET account_id = :a, project_id = :p, rc_id = :r, updated_at = :now, expires_at = :ttl, "
        "run_ids = list_append(:run, if_not_exists(run_ids, :empty))",
        ExpressionAttributeValues={
            ":a": account_id,
            ":p": project_id,
            ":r": rc_id,
            ":now": now_iso(),
            ":ttl": store._ttl(),
            ":run": [run["run_id"]],
            ":empty": [],
        },
    )
    return view(account_id, project_id, rc_id)


def view(account_id: str, project_id: str, rc_id: str) -> dict[str, Any]:
    from ai_engine import runs

    release = _release(account_id, project_id, rc_id)
    assessment = release.get("latest_assessment")
    item = db.platform_table().get_item(Key={"pk": store.partition(account_id), "sk": _sk(project_id, rc_id)})
    record = item.get("Item") or {}
    history = []
    latest = None
    if record.get("account_id") == account_id:
        for run_id in list(record.get("run_ids") or [])[:20]:
            run = runs.get_item(account_id, str(run_id))
            if run is None:
                continue
            history.append(
                {
                    "run_id": run["run_id"],
                    "status": run.get("status"),
                    "simulated": bool(run.get("simulated")),
                    "created_at": run.get("created_at"),
                }
            )
            if latest is None:
                latest = runs.public_run(run)
    advisory = None
    if latest is not None:
        output = latest.get("output") or {}
        effective, conflict = clamp(output.get("recommended_decision"), assessment)
        advisory = {
            "run": latest,
            "label": "AI advisory",
            "simulated": bool(latest.get("simulated")),
            "recommended_decision": output.get("recommended_decision"),
            "effective_ai_recommendation": effective,
            "conflicts_with_gates": conflict,
            "assessed_against": assessment.get("assessment_id") if assessment else None,
            "note": "The AI recommendation was limited to what the deterministic gates allow."
            if conflict
            else "Advisory only; see the deterministic result for the authoritative status.",
        }
    approvals = release.get("approvals") or []
    return {
        "project_id": project_id,
        "rc_id": rc_id,
        "release": {k: release.get(k) for k in ("name", "environment", "status", "commits")},
        "authoritative": {
            "source": "deterministic_quality_gates",
            "status": assessment.get("status") if assessment else "not_assessed",
            "assessment_id": assessment.get("assessment_id") if assessment else None,
            "assessed_at": assessment.get("assessed_at") if assessment else None,
            "gates": [
                {k: r.get(k) for k in ("gate_id", "type", "label", "required", "result", "summary")}
                for r in (assessment or {}).get("results") or []
            ],
            "owner_decision": approvals[0] if approvals else None,
        },
        "ai_advisory": advisory,
        "history": history,
        "decision_authority": AUTHORITY,
        "formal_approval": False,
    }
