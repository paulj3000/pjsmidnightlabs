"""Optional email notifications through Amazon SES (moto SES; the identity is verified in tests only)."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from rules_helpers import account_id, create_project

from activity.service import list_audit, record_activity
from backend_helpers import dash
from notifications import email, email_adapter, email_worker
from notifications import store as ntf
from shared import db

SENDER = "notifications@example.com"
ARN = f"arn:aws:ses:us-west-1:123456789012:identity/{SENDER}"
OWNER = "owner@example.com"
VERIFIED = {"email": OWNER, "email_verified": "true"}


@pytest.fixture(autouse=True)
def _reset_adapter():
    email_adapter.set_adapter(None)
    yield
    email_adapter.set_adapter(None)


@pytest.fixture
def ses(aws, monkeypatch):
    """Owner-configured SES with a verified identity (moto). Never done outside tests."""
    monkeypatch.setenv("PML_EMAIL_SENDER", f"PJS Midnight Labs <{SENDER}>")
    monkeypatch.setenv("PML_EMAIL_IDENTITY_ARN", ARN)
    monkeypatch.setenv("PML_EMAIL_REGION", "us-west-1")
    monkeypatch.setenv("PML_APP_BASE_URL", "https://app.example.com")
    boto3.client("ses", region_name="us-west-1").verify_email_identity(EmailAddress=SENDER)
    return aws


def _sent() -> list[Any]:
    from moto.core import DEFAULT_ACCOUNT_ID
    from moto.ses.models import ses_backends

    return list(ses_backends[DEFAULT_ACCOUNT_ID]["us-west-1"].sent_messages)


def _put(body: dict[str, Any], sub: str = "user-a", claims: dict | None = VERIFIED):
    return dash("PUT /v1/notifications/email", sub, body=body, claim_overrides=claims)


def _enable(sub: str = "user-a", **extra: Any) -> dict[str, Any]:
    status, body = _put({"enabled": True, **extra}, sub)
    assert status == 200, body
    return body["data"]


def _queue(acct: str, prefix: str = email.QUEUE_PREFIX) -> list[dict[str, Any]]:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(email.partition(acct)) & Key("sk").begins_with(prefix)
    )
    return resp.get("Items", [])


def _history(sub: str = "user-a") -> list[dict[str, Any]]:
    status, body = dash("GET /v1/notifications/email/deliveries", sub)
    assert status == 200, body
    return body["data"]["items"]


# ---------------------------------------------------------------- not configured (default)


def test_email_is_not_configured_by_default(aws):
    acct = account_id()
    status, body = dash("GET /v1/notifications/email")
    assert status == 200
    data = body["data"]
    assert data["status"] == "not_configured" and data["configured"] is False and data["enabled"] is False
    assert data["sender"] is None and data["recipient"] is None
    assert {t["type"] for t in data["available_types"]} >= {"budget.threshold", "budget.exhausted", "host.offline"}
    status, body = _put({"enabled": True})
    assert status == 409 and body["error"]["code"] == "email_not_configured"
    assert _put({"enabled": False, "mode": "daily_summary"})[0] == 200  # preferences can still be saved
    ntf.notify(acct, "job.failed", "critical", "Job failed")
    assert _queue(acct) == []  # nothing is queued without SES
    assert email_worker.handler({}) == {"immediate": {"not_configured": 1}}
    assert dash("POST /v1/notifications/email/test")[0] == 409


def test_partial_owner_configuration_is_not_configured(aws, monkeypatch):
    monkeypatch.setenv("PML_EMAIL_SENDER", SENDER)  # identity ARN missing
    assert email.owner_config()["configured"] is False
    monkeypatch.setenv("PML_EMAIL_IDENTITY_ARN", "not-an-arn")
    assert email.owner_config()["configured"] is False


# ---------------------------------------------------------------- recipient


def test_recipient_is_the_verified_owner_address_never_client_supplied(ses):
    account_id()
    for key in ("recipient", "to", "email"):
        status, body = _put({"enabled": True, key: "attacker@example.net"})
        assert status == 422, body
    # No verified address in the token and none stored at sign-up -> refused.
    status, body = _put({"enabled": True}, claims={"email": OWNER, "email_verified": "false"})
    assert status == 409 and body["error"]["code"] == "recipient_not_verified"
    data = _enable()
    assert data["status"] == "enabled" and data["recipient"] == OWNER
    assert data["recipient_source"] == "cognito_verified_claim" and data["recipient_masked"] == "o***@example.com"
    actions = [e["action"] for e in list_audit(account_id(), 20, None)[0]]
    assert "notifications.email_updated" in actions


def test_recipient_from_confirmed_signup(ses):
    from backend_helpers import make_account

    make_account("user-c", email="signup@example.com")  # Cognito PostConfirmation stored it
    status, body = _put({"enabled": True}, sub="user-c", claims={})
    assert status == 200, body
    assert body["data"]["recipient"] == "signup@example.com" and body["data"]["recipient_source"] == "cognito_signup"


# ---------------------------------------------------------------- immediate delivery


def test_immediate_email_sent_through_ses_with_history(ses, caplog):
    acct = account_id()
    pid = create_project()
    _enable()
    caplog.set_level(logging.DEBUG)
    link = "/orchestrator/jobs/x"
    created = ntf.notify(acct, "job.failed", "critical", "Job failed: TASK-7", project_id=pid, link=link)
    assert created and len(_queue(acct)) == 1  # queued in the notification's transaction
    assert email_worker.handler({}) == {"immediate": {"sent": 1}}
    sent = _sent()
    assert len(sent) == 1
    assert sent[0].destinations["ToAddresses"] == [OWNER]
    assert sent[0].subject == "[PJS Midnight Labs] Job failed: TASK-7"
    assert "https://app.example.com/orchestrator/jobs/x" in sent[0].body
    assert _queue(acct) == []
    history = _history()
    assert [(h["status"], h["kind"], h["type"]) for h in history] == [("sent", "immediate", "job.failed")]
    assert history[0]["recipient_masked"] == "o***@example.com" and "recipient" not in history[0]
    assert history[0]["notification_id"] == created["notification_id"] and history[0]["message_id"]
    app_logs = " ".join(r.getMessage() + str(r.__dict__) for r in caplog.records if r.name.startswith("pml"))
    assert OWNER not in app_logs  # addresses are never logged by the application
    assert email_worker.handler({}) == {"immediate": {}}  # nothing left


def test_preferences_threshold_types_and_project_overrides(ses):
    acct = account_id()
    pid, quiet = create_project(), create_project(name="Quiet")
    _enable(min_severity="critical", types=["job.failed", "host.offline"])
    ntf.notify(acct, "job.failed", "warning", "below threshold")
    ntf.notify(acct, "task.blocked", "critical", "type not selected")
    ntf.notify(acct, "job.started", "critical", "not an email type")
    assert _queue(acct) == []
    path = {"projectId": quiet}
    status, body = dash("PUT /v1/notifications/email/projects/{projectId}", path_params=path, body={"enabled": False})
    assert status == 200 and body["data"]["projects"][quiet] == {"enabled": False}
    status, _ = dash(
        "PUT /v1/notifications/email/projects/{projectId}",
        path_params={"projectId": pid},
        body={"min_severity": "warning"},
    )
    assert status == 200
    ntf.notify(acct, "job.failed", "critical", "quiet project", project_id=quiet)
    assert _queue(acct) == []
    ntf.notify(acct, "job.failed", "warning", "project threshold lowered", project_id=pid)
    assert [q["title"] for q in _queue(acct)] == ["project threshold lowered"]
    # Foreign / malformed projects -> 404; bad values -> 422.
    other = create_project("user-b", name="B")
    assert dash("PUT /v1/notifications/email/projects/{projectId}", path_params={"projectId": other}, body={})[0] == 404
    assert dash("PUT /v1/notifications/email/projects/{projectId}", path_params=path, body={"mode": "x"})[0] == 422
    status, body = dash("DELETE /v1/notifications/email/projects/{projectId}", path_params=path)
    assert status == 200 and quiet not in body["data"]["projects"]


def test_duplicate_suppression_and_rate_limits(ses, monkeypatch):
    acct = account_id()
    _enable()
    ntf.notify(acct, "job.failed", "critical", "Same title")
    ntf.notify(acct, "job.failed", "critical", "Same title")
    assert email_worker.drain() == {"sent": 1, "suppressed": 1}
    monkeypatch.setenv("PML_EMAIL_HOURLY_LIMIT", "2")
    for i in range(2):
        ntf.notify(acct, "host.offline", "critical", f"Host {i} offline")
    assert email_worker.drain() == {"sent": 1, "suppressed": 1}
    reasons = [h.get("reason") for h in _history() if h["status"] == "suppressed"]
    assert sorted(reasons) == ["duplicate within 6 hours", "rate limit reached (hourly limit)"]
    assert len(_sent()) == 2


def test_disabled_after_queueing_is_skipped(ses):
    acct = account_id()
    _enable()
    ntf.notify(acct, "job.failed", "critical", "queued then disabled")
    _put({"enabled": False})
    assert email_worker.drain() == {"skipped": 1}
    assert _sent() == [] and _history()[0]["reason"] == "email is disabled"


class _FlakyAdapter:
    def __init__(self, errors: list[email_adapter.EmailSendError]) -> None:
        self.errors = errors
        self.calls = 0

    def send(self, **_kw: Any) -> str:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "msg-1"


def test_transient_errors_retry_and_permanent_errors_fail(ses, monkeypatch):
    acct = account_id()
    _enable()
    adapter = _FlakyAdapter([email_adapter.EmailSendError("Throttling", True)])
    email_adapter.set_adapter(adapter)
    ntf.notify(acct, "job.failed", "critical", "retry me")
    assert email_worker.drain() == {"retry": 1}
    assert len(_queue(acct)) == 1 and _history() == []
    assert email_worker.drain() == {}  # backoff: not due yet
    later = email_worker.now() + timedelta(minutes=5)
    monkeypatch.setattr(email_worker, "now", lambda: later)
    assert email_worker.drain() == {"sent": 1}

    email_adapter.set_adapter(_FlakyAdapter([email_adapter.EmailSendError("MessageRejected", False)]))
    ntf.notify(acct, "host.offline", "critical", "rejected")
    assert email_worker.drain() == {"failed": 1}
    failed = [h for h in _history() if h["status"] == "failed"]
    assert failed[0]["reason"] == "SES error MessageRejected" and _queue(acct) == []


def test_unverified_identity_is_reported_not_assumed(aws, monkeypatch):
    """Configured but the identity was never verified in SES: the send fails and is recorded, nothing else."""
    monkeypatch.setenv("PML_EMAIL_SENDER", SENDER)
    monkeypatch.setenv("PML_EMAIL_IDENTITY_ARN", ARN)
    monkeypatch.setenv("PML_EMAIL_REGION", "us-west-1")
    acct = account_id()
    _enable()
    ntf.notify(acct, "job.failed", "critical", "will be rejected")
    assert email_worker.drain() == {"failed": 1}
    assert _history()[0]["reason"] == "SES error MessageRejected"


def test_crash_after_send_started_is_not_resent(ses, monkeypatch):
    acct = account_id()
    _enable()
    ntf.notify(acct, "job.failed", "critical", "crashy")

    class Crash(BaseException):
        pass

    def crash(**_kw):
        raise Crash()

    email_adapter.set_adapter(type("A", (), {"send": staticmethod(crash)})())
    with pytest.raises(Crash):
        email_worker.drain()
    email_adapter.set_adapter(None)
    later = email_worker.now() + timedelta(seconds=email_worker.LEASE_SECONDS + 5)
    monkeypatch.setattr(email_worker, "now", lambda: later)
    assert email_worker.drain() == {"unknown": 1}
    assert _sent() == [] and _history()[0]["status"] == "unknown"


# ---------------------------------------------------------------- daily summary


def test_daily_summary(ses, monkeypatch):
    acct = account_id()
    _enable(mode="daily_summary")
    for i in range(3):
        ntf.notify(acct, "job.failed", "critical" if i else "warning", f"Job {i} failed", link="/orchestrator/jobs/j")
    assert len(_queue(acct, email.SUM_ITEM_PREFIX)) == 3 and _queue(acct) == []
    assert email_worker.handler({}) == {"immediate": {}}  # nothing immediate
    assert email_worker.handler({"mode": "daily_summary"}) == {"daily_summary": {}}  # today is not over yet
    tomorrow = email_worker.now() + timedelta(days=1)
    monkeypatch.setattr(email_worker, "now", lambda: tomorrow)
    assert email_worker.handler({"mode": "daily_summary"}) == {"daily_summary": {"sent": 1}}
    sent = _sent()
    assert len(sent) == 1 and "Daily notifications summary (3)" in sent[0].subject
    assert "Critical (2)" in sent[0].body and "Warning (1)" in sent[0].body
    history = _history()
    assert history[0]["kind"] == "daily_summary" and history[0]["count"] == 3
    assert _queue(acct, email.SUM_ITEM_PREFIX) == [] and _queue(acct, email.SUM_DAY_PREFIX) == []
    assert email_worker.handler({"mode": "daily_summary"}) == {"daily_summary": {}}  # never twice


# ---------------------------------------------------------------- routes, isolation, legacy preference


def test_test_email_and_isolation(ses):
    acct = account_id()
    _enable()
    status, body = dash("POST /v1/notifications/email/test")
    assert status == 202 and body["data"]["queued"] is True
    assert email_worker.drain() == {"sent": 1}
    assert _history()[0]["kind"] == "test"
    # Another account sees none of it and has its own (default) settings.
    _, other = dash("GET /v1/notifications/email", "user-b")
    assert other["data"]["enabled"] is False and other["data"]["recipient"] is None
    assert _history("user-b") == []
    assert len(_history()) == 1 and acct


def test_legacy_preferences_email_flag_points_to_email_settings(aws):
    account_id()
    status, body = dash("PUT /v1/notifications/preferences", body={"email": True})
    assert status == 422 and "/v1/notifications/email" in body["error"]["details"][0]["issue"]


# ---------------------------------------------------------------- derived notification types


def test_derived_notifications_from_activity(aws):
    acct = account_id()
    record_activity(
        acct,
        type="github.workflow_run.completed",
        title="CI #4 failure on main",
        url="https://github.test/acme/web/actions/runs/4",
        details={"conclusion": "failure", "branch": "main"},
    )
    record_activity(acct, type="github.workflow_run.completed", title="CI #5", details={"conclusion": "success"})
    record_activity(acct, type="agent.status_changed", title="bot is now failed", details={"to": "failed"})
    record_activity(acct, type="trello.sync.conflict", title="Sync conflict on TASK-1")
    record_activity(acct, type="qa.defect_created", title="Defect D-1", details={"severity": "critical"})
    record_activity(acct, type="agent.status_changed", title="caused by rule", details={"to": "failed"}, origin="rule")
    from rules_helpers import inbox, stored

    types = sorted(n["type"] for n in stored(inbox()))
    assert types == ["agent.failed", "defect.critical", "github.check_failed", "sync.failed"]


def test_idempotency_key_returns_the_same_notification(aws):
    acct = account_id()
    first = ntf.notify(acct, "rule.failed", "warning", "Rule failed", idempotency_key="k1")
    again = ntf.notify(acct, "rule.failed", "warning", "Rule failed", idempotency_key="k1")
    assert first and again and first["notification_id"] == again["notification_id"]
    from rules_helpers import inbox, stored

    assert len(stored(inbox())) == 1


def test_budget_types_are_accepted(aws):
    acct = account_id()
    assert ntf.notify(acct, "budget.threshold", "warning", "80% of the monthly budget used")
    assert ntf.notify(acct, "budget.exhausted", "critical", "Monthly budget exhausted")
