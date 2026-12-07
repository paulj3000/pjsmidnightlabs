# QA Manager infrastructure

All v0.3 resources are defined in `amplify/pml/resources.ts` (settings in `amplify/pml/settings.ts`) and deployed by
Amplify with the rest of the backend. They are **additive**: no existing table, queue, function, route or key schema
changes, and QA data reuses the existing `pml-platform` table.

## Resources added

| Resource | Details |
| --- | --- |
| `QaReportsQueue` (SQS) | `pjsmidnightlabs-qa-reports` in production; SQS-managed encryption, TLS enforced, visibility timeout 360 s (6× the processor timeout), 4-day retention, 20 s long polling, redrive after 5 receives |
| `QaReportsDeadLetterQueue` (SQS) | `pjsmidnightlabs-qa-reports-dlq`; 14-day retention; permanently invalid reports are sent here by the processor with a `failure_reason` attribute |
| `QaEvidenceBucket` (S3) | Generated name; block all public access, S3-managed encryption, TLS enforced, bucket-owner-enforced ownership, no versioning, CORS for `POST`/`GET` from the site origins only. Lifecycle: expire objects under `acct/` after `PML_QA_EVIDENCE_RETENTION_DAYS` (365), abort incomplete multipart uploads after 1 day. Retained in production |
| `QaIngestionFunction` (Lambda `qa-ingestion`) | `qa.ingest.handler`, Python 3.13 arm64, 256 MB, 10 s. Routes `POST /v1/qa/reports` and `POST /v1/qa/reports/uploads` (no API Gateway authorizer: API keys are authenticated in the function, like `/v1/report`) |
| `QaProcessorFunction` (Lambda `qa-processor`) | `qa.processor.handler`, 512 MB, 60 s. SQS event source: batch size 5, batching window 2 s, partial batch responses, maximum concurrency `PML_QA_PROCESSOR_MAX_CONCURRENCY` (2) |
| `RealtimeFunction` (Lambda `realtime`) | `realtime.service.ws_handler`, 10 s. WebSocket `$connect`, `$disconnect`, `$default` |
| `RealtimeApi` + `RealtimeStage` | API Gateway WebSocket API, stage `prod`, auto-deploy, throttling 50 requests/s (burst 100). `$connect` has no authorizer: it consumes a single-use ticket |
| HTTP API routes | 2 QA ingestion routes; 64 Cognito-authorized dashboard routes for notifications (2), the real-time ticket (1) and the QA Manager (61), through one API-scoped Lambda permission (`DASHBOARD_ROUTES_V3`) |
| Alarms | `qa-dlq-not-empty`, `qa-processor-errors`, `realtime-errors` (to the existing alarm topic) |
| Outputs | `QaReportUrl`, `QaReportsQueueUrl`, `QaReportsDeadLetterQueueUrl`, `QaEvidenceBucketName`, `RealtimeUrl` (CloudFormation); `qa_report_url` and `realtime_url` in `amplify_outputs.json` |

Each function gets its own log group with the stack's log retention.

## IAM (least privilege)

| Function | Grants added in v0.3 |
| --- | --- |
| `qa-ingestion` | API keys table `GetItem`/`UpdateItem` (authentication, last used); accounts table `GetItem`/`PutItem`/`UpdateItem`/`DeleteItem` (account check, rate limit, idempotency); platform table `GetItem`/`PutItem`/`UpdateItem` (project check, upload records); `sqs:SendMessage` on the QA queue; `s3:PutObject` on `acct/*` (to sign upload POSTs and spill oversized messages) |
| `qa-processor` | Platform table read/write incl. `BatchWriteItem`; accounts and API keys tables `GetItem`; `s3:GetObject` and `s3:DeleteObject` on `acct/*`; `sqs:SendMessage` on the QA DLQ; `execute-api:ManageConnections` on the WebSocket API |
| `dashboard` | `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` on `acct/*` (evidence upload/download signing, content checks, deletion); `execute-api:ManageConnections` |
| `realtime` | Platform table `GetItem`/`PutItem`/`DeleteItem`/`Query` (tickets and connections) |
| `processor`, `github-processor` | `execute-api:ManageConnections` (live update hints); `processor` also `DeleteItem` on the platform table (removing gone connections) |

No role gets `s3:ListBucket` or any `s3:GetBucket*` action, and no role gets `dynamodb:Scan`.

## Environment variables

| Variable | Set on | Default |
| --- | --- | --- |
| `QA_QUEUE_URL` | ingestion | stack value |
| `QA_DLQ_URL` | processor | stack value |
| `QA_EVIDENCE_BUCKET` | ingestion, processor, dashboard | stack value |
| `REALTIME_ENDPOINT` | dashboard, processor, github-processor, qa-processor | WebSocket callback URL |
| `QA_REPORT_INLINE_MAX_BYTES` | (code default) | 204800 |
| `QA_REPORT_UPLOAD_MAX_BYTES` | (code default) | 20971520 |
| `QA_REPORT_RATE_LIMIT_PER_MINUTE` | (code default) | 60 |
| `QA_RESULTS_PER_REPORT_MAX` | (code default) | 5000 |
| `QA_REPORT_RETENTION_DAYS` | (code default) | 180 |
| `QA_EVIDENCE_MAX_BYTES` | (code default) | 26214400 |
| `QA_EVIDENCE_RETENTION_DAYS` | (code default) | 365 (maximum per-project evidence retention) |

Build settings (Amplify environment variables): `PML_QA_EVIDENCE_RETENTION_DAYS` (1–3650, default 365; bucket
lifecycle) and `PML_QA_PROCESSOR_MAX_CONCURRENCY` (2–50, default 2). The `QA_*` limits are read by the functions with
safe bounds; they are not wired to build settings, so changing them means adding them to the function environment.
Keep `QA_EVIDENCE_RETENTION_DAYS` and `PML_QA_EVIDENCE_RETENTION_DAYS` equal.

## Data lifecycle

| Data | Where | Expiry |
| --- | --- | --- |
| Plans, cases, case versions, runs, executions, defects, history, rules, recommendations, releases, assessments, approvals, settings | `pml-platform`, `ACCT#<a>#QA#<p>` | None (kept until removed) |
| Automated reports, suites, results | `pml-platform` | `QA_REPORT_RETENTION_DAYS` (180) via TTL |
| Evidence records | `pml-platform` | Project evidence retention via TTL |
| Evidence files | S3 `acct/<a>/projects/<p>/evidence/` | Lifecycle `PML_QA_EVIDENCE_RETENTION_DAYS`, or on delete |
| Uploaded large reports | S3 `acct/<a>/projects/<p>/qa-reports/` | Deleted after processing; lifecycle as backstop |
| Upload grants | `pml-platform` `UPLOAD#` | 24 hours (TTL) |
| QA idempotency keys, rate counters | `pml-accounts` `IDEMP#…`, `RATE#qa#…` | 24 hours / 3 minutes |
| WebSocket tickets / connections | `pml-platform` `WSTICKET#`, `ACCT#<a>#WS`, `WSCONN#` | 60 s / ~2 h 10 min |
| Notification dismissals | `pml-platform` `ACCT#<a>` `DISMISS#` | 90 days |

DynamoDB TTL deletes asynchronously (usually within days); readers ignore expired items where it matters.

## Monitoring

* `qa-dlq-not-empty`: at least one report was dead-lettered. Inspect the message's `failure_reason` attribute
  (validation failure, invalid JUnit, missing upload, project deleted, key no longer belongs to the account). The
  client already received `202`; tell the sender what to fix. Delete the message once handled.
* `qa-processor-errors`: the processor function itself errored (dependency outages). Messages are retried and reach
  the DLQ after 5 receives.
* `realtime-errors`: WebSocket handler errors. Pages fall back to polling, so users only lose immediacy.
* Logs: `qa report accepted` / `qa report rejected` (ingestion, with code and status), `qa batch processed` (stored,
  duplicates, dead-lettered, retry counts). Keys and report contents are never logged.

## Deployment and rollback

* Deploy by merging to `main` as usual; the QA resources are created alongside the existing ones. No data migration
  is needed.
* **Rolling back the application code** (an earlier commit) removes the QA routes, functions, queues, WebSocket API
  and alarms. QA items remain in `pml-platform` and are simply not read; v0.1/v0.2 data and behaviour are unaffected.
* In production the evidence bucket is **retained** when removed from the stack (orphaned with its objects). Delete it
  manually after exporting anything you need, or keep it for a later redeploy (a new deployment creates a new bucket
  with a generated name; old objects are not migrated). In non-production stacks the bucket is deleted with the
  stack, which fails while it still holds objects: empty it first.
* Messages still in the QA queue when it is deleted are lost; drain the queue (wait for it to be empty) before
  rolling back.
* The frontend falls back to polling when `realtime_url` is missing, so a frontend newer than the backend keeps
  working; QA pages show API errors until the backend is redeployed.
