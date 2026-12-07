# Automated results

CI pipelines, test runners and agents send automated test results to `POST /v1/qa/reports` with an API key. Reports
are queued, validated again and stored per project; the QA → Automated page shows suites, pass rates, trends, failed
tests and the link back to the CI run.

## Endpoint

```http
POST https://<api-id>.execute-api.<region>.amazonaws.com/v1/qa/reports
Content-Type: application/json
X-API-Key: pml_live_…
Idempotency-Key: <optional, 1–128 characters>
```

The URL is shown on QA → Automated (it is the agent report URL with `/v1/report` replaced by `/v1/qa/reports`, and
the `QaReportUrl` stack output).

* **Authentication** is the same as `POST /v1/report`: an active, unexpired API key of an active account. Use a key
  **scoped to the project** where possible; an unscoped key must send `project_id` of a project in the same account.
* **Response:** `202 {"success": true, "report_id": "aqr_…", "status": "queued"}` once the report is durably in the QA
  queue. Processing is asynchronous and normally takes a few seconds. A retry with the same `Idempotency-Key`
  answers `202` with the original `report_id` and `"duplicate": true`.
* **Inline limit:** the request body may be at most **200 KiB**. Larger reports use the upload flow below.

## JSON report (schema version 1)

```json
{
  "schema_version": "1",
  "project_id": "prj_01jexampleproject000000000",
  "suite": "unit",
  "framework": "pytest",
  "environment": "staging",
  "repository": "my-org/web",
  "branch": "main",
  "commit_sha": "3f2a9c1d0e4b5a6978877665544332211aabbccd",
  "build_id": "1234567890",
  "build_url": "https://github.com/my-org/web/actions/runs/1234567890",
  "started_at": "2026-12-07T10:00:00Z",
  "duration_ms": 8123,
  "workflow": {"run_id": "1234567890", "run_url": "https://github.com/my-org/web/actions/runs/1234567890", "conclusion": "failure"},
  "results": [
    {"name": "test_login", "classname": "tests.test_auth", "file": "tests/test_auth.py", "status": "passed", "duration_ms": 12},
    {"name": "test_logout", "classname": "tests.test_auth", "status": "failed", "duration_ms": 30, "message": "AssertionError: expected 302, got 500"},
    {"name": "test_sso", "status": "skipped", "message": "SSO not configured"}
  ],
  "artifacts": [{"name": "coverage", "url": "https://example.com/coverage/1234"}],
  "metadata": {"runner": "ubuntu-24.04"}
}
```

| Field | Rules |
| --- | --- |
| `schema_version` | Optional; `"1"` (or `1`) |
| `project_id` | Required for unscoped keys; must match a project-scoped key's project |
| `suite` | **Required** (≤ 200 characters). Reports are grouped and trended by suite |
| `results` | List of results (one suite named after `suite`) … |
| `suites` | … or a list of `{name, duration_ms?, results}` (≤ 1,000 suites). Send one of `results`, `suites` or `totals` |
| `totals` | `{total, passed, failed, skipped, errors}` non-negative integers; for totals-only reports, or as a cross-check |
| result `name`, `status` | Required. `status` is `passed`, `failed`, `skipped` or `error` |
| result `classname`, `file` | Optional, ≤ 500 / 1,000 characters |
| result `duration_ms` | Optional, non-negative number |
| result `message` | Optional, plain text, control characters removed, clipped at 4,000 characters |
| `framework` | ≤ 50 characters (pytest, vitest, playwright, …) |
| `environment` | `dev`, `staging` or `prod` |
| `repository`, `branch`, `commit_sha` | `owner/name`; a valid branch name; 7–40 hex characters |
| `build_id`, `build_url` | ≤ 200 characters; an `https://` URL |
| `started_at` (alias `timestamp`), `duration_ms` | ISO-8601 timestamp; integer milliseconds |
| `workflow` | `{run_id, run_url, conclusion}`; `conclusion` is a short lowercase word (`success`, `failure`, `cancelled`, …) |
| `artifacts` | Up to 50 `{name, url}` links (`https://` only) |
| `metadata` | Up to 50 key/value pairs (keys `A-Z a-z 0-9 _ . -`, values ≤ 500 characters) |

Unknown fields are rejected. At most 500,000 results are parsed per report and at most 5,000 are stored
(`QA_RESULTS_PER_REPORT_MAX`); totals always count every result, and a report with more results is marked
`results_truncated`. When `totals` are sent together with results and do not match the counted results, the counted
totals are used and the report is marked `totals_mismatch`.

## JUnit XML

Send the XML document as a string:

```json
{
  "format": "junit",
  "suite": "e2e",
  "framework": "playwright",
  "project_id": "prj_01jexampleproject000000000",
  "commit_sha": "3f2a9c1d0e4b5a6978877665544332211aabbccd",
  "junit_xml": "<?xml version=\"1.0\"?><testsuites><testsuite name=\"login\" time=\"1.2\"><testcase name=\"works\" classname=\"login\" time=\"0.4\"/><testcase name=\"fails\" classname=\"login\"><failure message=\"expected 1\">trace</failure></testcase></testsuite></testsuites>"
}
```

* `format` defaults to `junit` when `junit_xml` is present, otherwise `json`. `suites` and `results` are not allowed
  with JUnit; all other metadata fields are.
* The root must be `<testsuites>` or `<testsuite>`; nested suites are flattened. Each `<testcase>` becomes a result:
  `<failure>` → `failed`, `<error>` → `error`, `<skipped>` → `skipped`, otherwise `passed`. `time` (seconds)
  becomes `duration_ms`; `message`, `type` and the element text become the message.
* `system-out` and `system-err` are dropped (they can be huge and may contain secrets printed by tests).
* Any `<!DOCTYPE` or `<!ENTITY` declaration is rejected before parsing (no external entities, no entity expansion);
  documents with more than 500,000 elements are rejected.

## Large reports: upload flow

For bodies over 200 KiB (up to **20 MiB**, `QA_REPORT_UPLOAD_MAX_BYTES`):

1. `POST /v1/qa/reports/uploads` with the same API key and `{"format": "junit" | "json", "project_id"?: "prj_…",
   "content_length"?: <bytes>}`. Response `201`:
   `{"upload_id": "upl_…", "project_id": "prj_…", "max_bytes": 20971520, "upload": {"url", "fields", "expires_at"}}`.
2. Upload the file within **10 minutes** as `multipart/form-data` to `upload.url` with every entry of `upload.fields`
   as form fields, followed by the `file` field. The POST policy enforces the size range and server-side encryption.
3. `POST /v1/qa/reports` with the metadata and `"upload_id": "upl_…"` (and the same `format`). For an uploaded JSON
   report the uploaded document holds the results (and may hold metadata); fields in the request win over fields in
   the document. `junit_xml`, `suites` and `results` must not be sent together with `upload_id`.

An upload id can be used by exactly one report (`409 upload_already_used`) and must be used within 24 hours. The
uploaded object is deleted once the report is processed; the bucket lifecycle rule removes anything left over.
`examples/qa/send-junit.sh` and the [Python SDK](sdk.md) switch to this flow automatically.

## Idempotency and retries

* Send an `Idempotency-Key` (1–128 characters) and reuse it on retries, for example
  `<run id>-<run attempt>-<suite>`. Within 24 hours the same key returns the first `report_id` with
  `"duplicate": true` and nothing is stored twice. QA keys live in their own namespace, so the same value can also be
  used for `/v1/report`.
* Retry on network errors, `429` (honour `Retry-After`) and `5xx`. Do not retry `400`, `401`, `403`, `404`, `409`,
  `413`, `415` or `422` without changing the request.
* Processing is idempotent as well: a redelivered queue message never creates a second report.

## Rate limits

Each API key may submit at most **60 requests per minute** to the QA endpoints (`QA_REPORT_RATE_LIMIT_PER_MINUTE`;
upload grants count too). Over the limit the API answers `429 rate_limited` with a `Retry-After` header (seconds until
the next minute). The QA limit is separate from the agent report rate limit and daily quota. API Gateway stage
throttling applies on top.

## Outcome vs. workflow conclusion

The report **outcome** is computed from the test results only:

| Outcome | When |
| --- | --- |
| `failed` | At least one `failed` or `error` result |
| `passed` | No failures or errors and at least one `passed` result |
| `no_tests` | No results, or only skipped results |

Skipped tests never count as passing. The pass rate is `passed / (total − skipped)` and shows `—` when nothing ran.
For a totals-only report the outcome comes from the totals. The CI `workflow.conclusion` is stored and shown next to
the outcome, but it never decides it: a green workflow that ran no tests is `no_tests`, and a red workflow with all
tests passing is `passed`. Release gates use the outcome.

## Processing

The ingestion function validates the request cheaply and queues it; the QA processor (SQS, batches of 5) parses and
validates again, stores the report, suites and results in the project's partition with an expiry of
`QA_REPORT_RETENTION_DAYS` (180 days by default), and records a `qa.automated_received` activity event. Reports that
can never be processed (invalid content, malformed XML, missing upload, project deleted) go to the QA dead-letter
queue with a `failure_reason` and raise the `qa-dlq-not-empty` alarm; transient failures are retried.
Report contents are only ever parsed as data and rendered as plain text; nothing in a report is executed.

## Error codes

All errors use the standard body `{"success": false, "error": {"code", "message", "details"?}, "request_id"?}`.

| Status | Code | Cause |
| --- | --- | --- |
| 400 | `invalid_json` | Missing body, body not UTF-8, or not valid JSON |
| 400 | `invalid_body` | Body is not a JSON object, or invalid base64 |
| 400 | `invalid_idempotency_key` | `Idempotency-Key` empty or longer than 128 characters |
| 400 | `upload_incomplete` | `upload_id` given but the file was not uploaded |
| 401 | `missing_api_key`, `invalid_api_key`, `api_key_revoked`, `api_key_expired` | API key problems |
| 403 | `key_project_mismatch` | A project-scoped key sent another `project_id` |
| 403 | `account_suspended`, `account_unavailable` | The key's account cannot report |
| 404 | `not_found` | Unknown project (also for another account's project), unknown or expired upload, unknown route |
| 409 | `upload_already_used` | The upload was already referenced by another report |
| 413 | `payload_too_large` | Inline body over 200 KiB (use the upload flow), upload request over 4 KiB, uploaded file over 20 MiB |
| 415 | `unsupported_media_type` | `Content-Type` is not `application/json` |
| 422 | `validation_error` | Field-level problems in `error.details: [{field, issue}]` (unknown fields, missing `suite`, bad status, DOCTYPE in JUnit, …) |
| 429 | `rate_limited` | Over 60 requests per minute for this key; see `Retry-After` |
| 503 | `service_unavailable` | Queue, table or storage temporarily unavailable, or uploads not configured; retry |

## Reading results

Dashboard routes (signed in): list reports with filters (`suite`, `branch`, `commit_sha`, `environment`, `outcome`),
report detail with suites, results filtered by status, and a per-suite summary with the last 20 outcomes. Messages
are shown as text, never as HTML.
