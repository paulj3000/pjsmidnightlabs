"""Workflow rules: CRUD, catalogue validation, limits, audit and account isolation."""

from __future__ import annotations

import pytest
from rules_helpers import account_id, create_project, create_rule, rule_route

from activity.service import list_audit
from backend_helpers import dash
from rules import store


def test_create_get_list_and_update_rule(aws):
    pid = create_project()
    rule = create_rule(project_id=pid, parameters={"severity": "critical"})
    assert rule["rule_id"].startswith("rul_")
    assert rule["mode"] == "recommend" and rule["enabled"] is True and rule["version"] == 1
    assert rule["parameters"] == {"severity": "critical"}
    assert rule["project_id"] == pid

    status, got = rule_route("GET", "", rule["rule_id"])
    assert status == 200 and got["data"]["name"] == rule["name"]

    status, listed = dash("GET /v1/rules")
    assert status == 200 and [r["rule_id"] for r in listed["data"]["items"]] == [rule["rule_id"]]
    _, filtered = dash("GET /v1/rules", query={"project_id": "other"})
    assert filtered["data"]["items"] == []

    status, updated = rule_route("PATCH", "", rule["rule_id"], body={"enabled": False, "expected_version": 1})
    assert status == 200, updated
    assert updated["data"]["enabled"] is False and updated["data"]["version"] == 2
    # Stale version -> 409
    status, err = rule_route("PATCH", "", rule["rule_id"], body={"name": "x", "expected_version": 1})
    assert status == 409 and err["error"]["code"] == "version_conflict"
    # Switching to account-wide scope
    status, updated = rule_route("PATCH", "", rule["rule_id"], body={"project_id": None, "mode": "automatic"})
    assert status == 200 and updated["data"]["project_id"] is None and updated["data"]["mode"] == "automatic"

    actions = [e["action"] for e in list_audit(account_id(), 20, None)[0]]
    assert "rule.created" in actions and "rule.updated" in actions and "rule.disabled" in actions


def test_catalogue_route(aws):
    status, body = dash("GET /v1/rules/catalogue")
    assert status == 200
    triggers = {t["trigger"] for t in body["data"]["triggers"]}
    assert {"job.failed", "host.offline", "github.pr_opened", "task.ready_for_qa"} <= triggers
    actions = {a["action"]: a for a in body["data"]["actions"]}
    assert actions["notify"]["automatic_allowed"] is True
    assert actions["recommend_transition"]["automatic_allowed"] is False


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"trigger": "job.exploded"}, "trigger"),
        ({"action": "run_shell"}, "action"),
        ({"parameters": {"severity": "apocalyptic"}}, "parameters.severity"),
        ({"parameters": {"command": "rm -rf /"}}, "parameters.command"),
        ({"code": "import os"}, "code"),
        ({"script": "echo hi"}, "script"),
        ({"expression": "1+1"}, "expression"),
        ({"conditions": {"anything": "x"}}, "conditions.anything"),
        ({"conditions": {"host_id": "not-a-host"}}, "conditions.host_id"),
        ({"mode": "yolo"}, "mode"),
        ({"name": ""}, "name"),
        (
            {"trigger": "host.offline", "action": "recommend_transition", "parameters": {"to_status": "blocked"}},
            "action",
        ),
        ({"action": "recommend_transition", "parameters": {"to_status": "verified"}}, "parameters.to_status"),
        ({"action": "recommend_transition", "parameters": {}}, "parameters.to_status"),
    ],
)
def test_invalid_rules_are_rejected(aws, payload, field):
    body = {"name": "Rule", "trigger": "job.failed", "action": "notify", **payload}
    status, err = dash("POST /v1/rules", body=body)
    assert status == 422, err
    assert field in {d["field"] for d in err["error"]["details"]}


@pytest.mark.parametrize("action", ["recommend_transition", "recommend_corrective_task", "recommend_external_update"])
def test_automatic_mode_only_for_safe_actions(aws, action):
    trigger = {
        "recommend_transition": "job.failed",
        "recommend_corrective_task": "qa.execution_failed",
        "recommend_external_update": "defect.verified",
    }[action]
    params = {"to_status": "in_development"} if action == "recommend_transition" else {}
    body = {"name": "R", "trigger": trigger, "action": action, "parameters": params, "mode": "automatic"}
    status, err = dash("POST /v1/rules", body=body)
    assert status == 422 and "mode" in {d["field"] for d in err["error"]["details"]}
    body["mode"] = "recommend"
    assert dash("POST /v1/rules", body=body)[0] == 201


@pytest.mark.parametrize(
    ("trigger", "action"),
    [("job.failed", "notify"), ("task.dependency_completed", "reevaluate_blocked"), ("host.offline", "flag_jobs")],
)
def test_automatic_mode_allowed_for_safe_actions(aws, trigger, action):
    rule = create_rule(trigger=trigger, action=action, mode="automatic")
    assert rule["mode"] == "automatic"


def test_patch_rejects_unknown_fields_and_invalid_combination(aws):
    rule = create_rule()
    status, _ = rule_route("PATCH", "", rule["rule_id"], body={"script": "x"})
    assert status == 422
    status, _ = rule_route("PATCH", "", rule["rule_id"], body={"action": "flag_jobs"})
    assert status == 422  # flag_jobs is only for host.offline


def test_rule_limit(aws, monkeypatch):
    monkeypatch.setattr(store, "MAX_RULES", 2)
    create_rule()
    create_rule()
    status, err = dash("POST /v1/rules", body={"name": "3", "trigger": "job.failed", "action": "notify"})
    assert status == 409 and err["error"]["code"] == "rule_limit_reached"


def test_foreign_project_is_404(aws):
    other_pid = create_project("user-b")
    status, _ = dash(
        "POST /v1/rules", body={"name": "R", "trigger": "job.failed", "action": "notify", "project_id": other_pid}
    )
    assert status == 404


def test_cross_account_isolation_on_rule_routes(aws):
    rule = create_rule()
    rid = rule["rule_id"]
    assert rule_route("GET", "", rid, "user-b")[0] == 404
    assert rule_route("PATCH", "", rid, "user-b", body={"enabled": False})[0] == 404
    assert rule_route("POST", "/dry-run", rid, "user-b", body={"event": {"type": "job.failed"}})[0] == 404
    assert rule_route("GET", "/executions", rid, "user-b")[0] == 404
    _, listed = dash("GET /v1/rules", "user-b")
    assert listed["data"]["items"] == []
    # The owner still sees it unchanged.
    status, got = rule_route("GET", "", rid)
    assert status == 200 and got["data"]["enabled"] is True


def test_malformed_ids_are_404(aws):
    for rid in ("../x", "rul_short", "RUL_01"):
        assert rule_route("GET", "", rid)[0] == 404
    assert dash("POST /v1/recommendations/{recommendationId}/apply", path_params={"recommendationId": "x"})[0] == 404
