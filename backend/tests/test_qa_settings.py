from __future__ import annotations

import pytest
from qa_helpers import create_project, qa

from backend_helpers import dash


def test_defaults_when_absent(aws):
    pid = create_project()
    status, body = qa("GET", "/settings", pid)
    assert status == 200, body
    data = body["data"]
    assert data["project_id"] == pid
    assert data["require_verification_to_close"] is True
    assert data["evidence_retention_days"] == 365
    assert data["version"] == 1
    types = [g["type"] for g in data["default_gates"]]
    assert types == [
        "manual_plans",
        "automated_suites",
        "github_checks",
        "code_review",
        "defect_threshold",
        "owner_approval",
    ]
    assert all(g["required"] for g in data["default_gates"])
    review = next(g for g in data["default_gates"] if g["type"] == "code_review")
    assert review["config"] == {"min_approvals": 1}


def test_get_qa_settings_helper(aws):
    from qa.settings import get_qa_settings

    pid = create_project()
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    assert get_qa_settings(account_id, pid)["require_verification_to_close"] is True
    qa("PUT", "/settings", pid, body={"require_verification_to_close": False})
    assert get_qa_settings(account_id, pid)["require_verification_to_close"] is False


def test_update_and_concurrency(aws):
    pid = create_project()
    gates = [
        {"type": "manual_plans", "label": "Plans", "required": True, "config": {"plan_ids": []}},
        {"gate_id": "dt", "type": "defect_threshold", "config": {"max_critical": 0, "max_high": 2}},
    ]
    status, body = qa(
        "PUT",
        "/settings",
        pid,
        body={"default_gates": gates, "evidence_retention_days": 30, "expected_version": 1},
    )
    assert status == 200, body
    data = body["data"]
    assert data["version"] == 2 and data["evidence_retention_days"] == 30 and data["updated_at"]
    assert data["default_gates"][1]["gate_id"] == "dt"
    assert data["default_gates"][1]["label"] == "Defect threshold"
    assert data["default_gates"][0]["gate_id"].startswith("gate_")
    # Stale version.
    status, body = qa("PUT", "/settings", pid, body={"evidence_retention_days": 31, "expected_version": 1})
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, body = qa("PUT", "/settings", pid, body={"evidence_retention_days": 31, "expected_version": 2})
    assert status == 200 and body["data"]["version"] == 3
    # Read-only fields echoed back by the client are ignored.
    status, body = qa("PUT", "/settings", pid, body={**body["data"], "expected_version": 3})
    assert status == 200
    status, audit = dash("GET /v1/audit")
    assert any(a["action"] == "qa.settings_updated" for a in audit["data"]["items"])


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"evidence_retention_days": 0}, "evidence_retention_days"),
        ({"evidence_retention_days": 100000}, "evidence_retention_days"),
        ({"require_verification_to_close": "yes"}, "require_verification_to_close"),
        ({"default_gates": [{"type": "nope"}]}, "default_gates[0].type"),
        (
            {"default_gates": [{"type": "code_review", "config": {"min_approvals": -1}}]},
            "default_gates[0].config.min_approvals",
        ),
        ({"default_gates": [{"type": "owner_approval", "config": {"x": 1}}]}, "default_gates[0].config.x"),
        (
            {"default_gates": [{"type": "manual_plans", "config": {"plan_ids": ["bad"]}}]},
            "default_gates[0].config.plan_ids",
        ),
        (
            {"default_gates": [{"gate_id": "a", "type": "security"}, {"gate_id": "a", "type": "performance"}]},
            "default_gates[1].gate_id",
        ),
        ({"default_gates": "x"}, "default_gates"),
        ({"account_id": "acct_x"}, "account_id"),
    ],
)
def test_validation(aws, payload, field):
    pid = create_project()
    status, body = qa("PUT", "/settings", pid, body=payload)
    assert status == 422, body
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_isolation(aws):
    pid = create_project()
    qa("PUT", "/settings", pid, body={"evidence_retention_days": 10})
    dash("GET /v1/account", "user-b")
    assert qa("GET", "/settings", pid, "user-b")[0] == 404
    assert qa("PUT", "/settings", pid, "user-b", body={"evidence_retention_days": 5})[0] == 404
    assert qa("GET", "/settings", pid)[1]["data"]["evidence_retention_days"] == 10
