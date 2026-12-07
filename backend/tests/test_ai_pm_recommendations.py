"""AI Project Manager features against the real Recommendation store and executors (PML03, v0.6): every proposal is
stored pending in the run's own account, passes the executor's static checks, and applying an approved one (Assisted
mode, by a person) produces exactly the documented change."""

from __future__ import annotations

import pytest
from work_helpers import work

from ai_engine.engine import run_feature_sync
from ai_engine.testing import enable_simulated
from ai_features import executors
from ai_features import recommendations as store

INPUTS = {
    "pm.prioritization": {},
    "pm.requirements": {"description": "Customers can save a card for faster checkout next time."},
    "pm.development_plan": {"scope": "small_feature"},
}


def run(env, feature):
    return run_feature_sync(
        env["account_id"], actor="user-a", feature=feature, input=INPUTS[feature], project_id=env["project_id"]
    )


def stored(env, run_id, account_id=None):
    items, _ = store.list_recommendations(account_id or env["account_id"], {"source_run_id": run_id, "limit": "100"})
    return items


@pytest.mark.parametrize("feature", sorted(INPUTS))
def test_proposals_are_stored_pending_and_executable(pm_env, feature):
    result = run(pm_env, feature)
    assert result["status"] == "succeeded", result
    ids = result["links"]["recommendation_ids"]
    assert ids and "recommendations_refused" not in result["links"], result["links"]
    items = stored(pm_env, result["run_id"])
    assert sorted(i["recommendation_id"] for i in items) == sorted(ids)
    for item in items:
        assert item["status"] == "proposed" and item["feature"] == feature
        assert item["project_id"] == pm_env["project_id"] and item["simulated"] is True
        executors.check_supported(store.get_item(pm_env["account_id"], item["recommendation_id"]))
    assert stored(pm_env, result["run_id"], pm_env["other_account"]) == []  # tenant isolation


def test_approved_priority_change_and_plan_task_apply_as_documented(pm_env):
    acct, pid = pm_env["account_id"], pm_env["project_id"]
    enable_simulated(acct, mode="assisted")
    prio = run(pm_env, "pm.prioritization")
    rec = stored(pm_env, prio["run_id"])[0]
    task_id = rec["targets"][0]["id"]
    store.approve(acct, rec["recommendation_id"], "owner@example.com", expected_hash=rec["approval_hash"])
    applied = store.apply(acct, rec["recommendation_id"], "owner@example.com")
    assert applied["status"] == "executed", applied.get("error")
    status, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": task_id})
    assert status == 200 and body["data"]["priority"] == rec["action"]["params"]["priority"]

    plan = run(pm_env, "pm.development_plan")
    first = next(i for i in stored(pm_env, plan["run_id"]) if i["action"]["params"]["plan"]["key"] == "T1")
    store.approve(acct, first["recommendation_id"], "owner@example.com", expected_hash=first["approval_hash"])
    applied = store.apply(acct, first["recommendation_id"], "owner@example.com")
    assert applied["status"] == "executed", applied.get("error")
    created = applied["result"]["created"][0]
    status, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": created["id"]})
    task = body["data"]
    assert task["status"] == "backlog" and task["requirement_ids"] == [pm_env["approved"]["requirement_id"]]
    assert task["description"] == first["action"]["params"]["description"] and "AI estimate:" in task["description"]
    assert task["estimate_hours"] == 12  # the simulated range 4-12: stored in the task's own field (upper bound)
    assert [(t["type"], t["id"], t.get("version")) for t in first["targets"]] == [("project", pid, None)]
    # None members in the action (plan.suggested_agent) no longer need stripping: the approval hash agrees
    assert first["action"]["params"]["plan"].get("suggested_agent") is None


def test_approved_requirement_applies_as_draft(pm_env):
    acct, pid = pm_env["account_id"], pm_env["project_id"]
    enable_simulated(acct, mode="assisted")
    result = run(pm_env, "pm.requirements")
    rec = stored(pm_env, result["run_id"])[0]
    store.approve(acct, rec["recommendation_id"], "owner@example.com", expected_hash=rec["approval_hash"])
    assert [(t["type"], t["id"], t.get("version")) for t in rec["targets"]] == [("project", pid, None)]
    created = store.apply(acct, rec["recommendation_id"], "owner@example.com")["result"]["created"][0]
    assert created["type"] == "requirement" and created["status"] == "draft"
    status, body = work("GET", "/requirements/{requirementId}", pid, params={"requirementId": created["id"]})
    assert status == 200 and body["data"]["title"] == rec["action"]["params"]["title"]
