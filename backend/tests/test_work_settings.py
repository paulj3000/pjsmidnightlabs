"""Task Manager workflow settings: defaults, validation, concurrency, audit and isolation."""

from __future__ import annotations

import pytest
from work_helpers import create_project, work

from backend_helpers import dash
from work import settings as work_settings


def test_defaults_when_never_saved(aws):
    pid = create_project()
    status, body = work("GET", "/work/settings", pid)
    assert status == 200
    data = body["data"]
    assert data["project_id"] == pid and data["version"] == 1
    assert data["require_verification_before_completion"] is True
    assert data["allow_dependency_override"] is False
    assert data["require_acceptance_criteria_for_qa"] is True
    assert data["disabled_transitions"] == [] and data["wip_limits"] == {}
    assert data["subsystems"] == [] and data["components"] == []


def test_update_versioning_and_audit(aws):
    pid = create_project()
    status, body = work(
        "PUT",
        "/work/settings",
        pid,
        body={
            "allow_dependency_override": True,
            "disabled_transitions": [["in_development", "ready_for_qa"], ["in_development", "ready_for_qa"]],
            "wip_limits": {"in_development": 5},
            "subsystems": ["api", "frontend"],
            "components": ["auth"],
            "expected_version": 1,
        },
    )
    assert status == 200, body
    data = body["data"]
    assert data["version"] == 2 and data["allow_dependency_override"] is True
    assert data["disabled_transitions"] == [["in_development", "ready_for_qa"]]
    assert data["wip_limits"] == {"in_development": 5} and data["subsystems"] == ["api", "frontend"]
    assert data["updated_by"] == "user-a" and data["updated_at"]
    assert work("GET", "/work/settings", pid)[1]["data"] == data
    status, body = work("PUT", "/work/settings", pid, body={"components": [], "expected_version": 2})
    assert status == 200 and body["data"]["version"] == 3 and body["data"]["components"] == []
    status, body = work("PUT", "/work/settings", pid, body={"components": ["x"], "expected_version": 2})
    assert status == 409 and body["error"]["code"] == "version_conflict"
    # no-op keeps the version
    status, body = work("PUT", "/work/settings", pid, body={"components": []})
    assert status == 200 and body["data"]["version"] == 3
    audit = dash("GET /v1/audit")[1]["data"]["items"]
    assert sum(1 for r in audit if r["action"] == "work.settings_updated") == 2


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"allow_dependency_override": "yes"}, "allow_dependency_override"),
        ({"disabled_transitions": [["backlog", "verified"]]}, "disabled_transitions[0]"),  # cannot add edges
        ({"disabled_transitions": [["backlog"]]}, "disabled_transitions[0]"),
        ({"disabled_transitions": "x"}, "disabled_transitions"),
        ({"wip_limits": {"in_development": 0}}, "wip_limits.in_development"),
        ({"wip_limits": {"doing": 1}}, "wip_limits.doing"),
        ({"subsystems": ["<bad>"]}, "subsystems[0]"),
        ({"bogus": True}, "bogus"),
        ({"expected_version": 0}, "expected_version"),
    ],
)
def test_validation(aws, body, field):
    pid = create_project()
    status, resp = work("PUT", "/work/settings", pid, body=body)
    assert status == 422, resp
    assert field in [d["field"] for d in resp["error"]["details"]]


def test_edge_allowed_policy():
    policy = work_settings.default_settings("p")
    assert work_settings.edge_allowed(policy, "verified", "completed")
    assert not work_settings.edge_allowed(policy, "ready_for_qa", "completed")
    assert not work_settings.edge_allowed(policy, "backlog", "verified")
    relaxed = {**policy, "require_verification_before_completion": False}
    assert work_settings.edge_allowed(relaxed, "ready_for_qa", "completed")
    disabled = {**policy, "disabled_transitions": [["verified", "completed"]]}
    assert not work_settings.edge_allowed(disabled, "verified", "completed")


def test_cross_account_isolation(aws):
    pid = create_project()
    create_project("user-b", name="B")
    assert work("GET", "/work/settings", pid, "user-b")[0] == 404
    assert work("PUT", "/work/settings", pid, "user-b", body={"allow_dependency_override": True})[0] == 404
    assert work("GET", "/work/settings", "not-a-project")[0] == 404
    assert work("GET", "/work/settings", pid)[1]["data"]["allow_dependency_override"] is False
