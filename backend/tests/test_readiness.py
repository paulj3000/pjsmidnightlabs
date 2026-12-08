"""v0.5.1 production readiness: GET /v1/readiness (tenant-scoped, observed-only 'healthy', no secrets)."""

import json
from datetime import timedelta

import pytest
from qa_helpers import create_case, create_plan, create_project, create_run, finalize
from rules_helpers import create_rule

from backend_helpers import dash
from orch_helpers import heartbeat, register_host
from readiness import service as readiness
from shared.timeutil import iso, now

STATUSES = set(readiness.STATUSES)


def get(sub="user-a"):
    status, body = dash("GET /v1/readiness", sub)
    assert status == 200, body
    return {c["id"]: c for c in body["data"]["components"]}, body["data"]


def test_fresh_account_is_never_shown_healthy_without_observation(aws):
    comps, data = get()
    assert set(comps) == {cid for cid, _n, _f in readiness.CHECKS}
    assert all(c["status"] in STATUSES and c["detail"] for c in comps.values())
    # Only the application itself was observed (this request); everything else is not set up or unverified.
    assert comps["application"]["status"] == "healthy"
    assert comps["github_app"]["status"] == "not_configured"
    assert comps["trello"]["status"] == "not_configured"
    assert comps["orchestrator_api"]["status"] == "unverified"
    assert comps["email"]["status"] == "not_configured"
    assert comps["hosts"]["status"] == "not_configured" and comps["hosts"]["count"] == 0
    assert comps["providers"]["status"] == "unverified"
    assert comps["remote_execution"]["status"] == "not_configured"
    assert comps["rules"]["status"] == "not_configured"
    assert comps["queues"]["status"] == "healthy"  # DLQs exist (moto) and were read: observed empty
    assert comps["owner_qa"]["status"] == "not_configured"
    assert comps["owner_qa"]["docs"] == "/docs/operations/owner-qa-v0.7"
    assert comps["budgets"]["status"] in ("unverified", "not_configured")
    assert sum(data["summary"].values()) == len(comps) and data["attention_required"] == 0


def test_response_contains_no_secrets_urls_or_arns(aws, monkeypatch):
    monkeypatch.setenv("SES_FROM_ADDRESS", "noreply@example.com")
    _comps, data = get()
    text = json.dumps(data)
    for needle in ("https://", "http://", "arn:", "sqs.", "amazonaws", "noreply@example.com", "acct_", "pjsmidnight"):
        assert needle not in text.lower(), needle
    assert "123456789012" not in text


def test_hosts_providers_and_orchestrator_api_follow_observations(aws):
    host = register_host(providers=[{"provider": "claude_code", "available": True, "authenticated": True}])
    comps, _ = get()
    # Registered but before any heartbeat: registration itself counts as contact only via last_heartbeat_at.
    assert comps["hosts"]["count"] == 1
    status, _ = heartbeat(host["credential"])
    assert status == 200
    comps, _ = get()
    assert comps["orchestrator_api"]["status"] == "healthy"
    assert comps["hosts"]["status"] == "healthy" and comps["hosts"]["online"] == 1
    assert comps["providers"]["status"] == "healthy" and "claude_code" in comps["providers"]["detail"]
    # Another account sees none of it.
    other, _ = get("user-b")
    assert other["hosts"]["count"] == 0 and other["orchestrator_api"]["status"] == "unverified"


def test_offline_hosts_are_degraded(aws, monkeypatch):
    host = register_host()
    heartbeat(host["credential"])
    later = now() + timedelta(hours=2)
    monkeypatch.setattr(readiness, "now", lambda: later)
    comps, data = get()
    assert comps["hosts"]["status"] == "degraded"
    assert comps["orchestrator_api"]["status"] == "degraded"
    assert data["attention_required"] >= 2


def test_dead_letter_messages_degrade_queue_health(aws):
    aws["sqs"].send_message(QueueUrl=aws["github_dlq_url"], MessageBody="{}")
    comps, _ = get()
    assert comps["queues"]["status"] == "degraded" and "GitHub events" in comps["queues"]["detail"]


def test_queue_health_unverified_without_access(aws, monkeypatch):
    from botocore.exceptions import ClientError

    class Denied:
        def get_queue_attributes(self, **_kw):
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "GetQueueAttributes")

    monkeypatch.setattr(readiness, "_sqs", lambda: Denied())
    comps, _ = get()
    assert comps["queues"]["status"] == "unverified"


def test_remote_execution_and_emergency_stop(aws):
    status, body = dash(
        "PUT /v1/execution/settings", body={"remote_execution_enabled": True, "confirm": "ENABLE REMOTE EXECUTION"}
    )
    assert status == 200, body
    comps, _ = get()
    assert comps["remote_execution"]["status"] == "configured" and "approval" in comps["remote_execution"]["detail"]
    dash("POST /v1/execution/emergency-stop", body={"reason": "test"})
    comps, _ = get()
    assert comps["remote_execution"]["status"] == "degraded"


def test_rules_without_executions_are_unverified_and_failures_degrade(aws):
    from rules_helpers import account_id

    from execution.keys import RULEEXEC, orch_partition
    from shared import db

    rule = create_rule()
    comps, _ = get()
    assert comps["rules"]["status"] == "unverified"
    acct = account_id()
    db.platform_table().put_item(
        Item={
            "pk": orch_partition(acct),
            "sk": f"{RULEEXEC}{rule['rule_id']}#01JZZZZZZZZZZZZZZZZZZZZZZZ",
            "account_id": acct,
            "rule_id": rule["rule_id"],
            "at": iso(now()),
            "outcome": "failed",
        }
    )
    comps, _ = get()
    assert comps["rules"]["status"] == "degraded" and "1 failed" in comps["rules"]["detail"]
    assert get("user-b")[0]["rules"]["status"] == "not_configured"


def test_owner_qa_counts_cases_not_passed(aws):
    pid = create_project()
    a = create_case(pid, title="Owner check A", tags=["owner-qa"])
    b = create_case(pid, title="Owner check B", tags=["owner-qa"])
    create_case(pid, title="Unrelated", tags=["smoke"])
    comps, _ = get()
    assert comps["owner_qa"]["status"] == "unverified" and comps["owner_qa"]["not_passed"] == 2
    # the current release's owner QA checklist (docs center path of docs/qa/v0.7-owner-qa.md)
    assert comps["owner_qa"]["docs"] == "/docs/operations/owner-qa-v0.7"
    plan = create_plan(pid, [a["case_id"], b["case_id"]])
    run = create_run(pid, plan["plan_id"])
    finalize(pid, run["run_id"], a["case_id"], result="passed")
    comps, _ = get()
    assert comps["owner_qa"]["not_passed"] == 1 and comps["owner_qa"]["total"] == 2
    finalize(pid, run["run_id"], b["case_id"], result="failed", steps=[{"index": 1, "result": "failed"}])
    comps, _ = get()
    assert comps["owner_qa"]["status"] == "failed"
    assert get("user-b")[0]["owner_qa"]["status"] == "not_configured"


def test_a_broken_check_is_isolated(aws, monkeypatch):
    def boom(_ctx):
        raise RuntimeError("secret detail must not leak")

    monkeypatch.setattr(
        readiness,
        "CHECKS",
        (*readiness.CHECKS[:2], ("trello", "Trello integration", boom), *readiness.CHECKS[3:]),
    )
    comps, data = get()
    assert comps["trello"]["status"] == "unverified" and "secret" not in json.dumps(data)


@pytest.mark.parametrize(
    "module_status,observed,expected", [("healthy", False, "configured"), ("healthy", True, "healthy")]
)
def test_email_module_contract_never_healthy_without_observation(aws, monkeypatch, module_status, observed, expected):
    import types

    fake = types.SimpleNamespace(readiness=lambda _a: {"status": module_status, "observed": observed, "detail": "SES"})
    monkeypatch.setattr(readiness, "_optional", lambda name: fake if name == "notifications.email" else None)
    comps, _ = get()
    assert comps["email"]["status"] == expected
    assert comps["budgets"]["status"] == "unverified"  # optional budgets module absent in this fake


def test_budget_module_contract(aws, monkeypatch):
    import types

    fake = types.SimpleNamespace(get_account_settings=lambda _a: {"daily_limit_usd": "25", "monthly_limit_usd": None})
    monkeypatch.setattr(readiness, "_optional", lambda name: fake if name == "execution.budgets" else None)
    comps, _ = get()
    assert comps["budgets"]["status"] == "configured" and "estimates" in comps["budgets"]["detail"]


def test_github_configured_without_installation(aws, monkeypatch):
    from github import config as gh_config

    fake_config = type("C", (), {"configured": True, "invalid": ()})()
    monkeypatch.setattr(gh_config, "load_config", lambda force=False: fake_config)
    comps, _ = get()
    assert comps["github_app"]["status"] == "configured" and "not installed" in comps["github_app"]["detail"]


def test_email_reports_configured_when_ses_owner_config_is_set(aws, monkeypatch):
    """v0.5.1 SES email: a valid sender + identity ARN is 'configured' (never 'healthy' without an observation)."""
    monkeypatch.setenv("PML_EMAIL_SENDER", "Midnight Labs <alerts@example.com>")
    monkeypatch.setenv("PML_EMAIL_IDENTITY_ARN", "arn:aws:ses:us-west-1:123456789012:identity/example.com")
    comps, _ = get()
    assert comps["email"]["status"] == "configured"
    monkeypatch.setenv("PML_EMAIL_IDENTITY_ARN", "not-an-arn")
    comps, _ = get()
    assert comps["email"]["status"] == "not_configured"
