# Changelog

All notable changes to this project are documented here. Versions follow the product release names.

## v0.5.0 — Development Operations and Remote Orchestration

### Added
- **Host Manager**: hosts with facts (OS, architecture, CPU/memory/disk, Orchestrator and provider versions), computed
  status (online, delayed, offline, busy, maintenance, disabled, unknown), utilization, slots, warnings, conflicts,
  heartbeat samples, worktree reports, audit trail and an infrastructure dashboard.
- **Secure enrollment**: short-lived (default 1 h, max 24 h), single-use enrollment tokens consumed atomically at
  registration; host-scoped credentials (`pmlh_…`, hash only) with rotation (15-minute grace), immediate revocation and
  deregistration; replay protection (`X-PML-Request-Id`, `X-PML-Timestamp`).
- **Orchestrator API** (`/v1/orchestrator/*`, own Lambda, host credentials only): register, config, heartbeat, claim,
  lease, events, complete, worktrees, credential rotation, unregister.
- **Orchestrator package** (`orchestrator/`, `pml-orchestrator`): standard-library Python service with `init`,
  `register` (token from stdin/file only), `unregister`, `start`, `stop`, `status`, `doctor`, `validate`, `agents`,
  `jobs`, `logs`, `dry-run`, `rotate-credentials`, `recover` and `worktrees`; monitoring, managed and hybrid modes;
  persistent local state, exponential backoff, structured logs with rotation, a systemd user unit for Linux/WSL and an
  optional non-root container image.
- **Provider adapters**: Claude Code (`claude -p`, stream-json) and Codex CLI (`codex exec -`, `--json`,
  `workspace-write`) with verified flags only, an unverified opt-in Copilot CLI adapter, custom local adapters and a
  simulated provider for tests and demonstrations.
- **Agent and execution profiles**: configured execution agents (role, projects, host, repositories, limits, approval
  policy) separate from monitoring agents; execution profiles with fixed command templates and closed parameter
  schemas.
- **Prompt templates**: deterministic `{{variable}}` rendering for ten prompt kinds, built-in read-only templates,
  immutable versions, untrusted text in delimited blocks.
- **Execution jobs**: 15-status lifecycle, approval bound to the prompt hash and an execution hash, deterministic
  dispatch with a dispatch preview, optional automatic dispatch, scheduling, cancellation, retry, reconciliation of
  Recovery Required jobs, history, attempts and an incremental, redacted log viewer with plain-text download.
- **Reliable coordination**: atomic conditional claims with capacity sets, renewable leases, fencing tokens,
  idempotent completion, every-minute lease/expiry evaluation and host health evaluation.
- **Git worktrees**: one worktree and branch per job inside configured repositories; branch conflict detection,
  dirty/stale tracking and explicit, previewable cleanup.
- **Workflow rules**: fixed catalogue of 10 triggers and 6 actions, recommend-first, idempotent, loop-safe, with dry
  run, execution history and recommendations to apply or dismiss.
- **Notifications v2**: stored notifications (job, host, rule), read/unread, preferences, duplicate suppression and
  flood control, merged with the v0.3 inbox.
- **Project command center**: one bounded view of a project's requirements, tasks, agents, hosts, jobs, repositories,
  pull requests, builds, QA, defects, milestones, readiness and attention items.
- **API**: 64 dashboard routes (execution settings and policies, hosts, profiles, prompts, jobs, rules,
  recommendations, notifications, command center) and 10 Orchestrator API routes; OpenAPI (new tags and the
  `hostCredential`/`enrollmentToken` security schemes) and REST reference updated.
- **Documentation**: `docs/orchestrator/` (overview, installation, Linux/systemd, WSL, optional EC2, Claude Code,
  Codex, jobs and approvals, worktrees, rules, notifications, emergency shutdown, threat model, security,
  troubleshooting, costs, migration, samples) on the public docs site under `/docs/orchestrator`; ADRs 0024–0028;
  v0.5 sections in entities, database and security docs; sample configurations and prompt templates with fake values;
  importable owner QA test plans QA-V05-01 … QA-V05-07 (`docs/orchestrator/owner-qa-plans.json`, 31 cases, imported
  manually, never seeded).

### Changed
- The main navigation adds **Infrastructure** and **Orchestrator**; **Agents** adds agent and execution profiles.
- `GET /v1/notifications` also returns stored notifications with `unread` flags (computed warnings and dismiss are
  unchanged).
- Job completion adds task history (actor type `agent`) and agent-sourced commit/pull request links; it never changes
  the task's status.
- The docs home and navigation add a *Remote orchestration* group.

### Compatibility
- Additive only: v0.1–v0.4 routes, reports, API keys, data and pages are unchanged. v0.5 data are new items in the
  existing `pml-platform` table (no new table, key schema or index; new sparse `gsi1` uses). The Orchestrator is a new,
  separate package; the reporting SDK and the existing reporting integration keep working.

### Safety defaults
- Account remote execution, account and project automatic dispatch, project execution and host execution are all
  **off**; enabling requires the typed confirmation `ENABLE REMOTE EXECUTION` and is audited. The Orchestrator starts in
  `monitoring` mode with `execution.enabled = false` and only the simulated provider enabled.
- Approval is required by default; prompt or execution changes invalidate approval.
- No command strings from the website, tasks, agent output or external systems; no `shell=True`; no provider
  permission-bypass options (they cannot be configured); no execution as root.
- No destructive Git commands, no force-push, uncommitted changes never discarded, owner worktrees never touched.
- Jobs that may have had side effects become Recovery Required and are never restarted automatically.
- Rules recommend by default; automatic mode only for notify, re-evaluate blocked tasks and flag jobs.
- Email notifications are not available.

### Not verified
- **No real host enrolled**: enrollment, heartbeats, claims and recovery were tested with an in-process fake host API,
  moto and temporary Git repositories, not against a deployed environment.
- **No real Claude Code or Codex run**: adapters are tested by building and validating argv lists and parsing sample
  output; flags were checked against the Claude Code documentation and the Codex CLI source code.
- **Copilot CLI flags unverified**: its documentation could not be reached; the adapter requires explicit opt-in and a
  locally written command template.
- **Amplify deployment not verified**: the Orchestrator API Lambda, scheduled maintenance functions, alarms and IAM were
  not exercised in a live AWS account.
- **No real Trello** account was used (unchanged from v0.4).
- `max_cost_usd` is recorded but not enforced; CPU/memory limits need systemd or a container.

## v0.4.0 — Task Management, Requirements and Integrations

### Added
- **Task Manager**: native per-project tasks (`TASK-n`) with type, priority, severity, subsystem, component,
  developer/agent/agent-group assignment, acceptance criteria with evidence, links to requirements, pull requests,
  commits, issues, defects, test cases and test plans, subtasks, labels, estimates, measured duration, milestone, due
  date, external references and metadata; edits with optimistic concurrency, immutable history and comments,
  duplicate, archive/restore, bulk operations (≤ 100 tasks), search/sort/filter, saved views and an account-wide task
  list.
- **Workflow**: the 15-status lifecycle (backlog … completed, cancelled, archived) with enforced transitions and a
  per-project policy that can only remove edges, relax completion, require acceptance criteria for QA, allow audited
  dependency overrides and set WIP limits. Only a signed-in user can verify or complete a task, and verification needs
  evidence for every acceptance criterion; agent reports, pull requests, merges and green workflows never verify.
- **Kanban board and views**: accessible drag and drop with a keyboard "Move to" alternative, live announcements,
  conflict-safe moves, WIP limits, presets (backlog, assigned, agent assignments, blocked, ready for QA, completed),
  responsive layouts, and a task dashboard with links to filtered views.
- **Requirements Manager**: `REQ-n` requirements (8 types, 10 statuses) with immutable versions, history, links to
  tasks, test cases, defects and repositories, a strict verification rule (verified tasks and passing linked tests;
  code alone never verifies) and traceability per requirement and as a project matrix with verdicts and explanations.
- **Milestones**: `MS-n` milestones with requirements, test plans, dependencies, completion criteria and an optional QA
  release candidate; explainable progress (null instead of invented percentages) and release readiness from the v0.3
  QA subsystem.
- **Dependency engine**: prerequisite, blocks and related edges, parent/child (5 levels), cross-project edges inside
  an account, bounded cycle detection, gating of development statuses, audited overrides and a dependency view.
- **Defect-to-task**: one corrective task per defect (conditional claim), built from the defect's reproduction data,
  failed test and evidence; retest recommendations from merged pull requests and automated results; explicit
  retest requests that move defects to ready for retest. Defects are never closed automatically.
- **GitHub association**: linked and detected (task key in branch, title or commit message) pull requests, commits,
  branches and issues from the synchronized GitHub store; copyable GitHub issue drafts.
- **Universal Integration Engine**: provider adapters behind one interface (connection, authentication, rotation,
  capability discovery, container discovery, initial/incremental/webhook/manual/scheduled synchronization, mapping,
  conflicts, retries, status, disconnect), explicit field ownership with user-resolved conflicts (no last-write-wins),
  loop prevention, duplicate and out-of-order event handling, sync runs and failure reporting.
- **Trello integration**: connect with API key, token and application secret (verified, stored in AWS Secrets Manager,
  never returned), board discovery and binding to projects, import of lists, cards, labels, comments, members and
  supported custom fields, list→status and label→priority/type mapping, signed webhooks (HEAD verification,
  HMAC-SHA1), rate-limit backoff, revocation handling and disconnect. Write capabilities (create/update/move card,
  progress, pull request and QA comments) are disabled by default and need explicit, audited, per-capability
  permission; nothing is ever deleted or archived.
- **GitHub Issues integration**: list synchronized issues with link state and import them as tasks (deduplicated),
  using the existing read-only GitHub App with no new permission.
- **API**: 40 Task Manager routes and 21 integration routes (Cognito) plus the public Trello webhook receiver
  (`HEAD|POST /v1/integrations/trello/webhooks/{connectionId}`); OpenAPI and REST reference updated.
- **Documentation**: Task Manager, Kanban, requirements, milestones, dependencies, defect-to-task, security,
  troubleshooting, costs and owner QA guides (`docs/work/`), integration guides (`docs/integrations/`), all on the
  public docs site under `/docs/tasks` and `/docs/integrations`; ADRs 0019–0023; v0.4 sections in entities, database
  and security docs; importable owner QA test plans QA-V04-01 … QA-V04-05 (`docs/work/owner-qa-plans.json`, imported
  manually, never seeded).

### Changed
- The main navigation adds **Requirements**, **Tasks** and **Integrations**.
- QA defects gain an additive `corrective_task_id`; defect pages link to their corrective task.
- The docs home lists the task and integration guides; the docs navigation has two new groups.

### Compatibility
- Additive only: v0.1–v0.3 reports, API keys, dashboard and QA endpoints and data are unchanged. Work and integration
  data are new items in the existing `pml-platform` table (no new table, key schema or index); `gsi1` gains two sparse
  uses. Integrations add a queue with DLQ, Lambdas and per-connection secrets that stay idle until a Trello connection
  is created.

### Not verified
- **Real Trello account not verified**: the Trello adapter was built against the official Trello REST documentation
  and tested against an offline fake Trello; connecting a real account, real webhook delivery and real rate limits
  must be checked with `docs/work/owner-qa-checklist.md` (section 6) and plan QA-V04-03.
- **Amplify deployment not verified**: no live AWS deployment of v0.4 (integration queue, webhook Lambda, Secrets
  Manager permissions, scheduled reconciliation) was exercised by this change.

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
