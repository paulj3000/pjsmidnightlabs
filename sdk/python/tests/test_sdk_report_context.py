"""SDK 2.1 structured report context, plus backward compatibility in both directions."""

import json
import time

import pjsmidnightlabs
from pjsmidnightlabs import ReportContext, Reporter
from pjsmidnightlabs.context import downgrade_payload, is_unknown_context_rejection

KEY = "pml_live_abcdefghij0123456789_" + "K" * 43
ID26 = "0" * 26


def fast(server, **kw):
    kw.setdefault("backoff_base", 0.001)
    kw.setdefault("backoff_max", 0.01)
    return Reporter(api_url=server.url, api_key=KEY, **kw)


def old_server_rejection(*extra_unknown):
    """What a pre-0.5.1 server answers for an unknown top-level ``context`` field."""
    field = ",".join(sorted(("context", *extra_unknown)))
    return (
        422,
        {
            "success": False,
            "error": {
                "code": "validation_error",
                "message": "The request failed validation.",
                "details": [{"field": field, "issue": "unknown field; place custom values inside 'data'"}],
            },
        },
        {},
    )


def test_version_bumped():
    assert pjsmidnightlabs.__version__ == "2.1.0"


def test_old_calls_are_byte_compatible(server):
    """The exact SDK 2.0 bodies: no ``context`` key appears unless the caller asks for structured context."""
    r = fast(server)
    r.report("LAI-15", "Agent started")
    r.report("LAI-15", "Done", {"k": 1}, status="released")
    r.report("Web-1", "m", context={"assignment": "WEB-12", "git": {"branch": "main"}})
    r.heartbeat("Web-1", status="working", context={"session_id": "s-1"})
    bodies = [q["body"] for q in server.requests]
    assert bodies == [
        {"agent": "LAI-15", "message": "Agent started"},
        {"agent": "LAI-15", "message": "Done", "status": "released", "data": {"k": 1}},
        {"agent": "Web-1", "message": "m", "assignment": "WEB-12", "git": {"branch": "main"}},
        {"agent": "Web-1", "event": "heartbeat", "status": "working", "session_id": "s-1"},
    ]


def test_report_context_object_is_sent_in_context(server):
    ctx = ReportContext(
        host_id=f"hst_{ID26}",
        job_id=f"job_{ID26}",
        attempt=2,
        repository="demo-org/web",
        provider="claude",
        duration_seconds=81.5,
        resource_usage={"cpu_seconds": 3.5},
        provider_costs={"cost_usd": 0.42, "input_tokens": 1200},
    )
    assert fast(server).report("Builder", "Opened PR", status="reviewing", context=ctx)
    body = server.requests[0]["body"]
    assert body["context"] == {
        "host_id": f"hst_{ID26}",
        "job_id": f"job_{ID26}",
        "attempt": 2,
        "repository": "demo-org/web",
        "provider": "claude",
        "duration_seconds": 81.5,
        "resource_usage": {"cpu_seconds": 3.5},
        "provider_costs": {"cost_usd": 0.42, "input_tokens": 1200},
    }
    assert "repository" not in body and "git" not in body


def test_dict_context_mixes_v02_and_structured_keys(server):
    ctx = {"assignment": "WEB-12", "job_id": f"job_{ID26}", "attempt": 1, "host_id": None}
    assert fast(server).heartbeat("Web-1", context=ctx)
    body = server.requests[0]["body"]
    assert body["assignment"] == "WEB-12" and body["context"] == {"job_id": f"job_{ID26}", "attempt": 1}


def test_invalid_structured_context_is_permanent_and_local(server):
    r = fast(server)
    for ctx in (
        {"tenant": "x"},
        ReportContext(attempt=0),
        ReportContext(duration_seconds=-1),
        ReportContext(resource_usage={"secret": 1}),
        ReportContext(provider_costs={"cost_usd": "lots"}),
        ReportContext(job_id=""),
    ):
        result = r.report("A", "m", context=ctx)
        assert not result.ok and result.permanent, ctx
    assert server.requests == []


def test_old_server_rejection_resends_without_context(server):
    server.responses.append(old_server_rejection())
    ctx = ReportContext(job_id=f"job_{ID26}", project_id=f"prj_{ID26}", repository="demo-org/web", model="m-1")
    result = fast(server).report("Builder", "m", context=ctx)
    assert result.ok and len(server.requests) == 2
    first, second = server.requests[0], server.requests[1]
    assert "context" in first["body"] and "context" not in second["body"]
    assert second["body"] == {
        "agent": "Builder",
        "message": "m",
        "project_id": f"prj_{ID26}",
        "git": {"repository": "demo-org/web"},
        "ai": {"model": "m-1"},
    }
    # Same idempotency key, so a retry can never duplicate the report.
    assert first["headers"]["idempotency-key"] == second["headers"]["idempotency-key"]


def test_other_validation_errors_do_not_trigger_the_fallback(server):
    server.responses.append(
        (422, {"error": {"code": "validation_error", "details": [{"field": "context.job_id", "issue": "x"}]}}, {})
    )
    result = fast(server).report("A", "m", context=ReportContext(job_id="job_bad"))
    assert not result.ok and result.permanent and len(server.requests) == 1


def test_old_server_responses_without_optional_fields_still_parse(server):
    server.default = (202, {"message_id": "01OLD"}, {})
    result = fast(server).report("A", "m", context=ReportContext(attempt=1))
    assert result.ok and result.message_id == "01OLD"


def test_outbox_replay_also_downgrades(server, tmp_path):
    server.responses.append((503, {}, {}))
    r = fast(server, outbox_path=str(tmp_path / "o.sqlite3"))
    assert r.report("A", "m", context=ReportContext(attempt=1)).queued
    server.responses.append(old_server_rejection())
    time.sleep(0.05)  # backoff_max is 10 ms
    assert r.flush_outbox() == 1
    assert "context" not in server.requests[-1]["body"]
    r.close()


def test_helpers():
    assert downgrade_payload({"agent": "a", "git": {"branch": "x"}, "context": {"branch": "y"}}) == {
        "agent": "a",
        "git": {"branch": "x"},
    }
    assert not is_unknown_context_rejection(400, "validation_error", [{"field": "context", "issue": "unknown field"}])
    assert not is_unknown_context_rejection(422, "validation_error", [])
    assert is_unknown_context_rejection(422, "validation_error", [{"field": "context", "issue": "unknown field; x"}])
    assert json.dumps(ReportContext().to_dict()) == "{}"
