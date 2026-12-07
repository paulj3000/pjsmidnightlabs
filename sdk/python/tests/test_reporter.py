import logging
from datetime import datetime

import pytest

import pjsmidnightlabs
from pjsmidnightlabs import Reporter

KEY = "pml_live_abcdefghij0123456789_" + "K" * 43


def fast(server, **kw):
    kw.setdefault("backoff_base", 0.001)
    kw.setdefault("backoff_max", 0.01)
    return Reporter(api_url=server.url, api_key=KEY, **kw)


def test_minimal_report(server):
    result = fast(server).report("LAI-15", "Agent started")
    assert result.ok and result.message_id == "01TESTMESSAGEID00000000000" and result.status_code == 202
    req = server.requests[0]
    assert req["body"] == {"agent": "LAI-15", "message": "Agent started"}
    assert req["headers"]["x-api-key"] == KEY
    assert req["headers"]["content-type"] == "application/json"
    assert req["headers"]["idempotency-key"]


def test_report_with_data(server):
    data = {"project": "Learning Adventure Island", "ticket": "LAI-JMP-06", "status": "released", "steps": 107}
    assert fast(server).report("LAI-15", "Development completed", data)
    assert server.requests[0]["body"]["data"] == data


def test_report_with_top_level_status(server):
    assert fast(server).report("LAI-15", "Agent started", {"key": "value"}, status="running")
    assert server.requests[0]["body"] == {
        "agent": "LAI-15",
        "message": "Agent started",
        "status": "running",
        "data": {"key": "value"},
    }


def test_status_without_data(server):
    assert fast(server).report("LAI-15", "Idle", status="idle")
    assert server.requests[0]["body"] == {"agent": "LAI-15", "message": "Idle", "status": "idle"}


def test_report_with_context(server):
    git = {"repository": "demo-org/web", "branch": "feature/login", "pull_request": 1}
    assert fast(server).report(
        "Web-1", "Implementing login", status="working", context={"assignment": "WEB-12", "git": git, "host": None}
    )
    assert server.requests[0]["body"] == {
        "agent": "Web-1",
        "message": "Implementing login",
        "status": "working",
        "assignment": "WEB-12",
        "git": git,
    }


def test_unknown_context_field_is_permanent(server):
    result = fast(server).report("Web-1", "m", context={"account_id": "acct_x"})
    assert not result.ok and result.permanent and "account_id" in (result.error or "")
    assert server.requests == []


def test_heartbeat(server):
    assert fast(server).heartbeat("Web-1", status="working", context={"session_id": "s-1"})
    assert server.requests[0]["body"] == {
        "agent": "Web-1",
        "event": "heartbeat",
        "status": "working",
        "session_id": "s-1",
    }


def test_invalid_status_is_permanent(server):
    r = fast(server)
    assert r.report("a", "m", status="").permanent
    assert r.report("a", "m", status="s" * 65).permanent
    assert r.report("a", "m", status=5).permanent  # type: ignore[arg-type]
    assert not server.requests


def test_env_configuration(server, monkeypatch):
    monkeypatch.setenv("PML_API_URL", server.url)
    monkeypatch.setenv("PML_API_KEY", KEY)
    assert Reporter().report("a", "b").ok


def test_module_level_report(server, monkeypatch):
    monkeypatch.setenv("PML_API_URL", server.url)
    monkeypatch.setenv("PML_API_KEY", KEY)
    monkeypatch.setattr(pjsmidnightlabs.reporter, "_default", None)
    assert pjsmidnightlabs.report("a", "b").ok
    assert pjsmidnightlabs.report("a", "b", status="done").ok
    assert server.requests[-1]["body"]["status"] == "done"


def test_retries_transient_errors_with_same_idempotency_key(server):
    server.responses = [(503, {"success": False}, {}), (429, {}, {"Retry-After": "0"}), server.default]
    result = fast(server, max_retries=3).report("a", "b")
    assert result.ok and result.attempts == 3
    keys = {r["headers"]["idempotency-key"] for r in server.requests}
    assert len(server.requests) == 3 and len(keys) == 1


def test_gives_up_after_max_retries(server):
    server.default = (500, {"success": False}, {})
    result = fast(server, max_retries=2).report("a", "b")
    assert not result.ok and result.attempts == 3 and not result.permanent


@pytest.mark.parametrize(
    "status,code", [(401, "invalid_api_key"), (422, "validation_error"), (413, "payload_too_large")]
)
def test_does_not_retry_permanent_errors(server, status, code):
    server.default = (status, {"success": False, "error": {"code": code}}, {})
    result = fast(server, max_retries=5).report("a", "b")
    assert not result.ok and result.permanent and result.error == code
    assert len(server.requests) == 1


def test_network_failure_never_raises():
    reporter = Reporter(
        api_url="http://127.0.0.1:9/v1/report", api_key=KEY, max_retries=1, backoff_base=0.001, timeout=0.5
    )
    result = reporter.report("a", "b")
    assert not result.ok and "network error" in result.error


def test_raise_errors_option(server):
    server.default = (401, {"error": {"code": "invalid_api_key"}}, {})
    with pytest.raises(RuntimeError):
        fast(server, raise_errors=True).report("a", "b")


def test_local_validation(server):
    r = fast(server)
    assert r.report("", "m").permanent
    assert r.report("a" * 129, "m").permanent
    assert r.report("a", "").permanent
    assert r.report("a", "m", ["not", "a", "dict"]).permanent  # type: ignore[arg-type]
    assert r.report("a", "m", {"blob": "x" * 40000}).permanent
    assert server.requests == []


def test_non_json_values_are_stringified(server):
    assert fast(server).report("a", "m", {"when": datetime(2026, 1, 1), "nan": float("nan")}).ok
    assert server.requests[0]["body"]["data"]["when"].startswith("2026-01-01")


def test_long_message_truncated(server):
    assert fast(server).report("a", "x" * 9000).ok
    assert len(server.requests[0]["body"]["message"]) == 8192


def test_misconfiguration_is_safe(monkeypatch):
    monkeypatch.delenv("PML_API_URL", raising=False)
    monkeypatch.delenv("PML_API_KEY", raising=False)
    result = Reporter().report("a", "b")
    assert not result.ok and "not set" in result.error
    assert not Reporter(api_url="http://example.com/v1/report", api_key=KEY).report("a", "b").ok


def test_disabled(server, monkeypatch):
    monkeypatch.setenv("PML_DISABLED", "1")
    assert not Reporter(api_url=server.url, api_key=KEY).report("a", "b").ok
    assert server.requests == []


def test_api_key_never_in_repr_or_logs(server, caplog):
    server.default = (401, {"error": {"code": "invalid_api_key"}}, {})
    reporter = fast(server)
    with caplog.at_level(logging.DEBUG, logger="pjsmidnightlabs"):
        reporter.report("a", "b")
    assert KEY not in repr(reporter)
    assert KEY not in caplog.text


def test_background_publishing(server):
    reporter = fast(server, background=True)
    results = [reporter.report("agent", f"m{i}") for i in range(5)]
    assert all(r.queued for r in results)
    assert reporter.flush(5)
    reporter.close()
    assert sorted(r["body"]["message"] for r in server.requests) == [f"m{i}" for i in range(5)]


def test_outbox_persists_until_delivered(server, tmp_path):
    path = str(tmp_path / "outbox.sqlite3")
    server.default = (503, {}, {})
    reporter = fast(server, outbox_path=path)
    result = reporter.report("agent", "survives outage")
    assert result.queued
    assert reporter.outbox.pending_count() == 1
    reporter.close()

    # A new process later delivers it with the same idempotency key.
    server.default = (202, {"success": True, "message_id": "X"}, {})
    reporter2 = fast(server, outbox_path=path)
    reporter2.outbox._conn.execute("UPDATE outbox SET next_attempt_at = 0")
    assert reporter2.flush_outbox() == 1
    assert reporter2.outbox.pending_count() == 0
    keys = {r["headers"]["idempotency-key"] for r in server.requests}
    assert len(keys) == 1
    reporter2.close()


def test_outbox_dead_letters_permanent_failures(server, tmp_path):
    server.default = (401, {"error": {"code": "invalid_api_key"}}, {})
    reporter = fast(server, outbox_path=str(tmp_path / "o.sqlite3"))
    reporter.report("a", "b")
    assert reporter.outbox.pending_count() == 0
    assert reporter.outbox.dead_letter_count() == 1
    reporter.close()


def test_background_outbox(server, tmp_path):
    reporter = fast(server, background=True, outbox_path=str(tmp_path / "bg.sqlite3"))
    for i in range(3):
        assert reporter.report("a", str(i)).queued
    assert reporter.flush(5)
    reporter.close()
    assert len(server.requests) == 3


def test_context_manager(server):
    with fast(server, background=True) as reporter:
        reporter.report("a", "b")
    assert len(server.requests) == 1
