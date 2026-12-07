# pjsmidnightlabs (Python SDK)

Dependency-free reporting client for [Pjs Midnight Labs](../../docs/sdk/python.md).

```bash
pip install ./sdk/python          # from the repository root
export PML_API_URL="https://<api-id>.execute-api.<region>.amazonaws.com/v1/report"
export PML_API_KEY="pml_live_..."
```

```python
from pjsmidnightlabs import Reporter

reporter = Reporter()  # or Reporter(api_url=..., api_key=...)
reporter.report("LAI-15", "Agent started")
reporter.report("LAI-15", "Development completed", {"project": "Learning Adventure Island"}, status="released")
```

* Never raises into your code (unless `raise_errors=True`); returns a `ReportResult`.
* Retries network errors, timeouts, `429` and `5xx` with exponential backoff and jitter; never retries `401`/`422`/`413`.
* A stable `Idempotency-Key` is sent with every report and reused on retries.
* `background=True` publishes from a daemon thread; `outbox_path="~/.pml/outbox.sqlite3"` persists reports across crashes.
* Call `reporter.close()` (or use `with Reporter(...) as reporter:`) at shutdown to flush.

See `docs/sdk/python.md` for the full reference.

## Structured context (2.1)

```python
from pjsmidnightlabs import ReportContext

reporter.report(
    "Builder",
    "Opened pull request",
    status="reviewing",
    context=ReportContext(job_id="job_...", attempt=1, repository="org/web", provider="claude", duration_seconds=81.5),
)
```

Optional and additive: calls without it send exactly the 2.0 bodies. Ids are labels (never permissions), costs are
shown as provider-reported, and against an older server the SDK resends once without the `context` object.

## Changelog

* **2.1.0** — optional structured `ReportContext` (host/agent/project/task/job ids, attempt, session, repository,
  branch, commit, pull request, provider, model, duration, resource usage, provider-reported costs); automatic
  fallback for servers that predate it; module-level `report()` accepts `context`.
* **2.0.0** — v0.2 context fields, heartbeats, QA reports.

## Automated test results (QA Manager)

```python
from pjsmidnightlabs import Reporter, TestResult

reporter = Reporter()  # QA endpoint derived from PML_API_URL (or set PML_QA_API_URL / qa_api_url=)

# JSON results (commit/branch/build taken from GitHub Actions variables)
reporter.qa_report("unit", [TestResult("test_login", "passed", duration_ms=12)], from_github_env=True)

# JUnit XML (pytest --junitxml, Vitest/Playwright junit reporters); large files are uploaded automatically
reporter.qa_report_junit("reports/junit.xml", suite="unit", framework="pytest", from_github_env=True)

# A suite that could not run at all
reporter.report_suite_failure("e2e", "browser failed to start")

# Accumulate results and send one report at the end of the block
with reporter.qa_session("integration", environment="staging") as session:
    session.add("test_checkout", "failed", message="expected 200, got 500")
```

* A project-scoped API key reports to its project; an unscoped key needs `project_id=...`.
* The CI `workflow={"conclusion": ...}` is stored for reference only; the outcome comes from the test results.
* Same retry, `Idempotency-Key`, background and outbox behaviour as `report()`. The upload flow used for
  JUnit files over 200 KiB is synchronous and is not stored in the outbox.

Examples: `sdk/python/examples/` and `examples/qa/` (pytest, Vitest, Playwright, GitHub Actions).
