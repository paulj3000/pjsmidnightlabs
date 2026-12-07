import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pjsmidnightlabs import QASession, Reporter, TestResult, github_env
from pjsmidnightlabs.outbox import Outbox

KEY = "pml_live_abcdefghij0123456789_" + "K" * 43
ACCEPTED = (202, {"success": True, "report_id": "aqr_01testreport0000000000000", "status": "queued"}, {})


class FakeApi:
    """Records every request by path; responses are programmable per path."""

    def __init__(self):
        self.requests = []
        self.responses = {}  # path -> list of (status, body, headers)
        self.lock = threading.Lock()

    def respond(self, path):
        with self.lock:
            queue = self.responses.get(path)
            if queue:
                return queue.pop(0) if len(queue) > 1 else queue[0]
        if path.endswith("/uploads"):
            return (
                201,
                {
                    "success": True,
                    "upload_id": "upl_01testupload0000000000000",
                    "upload": {"url": self.base + "/s3", "fields": {"key": "acct/a/x", "policy": "p"}},
                },
                {},
            )
        if path == "/s3":
            return 204, None, {}
        return ACCEPTED


@pytest.fixture
def api():
    fake = FakeApi()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            ctype = self.headers.get("Content-Type", "")
            body = json.loads(raw) if ctype.startswith("application/json") else raw
            with fake.lock:
                fake.requests.append(
                    {"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}
                )
            status, payload, headers = fake.respond(self.path)
            data = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if payload is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    fake.base = f"http://127.0.0.1:{httpd.server_address[1]}"
    fake.url = fake.base + "/v1/report"
    yield fake
    httpd.shutdown()


def reporter(api, **kw):
    kw.setdefault("backoff_base", 0.001)
    kw.setdefault("backoff_max", 0.01)
    return Reporter(api_url=api.url, api_key=KEY, **kw)


def test_qa_url_derived_and_overridable(api, monkeypatch):
    assert reporter(api).qa_api_url == api.base + "/v1/qa/reports"
    assert reporter(api, qa_api_url="https://x.example/v1/qa/reports").qa_api_url == "https://x.example/v1/qa/reports"
    monkeypatch.setenv("PML_QA_API_URL", "https://env.example/v1/qa/reports")
    assert reporter(api).qa_api_url == "https://env.example/v1/qa/reports"


def test_qa_report_json(api):
    result = reporter(api).qa_report(
        "unit",
        [TestResult("test_a", "passed", duration_ms=12), {"name": "test_b", "status": "fail", "message": "boom"}],
        project_id="prj_x",
        branch="main",
        commit_sha="abc1234",
        environment="staging",
        framework="pytest",
        totals={"total": 2, "passed": 1, "failed": 1},
        metadata={"runner": "linux"},
    )
    assert result.ok and result.message_id == "aqr_01testreport0000000000000"
    assert result.extra["report_id"] == "aqr_01testreport0000000000000"
    [req] = api.requests
    assert req["path"] == "/v1/qa/reports"
    assert req["headers"]["x-api-key"] == KEY and req["headers"]["idempotency-key"]
    body = req["body"]
    assert body["suite"] == "unit" and body["schema_version"] == "1" and body["branch"] == "main"
    assert body["results"] == [
        {"name": "test_a", "status": "passed", "duration_ms": 12},
        {"name": "test_b", "status": "failed", "message": "boom"},
    ]


def test_local_validation_is_permanent(api):
    r = reporter(api)
    assert r.qa_report("", []).permanent
    assert r.qa_report("unit", [TestResult("a", "green")]).permanent
    assert r.qa_report("unit", [], account_id="acct_x").permanent
    assert api.requests == []


def test_retries_with_same_idempotency_key(api):
    api.responses["/v1/qa/reports"] = [(503, {}, {}), (429, {}, {"Retry-After": "0"}), ACCEPTED]
    result = reporter(api, max_retries=3).qa_report("unit", [TestResult("a", "passed")])
    assert result.ok and result.attempts == 3
    assert len({r["headers"]["idempotency-key"] for r in api.requests}) == 1


def test_permanent_error_not_retried(api):
    api.responses["/v1/qa/reports"] = [(422, {"error": {"code": "validation_error"}}, {})]
    result = reporter(api, max_retries=5).qa_report("unit", [TestResult("a", "passed")])
    assert not result.ok and result.permanent and result.error == "validation_error"
    assert len(api.requests) == 1


def test_github_env(api, monkeypatch):
    env = {
        "GITHUB_SHA": "a" * 40,
        "GITHUB_REF_NAME": "main",
        "GITHUB_RUN_ID": "123",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "demo-org/web",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
    assert github_env()["build_url"] == "https://github.com/demo-org/web/actions/runs/123"
    reporter(api).qa_report(
        "unit", [TestResult("a", "passed")], from_github_env=True, branch="override", workflow={"conclusion": "success"}
    )
    body = api.requests[0]["body"]
    assert body["commit_sha"] == "a" * 40 and body["branch"] == "override" and body["repository"] == "demo-org/web"
    assert body["workflow"] == {
        "run_id": "123",
        "run_url": "https://github.com/demo-org/web/actions/runs/123",
        "conclusion": "success",
    }


def test_suite_failure(api):
    assert reporter(api).report_suite_failure("e2e", "browser did not start")
    body = api.requests[0]["body"]
    assert body["results"] == [{"name": "suite setup", "status": "error", "message": "browser did not start"}]


def test_session_accumulates_and_reports_exceptions(api):
    r = reporter(api)
    with pytest.raises(RuntimeError), r.qa_session("integration", branch="dev") as session:
        assert isinstance(session, QASession)
        session.add("test_a", "passed")
        session.add("test_b", "failed", suite="api", message="nope")
        raise RuntimeError("crashed")
    body = api.requests[0]["body"]
    names = {s["name"]: [x["status"] for x in s["results"]] for s in body["suites"]}
    assert names == {"integration": ["passed", "error"], "api": ["failed"]}
    assert body["branch"] == "dev" and "duration_ms" in body and session.result.ok


def test_junit_inline(api, tmp_path):
    path = tmp_path / "junit.xml"
    path.write_text('<testsuite name="s"><testcase name="t"/></testsuite>')
    assert reporter(api).qa_report_junit(str(path), suite="unit", framework="pytest")
    body = api.requests[0]["body"]
    assert body["format"] == "junit" and body["junit_xml"].startswith("<testsuite") and body["framework"] == "pytest"


def test_junit_large_uses_upload_flow(api):
    xml = "<testsuite>" + '<testcase name="t"/>' * 20000 + "</testsuite>"
    result = reporter(api).qa_report_junit(xml, suite="unit", project_id="prj_x")
    assert result.ok
    paths = [r["path"] for r in api.requests]
    assert paths == ["/v1/qa/reports/uploads", "/s3", "/v1/qa/reports"]
    upload_req, s3_req, report_req = api.requests
    assert upload_req["body"] == {"project_id": "prj_x", "format": "junit"}
    assert "x-api-key" not in s3_req["headers"]  # the key never goes to storage
    assert b'name="key"' in s3_req["body"] and xml.encode() in s3_req["body"]
    assert report_req["body"]["upload_id"] == "upl_01testupload0000000000000"
    assert "junit_xml" not in report_req["body"]


def test_junit_missing_file_is_permanent(api):
    assert reporter(api).qa_report_junit("/nonexistent/junit.xml", suite="unit").permanent
    assert api.requests == []


def test_outbox_replays_qa_reports_to_qa_endpoint(api, tmp_path):
    path = str(tmp_path / "outbox.sqlite3")
    api.responses["/v1/qa/reports"] = [(503, {}, {})]
    r = reporter(api, outbox_path=path)
    assert r.qa_report("unit", [TestResult("a", "passed")]).queued
    assert r.report("agent", "hello").queued
    r.close()
    api.responses["/v1/qa/reports"] = [ACCEPTED]
    r2 = reporter(api, outbox_path=path)
    r2.outbox._conn.execute("UPDATE outbox SET next_attempt_at = 0")
    assert r2.flush_outbox() >= 1
    r2.close()
    qa_keys = {x["headers"]["idempotency-key"] for x in api.requests if x["path"] == "/v1/qa/reports"}
    assert len(qa_keys) == 1
    assert any(x["path"] == "/v1/report" for x in api.requests)


def test_outbox_migrates_old_schema(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.sqlite3")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, idempotency_key TEXT NOT NULL UNIQUE, "
        "body TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL, "
        "created_at REAL NOT NULL, last_error TEXT)"
    )
    conn.execute("INSERT INTO outbox (idempotency_key, body, next_attempt_at, created_at) VALUES ('k', '{}', 0, 0)")
    conn.commit()
    conn.close()
    box = Outbox(path)
    [item] = box.due()
    assert item.endpoint is None and item.idempotency_key == "k"
    box.close()


def test_background_qa_report(api):
    r = reporter(api, background=True)
    assert r.qa_report("unit", [TestResult("a", "passed")]).queued
    assert r.flush(5)
    r.close()
    assert api.requests[0]["path"] == "/v1/qa/reports"


def test_api_key_never_logged(api, caplog):
    api.responses["/v1/qa/reports"] = [(401, {"error": {"code": "invalid_api_key"}}, {})]
    with caplog.at_level(logging.DEBUG, logger="pjsmidnightlabs"):
        reporter(api).qa_report("unit", [TestResult("a", "passed")])
    assert KEY not in caplog.text


def test_disabled_and_insecure_qa_url(api, monkeypatch):
    assert not reporter(api, qa_api_url="http://example.com/v1/qa/reports").qa_report("u", []).ok
    monkeypatch.setenv("PML_DISABLED", "1")
    assert not reporter(api).qa_report("u", []).ok
    assert api.requests == []
