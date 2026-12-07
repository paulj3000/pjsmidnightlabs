"""AI Code Review Manager (v0.7, PML05): independent verification (section 42), release readiness (section 43),
workflow templates and lifecycle (sections 44-47). Deterministic gates stay authoritative; AI is advisory and never
a formal approval."""

from __future__ import annotations

import dataclasses

from ai_review_helpers import HEAD, call, create_review, review_env_fixture  # noqa: F401  (fixture review_env)

from ai_engine import features as feature_registry
from ai_features._review import readiness, templates
from backend_helpers import dash

RC_BASE = "/v1/qa/projects/{projectId}/releases"


def create_rc(project_id: str, gates: list[dict] | None = None, sub: str = "user-a") -> dict:
    payload = {"name": "v1.0", "environment": "staging", "commits": [{"repository": "acme/web", "commit_sha": HEAD}]}
    if gates is not None:
        payload["gates"] = gates
    status, data = dash(f"POST {RC_BASE}", sub, path_params={"projectId": project_id}, body=payload)
    assert status == 201, data
    return data["data"]


def assess(project_id: str, rc_id: str) -> dict:
    status, data = dash(f"POST {RC_BASE}/{{rcId}}/assess", path_params={"projectId": project_id, "rcId": rc_id})
    assert status == 200, data
    return data["data"]


def readiness_call(method: str, project_id: str, rc_id: str, sub: str = "user-a"):
    return call(
        f"{method} /v1/ai/projects/{{projectId}}/releases/{{rcId}}/readiness",
        sub,
        path_params={"projectId": project_id, "rcId": rc_id},
        body={} if method == "POST" else None,
    )


def force_decision(monkeypatch, decision: str) -> None:
    spec = feature_registry.get_feature("review.release_readiness")
    original = spec.simulated_output

    def fake(sim):
        return original(sim) | {"recommended_decision": decision}

    monkeypatch.setitem(
        feature_registry._registry, "review.release_readiness", dataclasses.replace(spec, simulated_output=fake)
    )


def test_gate_ceiling_and_clamp():
    blocked = {"status": "blocked", "results": [{"required": True, "result": "failed"}]}
    ready = {"status": "ready_for_approval", "results": [{"required": True, "result": "passed"}]}
    assert readiness.clamp("ready_for_owner_decision", blocked) == ("do_not_release", True)
    assert readiness.clamp("do_not_release", ready) == ("do_not_release", False)
    assert readiness.clamp("ready_for_owner_decision", ready) == ("ready_for_owner_decision", False)
    assert readiness.clamp("ready_for_owner_decision", None) == ("insufficient_information", True)
    assert readiness.clamp("nonsense", ready) == ("insufficient_information", False)


def test_ai_readiness_never_overrides_a_failed_gate_or_approves(review_env, monkeypatch):
    pid = review_env["project_id"]
    rc = create_rc(pid, [{"type": "defect_threshold", "required": True, "config": {}}])
    from qa.keys import qa_partition
    from shared import db

    db.platform_table().put_item(
        Item={
            "pk": qa_partition(review_env["account_id"], pid),
            "sk": "DEFECT#def_" + "4" * 26,
            "account_id": review_env["account_id"],
            "project_id": pid,
            "defect_id": "def_" + "4" * 26,
            "key": "DEF-4",
            "severity": "critical",
            "status": "open",
        }
    )
    assessment = assess(pid, rc["rc_id"])
    assert assessment["status"] == "blocked"
    force_decision(monkeypatch, "ready_for_owner_decision")  # the model tries to wave the release through
    status, data = readiness_call("POST", pid, rc["rc_id"])
    assert status == 202, data
    view = data["data"]
    assert view["authoritative"]["status"] == "blocked" and view["formal_approval"] is False
    advisory = view["ai_advisory"]
    assert advisory["recommended_decision"] == "ready_for_owner_decision"
    assert advisory["effective_ai_recommendation"] == "do_not_release" and advisory["conflicts_with_gates"] is True
    assert advisory["simulated"] is True and advisory["run"]["simulated"] is True
    # Nothing changed on the release candidate: no approval, same deterministic status.
    detail = dash(f"GET {RC_BASE}/{{rcId}}", path_params={"projectId": pid, "rcId": rc["rc_id"]})[1]["data"]
    assert detail["status"] == "blocked" and detail["approvals"] == []
    assert view["authoritative"]["owner_decision"] is None
    status, again = readiness_call("GET", pid, rc["rc_id"])
    assert status == 200 and len(again["data"]["history"]) == 1


def test_readiness_without_assessment_is_insufficient_information(review_env):
    pid = review_env["project_id"]
    rc = create_rc(pid)
    status, data = readiness_call("GET", pid, rc["rc_id"])
    assert status == 200 and data["data"]["ai_advisory"] is None
    assert data["data"]["authoritative"]["status"] == "not_assessed"
    status, data = readiness_call("POST", pid, rc["rc_id"])
    assert status == 202
    assert data["data"]["ai_advisory"]["effective_ai_recommendation"] in (
        "insufficient_information",
        "do_not_release",
    )


def test_readiness_tenant_isolation(review_env):
    pid = review_env["project_id"]
    rc = create_rc(pid)
    assert readiness_call("GET", pid, rc["rc_id"], "user-b")[0] == 404
    assert readiness_call("POST", pid, rc["rc_id"], "user-b")[0] == 404
    assert readiness_call("GET", review_env["other_project"], rc["rc_id"], "user-b")[0] == 404
    assert readiness_call("GET", pid, "rc_" + "0" * 26)[0] == 404


def test_verification_ledger_never_counts_ai_as_independent(review_env):
    review = create_review(review_env["project_id"])
    status, data = call("GET /v1/ai/reviews/{reviewId}/verification", path_params={"reviewId": review["review_id"]})
    assert status == 200, data
    ledger = data["data"]
    assert ledger["evidence"]["ai_recommendation"]["present"] is True
    assert ledger["independently_verified"] is False and ledger["policy_customizable"] is False
    steps = {s["step"]: s for s in ledger["steps"]}
    assert steps["ai_code_review"]["satisfied"] is True and steps["ai_code_review"]["advisory"] is True
    assert steps["release_approval"]["satisfied"] is False
    assert ledger["evidence"]["formal_approval"]["present"] is False
    # Five more AI reviews of the same SHA are still not independent verification.
    for kind in ("security", "architecture"):
        create_review(review_env["project_id"], kind=kind)
    again = call("GET /v1/ai/reviews/{reviewId}/verification", path_params={"reviewId": review["review_id"]})[1]
    assert len(again["data"]["evidence"]["ai_recommendation"]["items"]) == 3
    assert again["data"]["independently_verified"] is False


def test_templates_are_safe_guidance_only(review_env):
    status, data = call("GET /v1/ai/review/workflow-templates")
    assert status == 200
    catalog = data["data"]
    assert len(catalog["templates"]) == 12 and all(t["valid"] for t in catalog["templates"])
    assert len(catalog["lifecycle"]) == 21 and catalog["customization"] == "not_available"
    assert "never executes" in catalog["limits"]["execution"]
    assert templates.validate({"steps": ["run_shell"]})
    assert templates.validate({"steps": []})
    for t in templates.TEMPLATES:
        assert templates.validate(t) == []
