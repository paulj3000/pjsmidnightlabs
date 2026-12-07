"""Automated test reporting for the Pjs Midnight Labs QA Manager.

    from pjsmidnightlabs import Reporter, TestResult

    reporter = Reporter()  # PML_API_URL / PML_API_KEY
    reporter.qa_report(
        "unit",
        [TestResult("test_login", "passed", duration_ms=12), TestResult("test_logout", "failed", message="boom")],
        from_github_env=True,
    )
    reporter.qa_report_junit("reports/junit.xml", suite="unit", from_github_env=True)

Conventions are those of ``Reporter.report``: nothing raises into your code
(unless ``raise_errors=True``), transient failures are retried with backoff,
every report carries one ``Idempotency-Key`` reused across retries, and inline
reports go through the outbox / background worker when those are enabled.

The CI workflow conclusion you send (``workflow={"conclusion": ...}``) is stored
for reference only: the test outcome is always computed from the test results.

Large JUnit files (over the inline limit) use the upload flow: the SDK asks for a
pre-signed upload, uploads the file directly to storage and then submits the
report referencing it. That flow is synchronous and is not stored in the outbox.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:  # pragma: no cover
    from .reporter import Reporter, ReportResult

logger = logging.getLogger("pjsmidnightlabs")

STATUSES = ("passed", "failed", "skipped", "error")
INLINE_MAX_BYTES = 200 * 1024
UPLOAD_MAX_BYTES = 20 * 1024 * 1024
MAX_MESSAGE = 4000
REPORT_FIELDS = (
    "project_id",
    "repository",
    "branch",
    "commit_sha",
    "build_id",
    "build_url",
    "environment",
    "framework",
    "started_at",
    "duration_ms",
    "workflow",
    "totals",
    "artifacts",
    "metadata",
)
_STATUS_ALIASES = {"pass": "passed", "ok": "passed", "fail": "failed", "skip": "skipped", "errored": "error"}


@dataclass
class TestResult:
    """One automated test result. ``status`` is passed, failed, skipped or error."""

    __test__ = False  # not a pytest test class

    name: str
    status: str
    classname: str | None = None
    file: str | None = None
    duration_ms: int | None = None
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        status = _STATUS_ALIASES.get(str(self.status).lower(), str(self.status).lower())
        out: dict[str, Any] = {"name": str(self.name), "status": status}
        if self.classname:
            out["classname"] = str(self.classname)
        if self.file:
            out["file"] = str(self.file)
        if self.duration_ms is not None:
            out["duration_ms"] = max(0, int(self.duration_ms))
        if self.message:
            msg = str(self.message)
            out["message"] = msg if len(msg) <= MAX_MESSAGE else msg[: MAX_MESSAGE - 1] + "…"
        return out


def github_env(environ: dict[str, str] | None = None) -> dict[str, Any]:
    """Commit/build association from GitHub Actions variables (empty outside GitHub Actions)."""
    env = os.environ if environ is None else environ
    out: dict[str, Any] = {}
    if env.get("GITHUB_SHA"):
        out["commit_sha"] = env["GITHUB_SHA"]
    branch = env.get("GITHUB_HEAD_REF") or env.get("GITHUB_REF_NAME")
    if branch:
        out["branch"] = branch
    repo = env.get("GITHUB_REPOSITORY")
    if repo:
        out["repository"] = repo
    run_id = env.get("GITHUB_RUN_ID")
    if run_id:
        out["build_id"] = run_id
        workflow: dict[str, Any] = {"run_id": run_id}
        server = (env.get("GITHUB_SERVER_URL") or "https://github.com").rstrip("/")
        if repo and server.startswith("https://"):
            url = f"{server}/{repo}/actions/runs/{run_id}"
            out["build_url"] = url
            workflow["run_url"] = url
        out["workflow"] = workflow
    return out


def _normalize_results(results: Any) -> list[dict[str, Any]]:
    out = []
    for r in results or []:
        if isinstance(r, TestResult):
            out.append(r.to_dict())
        elif isinstance(r, dict):
            keys = ("name", "status", "classname", "file", "duration_ms", "message")
            out.append(TestResult(**{k: r.get(k) for k in keys}).to_dict())
        else:
            raise ValueError("results must be TestResult objects or dicts")
    for idx, r in enumerate(out):
        if not r["name"].strip():
            raise ValueError(f"results[{idx}].name must be non-empty")
        if r["status"] not in STATUSES:
            raise ValueError(f"results[{idx}].status must be one of {', '.join(STATUSES)}")
    return out


def build_payload(
    suite: str,
    *,
    results: Any = None,
    suites: list[dict[str, Any]] | None = None,
    from_github_env: bool = False,
    **fields: Any,
) -> dict[str, Any]:
    """Build the JSON body for ``POST /v1/qa/reports``. Raises ``ValueError`` for local mistakes."""
    if not isinstance(suite, str) or not suite.strip():
        raise ValueError("suite must be a non-empty string")
    unknown = sorted(set(fields) - set(REPORT_FIELDS))
    if unknown:
        raise ValueError(f"unknown report fields: {', '.join(unknown)}")
    payload: dict[str, Any] = {"schema_version": "1", "suite": suite.strip()[:200]}
    if from_github_env:
        payload.update(github_env())
        if "workflow" in fields and "workflow" in payload and isinstance(fields["workflow"], dict):
            fields = {**fields, "workflow": {**payload["workflow"], **fields["workflow"]}}
    payload.update({k: v for k, v in fields.items() if v is not None})
    if suites is not None:
        payload["suites"] = [
            {
                **{k: v for k, v in s.items() if k in ("name", "duration_ms")},
                "results": _normalize_results(s.get("results")),
            }
            for s in suites
        ]
    elif results is not None:
        payload["results"] = _normalize_results(results)
    return payload


def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, default=str)


def _local_failure(reporter: Reporter, error: str) -> ReportResult:
    from .reporter import ReportResult

    logger.warning("Pjs Midnight Labs QA report rejected locally: %s", error)
    return reporter._fail(ReportResult(ok=False, error=error, permanent=True))


def _precheck(reporter: Reporter) -> ReportResult | None:
    from .reporter import ReportResult

    if not reporter.enabled:
        return ReportResult(ok=False, error="reporting disabled")
    if reporter._config_error:
        return reporter._fail(ReportResult(ok=False, error=reporter._config_error, permanent=True))
    parts = urlsplit(reporter.qa_api_url)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        return reporter._fail(ReportResult(ok=False, error="qa_api_url must use https://", permanent=True))
    return None


def qa_report(
    reporter: Reporter,
    suite: str,
    results: Any = None,
    *,
    suites: list[dict[str, Any]] | None = None,
    from_github_env: bool = False,
    idempotency_key: str | None = None,
    **fields: Any,
) -> ReportResult:
    """Send a JSON QA report. ``fields``: project_id, repository, branch, commit_sha, build_id, build_url,
    environment, framework, started_at, duration_ms, workflow, totals, artifacts, metadata."""
    try:
        blocked = _precheck(reporter)
        if blocked is not None:
            return blocked
        try:
            payload = build_payload(suite, results=results, suites=suites, from_github_env=from_github_env, **fields)
            body = _dumps(payload)
        except (ValueError, TypeError) as exc:
            return _local_failure(reporter, str(exc))
        if len(body.encode("utf-8")) > INLINE_MAX_BYTES:
            return _local_failure(
                reporter, f"report exceeds {INLINE_MAX_BYTES} bytes; send it as JUnit with qa_report_junit()"
            )
        return reporter._deliver(body, idempotency_key or str(uuid.uuid4()), reporter.qa_api_url)
    except Exception as exc:  # pragma: no cover - last-resort safety net
        logger.warning("Pjs Midnight Labs QA report failed unexpectedly: %s", type(exc).__name__)
        if reporter.raise_errors:
            raise
        from .reporter import ReportResult

        return ReportResult(ok=False, error="unexpected error")


def report_suite_failure(reporter: Reporter, suite: str, message: str, **kwargs: Any) -> ReportResult:
    """A suite that could not run at all (setup crash, compile error): one ``error`` result."""
    name = kwargs.pop("name", "suite setup")
    return qa_report(reporter, suite, [TestResult(name=name, status="error", message=message)], **kwargs)


def _read_xml(path_or_xml: Any) -> str:
    if isinstance(path_or_xml, bytes):
        return path_or_xml.decode("utf-8-sig")
    text = str(path_or_xml)
    if text.lstrip().startswith("<"):
        return text
    with open(os.path.expanduser(text), "rb") as fh:
        data = fh.read(UPLOAD_MAX_BYTES + 1)
    if len(data) > UPLOAD_MAX_BYTES:
        raise ValueError(f"JUnit file exceeds {UPLOAD_MAX_BYTES} bytes")
    return data.decode("utf-8-sig")


def qa_report_junit(
    reporter: Reporter,
    path_or_xml: Any,
    suite: str,
    *,
    from_github_env: bool = False,
    idempotency_key: str | None = None,
    **fields: Any,
) -> ReportResult:
    """Send a JUnit XML report from a file path, a string or bytes."""
    try:
        blocked = _precheck(reporter)
        if blocked is not None:
            return blocked
        try:
            xml = _read_xml(path_or_xml)
            meta = build_payload(suite, from_github_env=from_github_env, **fields)
        except (OSError, ValueError, TypeError, UnicodeDecodeError) as exc:
            return _local_failure(reporter, f"cannot read JUnit report: {exc}")
        key = idempotency_key or str(uuid.uuid4())
        body = _dumps({**meta, "format": "junit", "junit_xml": xml})
        if len(body.encode("utf-8")) <= INLINE_MAX_BYTES:
            return reporter._deliver(body, key, reporter.qa_api_url)
        return _upload_and_report(reporter, xml.encode("utf-8"), meta, key)
    except Exception as exc:  # pragma: no cover - last-resort safety net
        logger.warning("Pjs Midnight Labs QA report failed unexpectedly: %s", type(exc).__name__)
        if reporter.raise_errors:
            raise
        from .reporter import ReportResult

        return ReportResult(ok=False, error="unexpected error")


def _multipart(fields: dict[str, str], data: bytes) -> tuple[bytes, str]:
    boundary = "pml-" + uuid.uuid4().hex
    chunks = []
    for name, value in fields.items():
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    chunks.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="report.xml"\r\n'
        "Content-Type: application/xml\r\n\r\n".encode()
    )
    chunks.append(data)
    chunks.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _post_upload(reporter: Reporter, url: str, fields: dict[str, str], data: bytes) -> str | None:
    """POST the file to the pre-signed URL. Returns None on success, else an error string."""
    parts = urlsplit(url)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        return "upload url must use https://"
    body, ctype = _multipart(fields, data)
    attempt = 0
    while True:
        attempt += 1
        request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": ctype})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=max(reporter.timeout, 30.0)) as resp:  # noqa: S310
                if 200 <= resp.status < 300:
                    return None
                error = f"upload http_{resp.status}"
        except urllib.error.HTTPError as exc:
            error = f"upload http_{exc.code}"
            if exc.code < 500 and exc.code != 429:
                return error
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            error = f"upload network error: {type(exc).__name__}"
        if attempt > reporter.max_retries:
            return error
        time.sleep(reporter._backoff(attempt))


def _upload_and_report(reporter: Reporter, data: bytes, meta: dict[str, Any], key: str) -> ReportResult:
    from .reporter import ReportResult

    request_body = _dumps({k: v for k, v in {"project_id": meta.get("project_id"), "format": "junit"}.items() if v})
    grant = reporter._send_with_retries(
        request_body, key + ":upload", reporter.max_retries, url=reporter.qa_api_url + "/uploads"
    )
    if not grant.ok:
        return reporter._fail(grant)
    upload = grant.extra.get("upload") or {}
    upload_id = grant.extra.get("upload_id")
    if not upload_id or not isinstance(upload.get("fields"), dict) or not upload.get("url"):
        return reporter._fail(ReportResult(ok=False, error="unexpected upload response", idempotency_key=key))
    error = _post_upload(reporter, upload["url"], upload["fields"], data)
    if error:
        logger.warning("Pjs Midnight Labs QA report upload failed (%s)", error)
        return reporter._fail(ReportResult(ok=False, error=error, idempotency_key=key))
    body = _dumps({**meta, "format": "junit", "upload_id": upload_id})
    result = reporter._send_with_retries(body, key, reporter.max_retries, url=reporter.qa_api_url)
    return result if result.ok else reporter._fail(result)


class QASession:
    """Accumulate results (possibly across several suites) and send them as one report.

    with reporter.qa_session("integration", from_github_env=True) as session:
        session.add("test_a", "passed", duration_ms=10)
        session.add("test_b", "failed", message="expected 2, got 3")
        session.suite_failure("db", "could not connect")   # a suite that did not run
    # sent on exit (also when the block raises: the exception is reported as an error result)
    """

    def __init__(self, reporter: Reporter, suite: str, **fields: Any) -> None:
        self.reporter = reporter
        self.suite = suite
        self.fields = fields
        self._suites: dict[str, list[TestResult]] = {}
        self._started = time.monotonic()
        self.result: ReportResult | None = None

    def add(self, name: str, status: str, *, suite: str | None = None, **kw: Any) -> TestResult:
        result = TestResult(name=name, status=status, **kw)
        self._suites.setdefault(suite or self.suite, []).append(result)
        return result

    def add_result(self, result: TestResult, suite: str | None = None) -> None:
        self._suites.setdefault(suite or self.suite, []).append(result)

    def suite_failure(self, suite: str, message: str, name: str = "suite setup") -> None:
        self.add(name, "error", suite=suite, message=message)

    @property
    def results(self) -> list[TestResult]:
        return [r for rs in self._suites.values() for r in rs]

    def send(self) -> ReportResult:
        fields = dict(self.fields)
        fields.setdefault("duration_ms", int((time.monotonic() - self._started) * 1000))
        suites = [{"name": name, "results": results} for name, results in self._suites.items()]
        self.result = qa_report(self.reporter, self.suite, suites=suites, **fields)
        return self.result

    def __enter__(self) -> QASession:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc is not None:
            self.suite_failure(self.suite, f"{exc_type.__name__}: {exc}", name="session aborted")
        self.send()


__all__ = [
    "QASession",
    "TestResult",
    "build_payload",
    "github_env",
    "qa_report",
    "qa_report_junit",
    "report_suite_failure",
]
