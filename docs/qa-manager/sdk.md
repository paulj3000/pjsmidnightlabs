# Python SDK for automated results

The `pjsmidnightlabs` SDK (stdlib only, `sdk/python`) sends automated test reports to `POST /v1/qa/reports` with
the same safety rules as agent reports: it never raises into your code (unless `raise_errors=True`), retries
transient failures with backoff, and reuses one `Idempotency-Key` across retries.

```bash
pip install "git+https://github.com/paulj3000/pjsmidnightlabs.git#subdirectory=sdk/python"
# or, in a checkout: pip install -e sdk/python
export PML_API_KEY=pml_live_xxxx
export PML_API_URL=https://<api-id>.execute-api.<region>.amazonaws.com/v1/report
# optional: export PML_QA_API_URL=https://<api-id>.execute-api.<region>.amazonaws.com/v1/qa/reports
```

The QA endpoint is `qa_api_url=`, else `$PML_QA_API_URL`, else derived from the report URL
(`…/v1/report` → `…/v1/qa/reports`). It must be `https://` (plain `http://` is allowed only for localhost).

## JSON results

```python
from pjsmidnightlabs import Reporter, TestResult

reporter = Reporter()
result = reporter.qa_report(
    "unit",
    [
        TestResult("test_login", "passed", duration_ms=12),
        TestResult("test_logout", "failed", message="expected 302, got 500"),
        {"name": "test_sso", "status": "skipped"},
    ],
    framework="pytest",
    environment="staging",
    from_github_env=True,
)
print(result.ok, result.message_id)  # message_id holds the report_id
```

* `qa_report(suite, results=None, *, suites=None, from_github_env=False, idempotency_key=None, **fields)`.
  `results` are `TestResult` objects or dicts; `suites` is a list of `{"name", "duration_ms"?, "results"}`.
* `TestResult(name, status, classname=None, file=None, duration_ms=None, message=None)`. `status` is `passed`,
  `failed`, `skipped` or `error` (`pass`, `ok`, `fail`, `skip`, `errored` are accepted as aliases). Messages are
  clipped at 4,000 characters.
* `fields`: `project_id`, `repository`, `branch`, `commit_sha`, `build_id`, `build_url`, `environment`,
  `framework`, `started_at`, `duration_ms`, `workflow`, `totals`, `artifacts`, `metadata`. Unknown fields are a
  local error (`ok=False`, `permanent=True`), nothing is sent.
* JSON reports must stay under 200 KiB; larger result sets should be sent as JUnit (below), which uploads
  automatically.

## JUnit XML

```python
reporter.qa_report_junit("reports/junit.xml", suite="unit", framework="pytest", from_github_env=True)
```

`qa_report_junit(path_or_xml, suite, *, from_github_env=False, idempotency_key=None, **fields)` accepts a file path,
an XML string or bytes (up to 20 MiB). Files whose request would exceed 200 KiB use the
[upload flow](automated-results.md#large-reports-upload-flow): the SDK requests an upload, posts the file to the
pre-signed URL and then submits the report with the `upload_id`. That flow is synchronous and is not stored in the
outbox.

## Sessions

Accumulate results from a custom runner and send one report at the end of the block:

```python
with reporter.qa_session("smoke", framework="custom", environment="prod", from_github_env=True) as session:
    session.add("homepage responds", "passed", duration_ms=120)
    session.add("checkout works", "failed", message="HTTP 500")
    session.suite_failure("payments", "sandbox unavailable")  # a suite that could not run
print(session.result)
```

The report is sent when the block exits. If the block raises, the exception is added as an `error` result named
"session aborted" and the report is still sent. `session.add(..., suite="other")` groups results into several suites.

## A suite that could not run

```python
reporter.report_suite_failure("e2e", "browser failed to start")
```

sends one `error` result, so the report's outcome is `failed` rather than silently missing.

## GitHub Actions context

`from_github_env=True` fills `commit_sha`, `branch`, `repository`, `build_id`, `build_url` and `workflow.run_id` /
`workflow.run_url` from `GITHUB_SHA`, `GITHUB_HEAD_REF`/`GITHUB_REF_NAME`, `GITHUB_REPOSITORY`, `GITHUB_RUN_ID` and
`GITHUB_SERVER_URL`. A `workflow={"conclusion": ...}` you pass is merged in. The conclusion is stored for reference
only; the outcome comes from the results. `pjsmidnightlabs.github_env()` returns the same dictionary.

## Results, retries and the outbox

Every call returns a `ReportResult` (`ok`, `status_code`, `message_id` = report id, `error`, `queued`, `attempts`,
`permanent`, `idempotency_key`). Retries cover network errors, timeouts, `429` (honouring `Retry-After`) and `5xx`;
`400`/`401`/`403`/`404`/`413`/`415`/`422` are not retried. Inline reports go through `background=True` and the
SQLite outbox exactly like `report()`.

## Examples

* `sdk/python/examples/qa_pytest_report.py reports/junit.xml unit` — send a pytest JUnit file; exits 1 when the
  report could not be sent.
* `sdk/python/examples/qa_session_report.py` — HTTP smoke checks reported through a session.
* [GitHub Actions](github-actions.md) — the workflow in `examples/qa/github-actions-qa.yml`.
