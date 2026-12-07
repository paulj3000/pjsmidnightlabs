# QA Manager troubleshooting

## Automated reports

| Symptom | Cause and fix |
| --- | --- |
| `401 missing_api_key` / `invalid_api_key` | The `X-API-Key` header is missing or wrong. In GitHub Actions check that the `PML_API_KEY` secret exists and is passed through `env:` |
| `401 api_key_revoked` / `api_key_expired` | Create a new key and update the secret |
| `403 key_project_mismatch` | The key is scoped to another project than the `project_id` you sent. Remove `project_id` or use the right key |
| `404 not_found` on `/v1/qa/reports` | `project_id` does not exist in the key's account (another account's project looks the same), or the `upload_id` is unknown or older than 24 hours |
| `413 payload_too_large` | The inline body is over 200 KiB. Use JUnit with the SDK or `send-junit.sh` (they upload automatically) or the upload flow |
| `415 unsupported_media_type` | Send `Content-Type: application/json` |
| `422 validation_error` | Read `error.details`: typical issues are a missing `suite`, an unknown field, a `status` other than passed/failed/skipped/error, `commit_sha` not hex, a non-`https` URL, or a DOCTYPE in JUnit XML |
| `409 upload_already_used` | Each upload id can be used once. Request a new upload |
| `400 upload_incomplete` | The file was not posted to the pre-signed URL (or the POST failed). Check the upload step's HTTP status (S3 answers `204`) |
| `429 rate_limited` | More than 60 QA requests per minute for this key. Wait `Retry-After` seconds; send one report per suite instead of many small ones |
| `202` but the report never appears | It was dead-lettered during processing (the `qa-dlq-not-empty` alarm fires): invalid JUnit, results that fail validation, an uploaded JSON document with unknown fields, or the project was deleted. The owner can read `failure_reason` on the DLQ message. Otherwise wait a few seconds and refresh: processing is asynchronous |
| Outcome `no_tests` although CI was green | The report had no results or only skipped results. Check the JUnit path and that the runner wrote results |
| Outcome `failed` although CI was green | At least one result is `failed` or `error`. The workflow conclusion is shown separately and never overrides the results |
| `totals_mismatch` notice | The `totals` you sent differ from the counted results; the counted totals are used |
| `results_truncated` notice | More than 5,000 results; totals are complete but only the first 5,000 results are stored |
| Report not linked to a release | The report's `commit_sha` (or repository) does not match the release candidate's commits. Send the full SHA from `GITHUB_SHA` |

## Manual execution

| Symptom | Cause and fix |
| --- | --- |
| `409 version_conflict` when saving | Someone else saved the same execution, case, plan or defect. Reload and repeat your change |
| Cannot finalize as passed | A step is failed or blocked. Fix the step results or finalize as failed/blocked |
| "give a result or record a result for every step" | Some steps are still `not_run`; choose an overall result or record every step |
| `409 execution_finalized` | Finalized results only change through **Correct result** (with a reason) |
| `409 run_not_in_progress` | The run was completed or aborted. Start a new run |
| Run start refused with "no active test cases" | Every case in the plan is archived, or the plan is empty |
| `409 plan_archived` | Archived plans cannot start runs; duplicate the plan |
| Case edit not visible in a running run | Intended: runs execute the version snapshotted at start. Start a new run to execute the new version |

## Defects

| Symptom | Cause and fix |
| --- | --- |
| `409 invalid_transition` | The move is not allowed from the current status (see the workflow table). Closing directly requires the verification policy to be off |
| `409 retest_required` | Record a passing retest (run + case) before moving to verified |
| `409 invalid_state` on retest | Retests can only be recorded in `ready_for_retest` or `retesting` |
| "only failed or blocked executions create defects" | Create the defect directly, or from a failed/blocked execution |
| GitHub panel says "not tracked" or "not synced yet" | Track the repository in GitHub integration and refresh it; correlation only uses synced data |

## Evidence

| Symptom | Cause and fix |
| --- | --- |
| "is not an allowed evidence type" | SVG, HTML and unlisted types are refused. Export screenshots as PNG/JPEG/WebP, pages as PDF, logs as `.txt`/`.log` |
| "extension must be one of …" | Rename the file so the extension matches its type |
| Rejected after upload ("content is not a PNG image", "looks like HTML…") | The content does not match the declared type. Upload the real file |
| `409 upload_missing` on complete | The browser upload to S3 did not finish (network, expired 10-minute URL, CORS). Retry the upload |
| Upload blocked by CORS | The site origin is not in the stack's allowed origins (`PML_ALLOWED_ORIGINS`); the bucket shares the API's origin list |
| `503` "Evidence storage is not configured" | `QA_EVIDENCE_BUCKET` is missing on the dashboard function (backend not deployed with v0.3) |
| Download fails with an S3 error | The object expired through the bucket lifecycle before the record did, or was deleted. Delete the record |

## Release readiness

| Symptom | Cause and fix |
| --- | --- |
| `manual_plans` incomplete | No **completed** run of the plan on a release commit in the release environment. Record the commit SHA on the run, use the same environment, complete the run |
| `automated_suites` unknown | No reports for the release commits, or a configured suite name differs from the reported `suite` |
| `github_checks` / `code_review` unknown | Repository not tracked, data not synced yet, or no `pull_number` on the release commit. Refresh the repository |
| `409 not_ready` on approve | The latest assessment is not `ready_for_approval`, or the commits changed since. Assess again |
| Status back to `not_assessed` | Commits, gates or environment were edited; earlier assessments no longer apply |

## Regression

| Symptom | Cause and fix |
| --- | --- |
| Coverage incomplete | GitHub changed files were unavailable or partial (App not configured, repository not tracked, rate limit, very large PR). Send `changed_files` manually or retry later |
| A case is not recommended | Check the rule's `file_patterns` against the path (glob table in [regression](regression.md)), `enabled`, the rule's `repositories`, and that the case is active |
| `409 rule_limit_reached` | At most 200 rules per project |

## Import

| Symptom | Cause and fix |
| --- | --- |
| Rows reported with errors | Each error names the row and field; fix those rows and import again (rows with `case_id` update instead of duplicating) |
| "CSV header must include a title column" | Add a header row with at least `title` |
| Request too large | Imports are limited to 1 MiB and 1,000 rows; split the file |

## Live updates do not arrive

* The refresh bar shows **Live updates** when the WebSocket is connected; otherwise *Auto-refresh every 60s* and the
  pages keep polling, so nothing is lost.
* Locally there is no WebSocket API; polling is expected.
* Corporate proxies sometimes block WebSockets. The client reconnects with backoff (1 s up to 60 s).
* While connected, pages still re-fetch every 5 minutes as a safety net.
* Check the `realtime-errors` alarm and the realtime function logs; `$connect` answers `401` for an expired or reused
  ticket (tickets are single-use and valid for 60 seconds) and `429` above 50 connections per account.

## Notifications

* The inbox shows the same warnings the dashboard used to list as *Needs attention*. A dismissed notification stays
  hidden while the same condition persists (for up to 90 days); a different problem about the same agent or pull
  request appears as a new notification.
