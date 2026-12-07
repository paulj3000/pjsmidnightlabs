# Changelog

All notable changes to this project are documented here. Versions follow the product release names.

## v0.3.0 — QA Manager

### Added
- **QA Manager**: a quality-assurance workspace per project (QA overview across projects, project QA summary, agent QA
  view, per-project QA settings).
- **Test cases and plans**: versioned test cases (steps, preconditions, expected result, priority, test type,
  feature, tags, requirements, GitHub issues, repositories, source paths, automated test id) with version history,
  archive and JSON/CSV import/export; test plans with status, owner, testers, target release/branch/environment,
  acceptance criteria, pinned case versions, duplicate and archive.
- **Manual execution**: test runs that snapshot a plan's cases; per-step results, notes and evidence; save progress,
  finalize (result derived from the steps), complete or abort a run; audited corrections of finalized results. Pass
  rate excludes `not_run` and `not_applicable`; only `passed` counts as passing.
- **Defects**: `DEF-n` keys, severity and priority, a fixed status workflow (open → triaged → assigned → in
  development → ready for retest → retesting → verified → closed, plus reopened, deferred, duplicate) with optional
  verification before closing, retests recorded from executions, history, defects raised from failed executions,
  correlation with synchronised GitHub issues, pull requests and fix commits, and GitHub issue drafts (nothing is
  written to GitHub).
- **Evidence storage**: screenshots, videos, logs, JSON/CSV, PDFs and archives (up to 25 MiB) uploaded directly to a
  private, encrypted S3 bucket through 10-minute pre-signed POSTs; content-type allow-list (never SVG or HTML), size,
  magic-byte and text checks before a file becomes available; 5-minute pre-signed downloads served as attachments;
  lifecycle expiry (365 days by default).
- **Automated results**: `POST /v1/qa/reports` (API key, same keys as `/v1/report`) accepts JSON results or JUnit XML
  inline (≤ 200 KiB) or through a pre-signed upload (`POST /v1/qa/reports/uploads`, ≤ 20 MiB); idempotency keys,
  60 requests per minute per key, a queue with dead-letter queue and an asynchronous processor; suites, pass rates,
  trends, failed tests and CI links on QA → Automated. The outcome is computed from the test results only, never
  from the workflow conclusion.
- **Regression selection**: rules mapping changed-file globs, repositories, subsystems, features and tags to test
  cases; recommendations from changed files or a synchronised pull request; approval creates a regression plan.
- **Release readiness**: release candidates with commits and configurable gates (strict commit matching), stored
  assessments, and human approval or rejection.
- **Notifications inbox**: an inbox button with a count next to the avatar and a `/notifications` page
  (`GET /v1/notifications`, `POST /v1/notifications/{notificationId}/dismiss`). Notifications are computed on
  request; only dismissals are stored (per account, 90-day expiry).
- **Live updates**: a WebSocket API pushes change hints (topics only, no data) to open dashboards, which re-fetch
  through the authenticated API. Sockets connect with a single-use 60-second ticket (`POST /v1/realtime/ticket`), so
  access tokens never appear in WebSocket URLs.
- **GitHub integration help page**: shows this deployment's computed Homepage, Callback and Webhook URLs with copy
  buttons (also on the GitHub page while the App is not configured).
- **Python SDK and CI**: QA report helpers in the SDK, a GitHub Actions workflow example and `send-junit.sh`
  (switches to the upload flow for large reports).
- **Infrastructure** (additive): QA reports queue (visibility 360 s, redrive after 5 receives) and DLQ (14 days),
  private QA evidence bucket (retained in production), `qa-ingestion` (256 MB, 10 s), `qa-processor` (512 MB, 60 s,
  batch 5) and `realtime` Lambdas with least-privilege IAM, a WebSocket API (stage `prod`), 64 new dashboard routes
  and 2 ingestion routes, alarms `qa-dlq-not-empty`, `qa-processor-errors` and `realtime-errors`, outputs
  `QaReportUrl`, `QaReportsQueueUrl`, `QaReportsDeadLetterQueueUrl`, `QaEvidenceBucketName`, `RealtimeUrl`
  (`qa_report_url` and `realtime_url` in `amplify_outputs.json`), settings `PML_QA_EVIDENCE_RETENTION_DAYS` and
  `PML_QA_PROCESSOR_MAX_CONCURRENCY`. QA data lives in the existing `pml-platform` table.
- **Local development**: the local API runs QA ingestion and processing with a local upload endpoint;
  `scripts/seed_qa_samples.py` seeds sample QA data (local/test only, localhost only).
- **Documentation**: QA Manager guides (`docs/qa-manager/`, also on the public docs site under `/docs/qa`), a
  self-test plan with importable test cases, ADRs 0014–0018, QA key layout, security notes, API reference and
  OpenAPI for all new routes.

### Changed
- The dashboard's "Needs attention" panel is replaced by the notifications inbox; Recent activity takes its slot.
- Pages refresh live over the WebSocket. While connected, polling drops to a 5-minute safety net; without a live
  connection (or locally) pages keep polling every 60 seconds.

### Compatibility
- v0.1 and v0.2 reports, API keys, dashboard endpoints and data are unchanged; `/v1/report` is unchanged. All new
  resources are additive.

### Not verified
- No live AWS deployment (WebSocket API, evidence bucket uploads from a browser, QA queue) was exercised by this
  change; see `docs/qa-manager/owner-qa-checklist.md` and `docs/qa-manager/self-test-plan.md`.
- `PML_QA_EVIDENCE_RETENTION_DAYS` sets the bucket lifecycle only; the Lambdas keep the default 365-day maximum for
  the per-project evidence retention setting.

## v0.2 — Project management and GitHub integration

### Added
- **Project Manager**: create, edit and archive projects; statuses (planning, active development, testing, ready
  for release, production, on hold, archived) are set by the owner and never inferred; website/development/
  production links, default branches, settings (heartbeat thresholds, inactive-branch days, review-waiting hours),
  key/value metadata, optimistic concurrency (`expected_version`); link repositories and agents.
- **GitHub Manager**: read-only GitHub App integration — install/authorize callback with signed state bound to the
  account, installation ownership checks, repository selection and tracking, initial and on-demand sync of
  branches, commits, pull requests (checks, reviews, merge state), issues, workflow runs, check runs, releases,
  tags, contributors and workflows; disconnect and revocation clean-up. No personal access tokens.
- **Webhook pipeline**: unauthenticated webhook route with HMAC SHA-256 verification, event allow-list and size
  limits; SQS queue with dead-letter queue; idempotent processing by delivery id; rate-limit aware retries;
  scheduled reconciliation; credentials in AWS Secrets Manager.
- **Enhanced Agent Manager**: optional `event: "heartbeat"` and context fields (`project_id`, `assignment`,
  `session_id`, `host`, `ai`, `git`, `execution`, `metadata`); reported status kept separate from connectivity
  (online / delayed / offline / unknown) with per-account and per-project thresholds; executions history.
- **Correlation**: agent git context matched to repositories, branches, commits, pull requests, issues and
  workflow runs with explicit match labels (explicit, derived, not found, not connected, not reported) and
  warnings: heartbeat lost, agent blocked/failed, repository not connected, insufficient information, completed
  without push, status inconsistent with GitHub, failing checks, merge conflicts, review waiting, changes
  requested and inactive branches.
- **Activity and audit**: unified, filterable, paginated activity timeline (agent, GitHub, project events;
  heartbeats summarized, not logged individually) and an audit log of configuration changes.
- **React app**: module registry navigation (Dashboard, Projects, Agents, GitHub, Activity, Settings, plus
  Messages, API Keys and Integration tools); platform overview with project/repository/agent filters; project
  detail tabs (Overview, Agents, Repositories, Branches, Pull Requests, Issues, Builds, Activity, Settings);
  GitHub connection, repository and pull request pages; agent detail with correlation; heartbeat preferences.
- **Python SDK**: `report(..., context=...)` and `heartbeat(...)`.
- **Infrastructure** (additive): `pml-platform` single table (GSI, TTL), GitHub queue + DLQ, Secrets Manager
  secret, webhook/processor/reconcile Lambdas with least-privilege IAM, 26 dashboard routes + webhook route,
  six new alarms (including webhook signature failures), configurable retention.
- **Local development and tests**: offline fake GitHub in `scripts/local_api.py`; backend, frontend (Vitest),
  infrastructure (CDK) and Playwright end-to-end tests for the new features.
- **Documentation**: architecture, designs, entities, API and sample payloads, GitHub App setup and permissions,
  webhooks, deployment and environment variables, security, troubleshooting, owner QA, QA integration, ADRs.

### Changed
- Account preferences gain `heartbeat_warning_minutes` and `heartbeat_offline_minutes`.
- The agent list adds effective-status and connectivity filters and a project filter.
- "Account Settings" is now "Settings" and includes the audit log.

### Compatibility
- v0.1 reports, API keys, dashboard endpoints and existing tables are unchanged; existing S3 reports are untouched.

### Not verified
- No live AWS deployment or live GitHub App was exercised by this change; see `docs/qa/owner-qa-checklist.md` and
  `docs/github/testing-with-a-real-github-app.md`.

## v0.1 — Agent monitoring platform

- Accounts (Cognito), API keys, report ingestion via API Gateway → SQS → Lambda → DynamoDB, dashboard, agents,
  messages, Python SDK, legacy S3 report migration, Amplify Gen 2 deployment.
- Top-level `status` field in reports.
