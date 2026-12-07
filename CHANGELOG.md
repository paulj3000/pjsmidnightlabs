# Changelog

All notable changes to this project are documented here. Versions follow the product release names.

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
