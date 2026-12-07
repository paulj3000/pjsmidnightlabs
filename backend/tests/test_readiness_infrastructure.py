"""v0.5.2 readiness: the platform-operators gate and the infrastructure (capacity / AI / deployment) section."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from backend_helpers import dash
from readiness import service as readiness
from shared.auth import groups_from_claims, is_platform_operator

SAMPLE = Path(__file__).with_name("data") / "infra_capacity_sample.json"
OPERATOR_LIST = {"cognito:groups": ["platform-operators"]}
OPERATOR_STRING = {"cognito:groups": "[platform-operators other]"}


@pytest.fixture
def capacity_file(tmp_path, monkeypatch):
    target = tmp_path / "infra_capacity.json"
    shutil.copy(SAMPLE, target)
    monkeypatch.setattr(readiness, "CAPACITY_PATH", target)
    return target


def get(sub="user-a", groups=None):
    kw = {"claim_overrides": groups} if groups else {}
    status, body = dash("GET /v1/readiness", sub, **kw)
    assert status == 200, body
    return body["data"]


# ---------------------------------------------------------------- claim parsing


@pytest.mark.parametrize(
    "raw,expected",
    [
        (["platform-operators"], {"platform-operators"}),
        (["a", "platform-operators"], {"a", "platform-operators"}),
        ("[platform-operators other]", {"platform-operators", "other"}),
        ("[platform-operators]", {"platform-operators"}),
        ("platform-operators", {"platform-operators"}),
        ("[]", set()),
        ("", set()),
        (None, set()),
        (42, set()),
        ({"platform-operators": True}, set()),
        ([1, None, {"x": 1}], set()),
        ("[platform-operators-evil]", {"platform-operators-evil"}),
        ("[xplatform-operators]", {"xplatform-operators"}),
    ],
)
def test_groups_claim_formats(raw, expected):
    assert groups_from_claims({"cognito:groups": raw}) == frozenset(expected)
    assert is_platform_operator({"cognito:groups": raw}) == ("platform-operators" in expected)


def test_groups_missing_claims_are_safe():
    assert groups_from_claims(None) == frozenset()
    assert groups_from_claims({}) == frozenset()
    assert not is_platform_operator({"groups": ["platform-operators"]})


# ---------------------------------------------------------------- gate


def test_ordinary_user_gets_no_infrastructure_section(aws, capacity_file):
    data = get()
    assert "infrastructure" not in data
    assert {c["id"] for c in data["components"]} == {cid for cid, _n, _f in readiness.CHECKS}
    text = json.dumps(data).lower()
    for needle in ("baseline", "httpapi", "stack", "capacity", "synthesized"):
        assert needle not in text, needle


def test_lookalike_group_is_not_an_operator(aws, capacity_file):
    assert "infrastructure" not in get(groups={"cognito:groups": "[platform-operators-evil]"})
    assert "infrastructure" not in get(groups={"cognito:groups": ["Platform-Operators"]})


@pytest.mark.parametrize("groups", [OPERATOR_LIST, OPERATOR_STRING])
def test_operator_sees_infrastructure_in_both_claim_formats(aws, capacity_file, groups):
    data = get(groups=groups)
    infra = data["infrastructure"]
    capacity = infra["capacity"]
    assert capacity["source"] == "synthesized"
    assert capacity["label"] == readiness.SYNTHESIZED_LABEL
    assert capacity["thresholds"] == {"warn": 70, "high": 80, "block": 90}
    assert [s["name"] for s in capacity["stacks"]] == ["pml", "ai", "auth"]
    pml = capacity["stacks"][0]
    assert pml == {"name": "pml", "resources": 462, "limit": 500, "percent": 92.4, "status": "baseline_exception"}
    api = capacity["apis"][0]
    assert api["name"] == "HttpApi" and api["routes"] == 274 and api["route_limit"] == 300
    assert api["limit_adjustable"] is True and api["status"] == "baseline_exception"
    assert any("pml" in w and "baseline exception" in w for w in capacity["warnings"])
    comps = {c["id"]: c for c in infra["components"]}
    # Synthesized data above the high threshold needs attention; it is never reported healthy.
    assert comps["infra_capacity"]["status"] == "degraded"
    assert comps["deployment"]["status"] == "unverified"
    assert infra["deployment"]["status"] == "unverified"
    assert infra["queues"]["status"] in readiness.STATUSES
    assert all(c["status"] != "healthy" for c in infra["components"])
    # The base components (and their summary) are unchanged for operators.
    assert {c["id"] for c in data["components"]} == {cid for cid, _n, _f in readiness.CHECKS}


def test_synthesized_ok_is_configured_never_healthy(aws, capacity_file):
    doc = json.loads(capacity_file.read_text())
    for row in (*doc["stacks"], *doc["apis"]):
        row["status"] = "ok"
    capacity_file.write_text(json.dumps(doc))
    comps = {c["id"]: c for c in get(groups=OPERATOR_LIST)["infrastructure"]["components"]}
    assert comps["infra_capacity"]["status"] == "configured"
    assert "estimate" in comps["infra_capacity"]["detail"]


def test_missing_capacity_file_is_unverified(aws, tmp_path, monkeypatch):
    monkeypatch.setattr(readiness, "CAPACITY_PATH", tmp_path / "absent.json")
    infra = get(groups=OPERATOR_LIST)["infrastructure"]
    comps = {c["id"]: c for c in infra["components"]}
    assert comps["infra_capacity"]["status"] == "unverified"
    assert infra["capacity"]["source"] == "unavailable" and infra["capacity"]["stacks"] == []


@pytest.mark.parametrize("content", ["{not json", json.dumps({"schema": 2, "stacks": []}), json.dumps([1, 2])])
def test_unreadable_capacity_file_is_unverified(aws, capacity_file, content):
    capacity_file.write_text(content)
    comps = {c["id"]: c for c in get(groups=OPERATOR_LIST)["infrastructure"]["components"]}
    assert comps["infra_capacity"]["status"] == "unverified"


def test_capacity_rows_are_sanitized(aws, capacity_file):
    doc = json.loads(capacity_file.read_text())
    doc["stacks"].append(
        {"name": "arn:aws:cloudformation:us-west-1:123456789012:stack/x", "resources": 1, "limit": 500}
    )
    doc["stacks"].append({"name": "Pml123456789012", "resources": 1, "limit": 500, "status": "ok"})
    doc["apis"][0]["status"] = "totally-fine"
    doc["apis"][0]["endpoint"] = "https://abc.execute-api.us-west-1.amazonaws.com"
    doc["lambda_env"] = [{"name": "QUEUE_URL", "value": "https://sqs.us-west-1.amazonaws.com/123456789012/q"}]
    doc["git_sha"] = "<script>"
    capacity_file.write_text(json.dumps(doc))
    infra = get(groups=OPERATOR_LIST)["infrastructure"]
    names = [s["name"] for s in infra["capacity"]["stacks"]]
    assert names == ["pml", "ai", "auth"]
    assert infra["capacity"]["apis"][0]["status"] == "unverified"
    assert "endpoint" not in infra["capacity"]["apis"][0]
    assert infra["capacity"]["git_sha"] is None


def test_operator_output_has_no_account_ids_arns_or_queue_urls(aws, capacity_file, monkeypatch):
    monkeypatch.setenv("PML_AI_ENABLED", "false")
    monkeypatch.setenv("PML_AI_QUEUE_URL", "https://sqs.us-west-1.amazonaws.com/123456789012/pjsmidnightlabs-ai")
    data = get(groups=OPERATOR_LIST)
    text = json.dumps(data).lower()
    for needle in ("https://", "http://", "arn:", "sqs.", "amazonaws", "acct_", "pjsmidnight", "123456789012"):
        assert needle not in text, needle


def test_ai_infrastructure_configuration(aws, capacity_file, monkeypatch):
    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    monkeypatch.delenv("PML_AI_BEDROCK_ENABLED", raising=False)
    infra = get(groups=OPERATOR_LIST)["infrastructure"]
    comps = {c["id"]: c for c in infra["components"]}
    assert comps["ai_infrastructure"]["status"] == "unverified" and infra["ai"]["ai_enabled"] is None
    monkeypatch.setenv("PML_AI_ENABLED", "false")
    infra = get(groups=OPERATOR_LIST)["infrastructure"]
    assert {c["id"]: c for c in infra["components"]}["ai_infrastructure"]["status"] == "not_configured"
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    monkeypatch.setenv("PML_AI_BEDROCK_ENABLED", "true")
    infra = get(groups=OPERATOR_LIST)["infrastructure"]
    assert {c["id"]: c for c in infra["components"]}["ai_infrastructure"]["status"] == "configured"
    assert infra["ai"] == {
        "ai_enabled": True,
        "bedrock_enabled": True,
        "providers_configured": 0,
        "paid_calls": "disabled",
    }


def test_infrastructure_failure_never_breaks_the_page(aws, capacity_file, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("arn:aws:secret")

    monkeypatch.setattr(readiness, "check_capacity", boom)
    data = get(groups=OPERATOR_LIST)
    assert data["infrastructure"] is None and "arn:" not in json.dumps(data)
    assert len(data["components"]) == len(readiness.CHECKS)


def test_tenant_isolation_operator_section_is_not_tenant_data(aws, capacity_file):
    # Operators of account A and an ordinary user B: B's view never gains the section; the section holds only
    # deployment-wide synthesized facts (no tenant ids, no other account's data).
    a = get("user-a", groups=OPERATOR_LIST)
    b = get("user-b")
    assert "infrastructure" in a and "infrastructure" not in b
