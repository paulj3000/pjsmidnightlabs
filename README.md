# Pjs Midnight Labs — Agent Monitoring Platform (V2)

A secure, multi-tenant, serverless platform where people create an account, generate an API key, and let any
application, script or AI agent report what it is doing with one HTTP call:

```bash
curl -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","message":"Started PJS-142","status":"in_progress","data":{"project":"PJS"}}'
# → 202 {"success":true,"message_id":"01J...","status":"accepted"}
```

The dashboard (React SPA on Amplify Hosting, Cognito sign-in) shows agents, latest status, message history, filters
and search, and updates live over a WebSocket (falling back to polling every 60 seconds). Each account only ever sees
its own data.

**v0.2 — project management and GitHub integration** adds:

- **Projects** — create, edit and archive projects with owner-set statuses (never inferred), links, settings and
  metadata; link repositories and agents; per-project tabs for agents, repositories, branches, pull requests,
  issues, builds, activity and settings.
- **GitHub** — a read-only GitHub App (no personal access tokens): connect, choose repositories, sync, signed
  webhooks with idempotent processing, a dead-letter queue, scheduled reconciliation and clean revocation.
  Anything not known from GitHub is shown as unknown.
- **Agents** — optional heartbeats and git/assignment context; an agent's *reported status* is kept separate from
  its *connectivity* (online / delayed / offline / unknown). v0.1 reports keep working unchanged.
- **Correlation** — agent reports are matched to repositories, branches, pull requests and builds, with warnings
  (heartbeat lost, failing checks, merge conflicts, reviews waiting, completed without a push, inactive
  branches, …).
- **Activity** — one timeline for agent, GitHub and project events with filters and pagination (heartbeats do not
  flood it), plus an audit log.

```bash
# v0.2 report with context, and a heartbeat
curl -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","message":"Implementing login","status":"working",
       "assignment":"PJS-142","git":{"repository":"my-org/web","branch":"feature/login","pull_request":12}}'
curl -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","event":"heartbeat"}'
```

**v0.3 — QA Manager** adds a quality-assurance workspace per project:

- **Test plans and cases** — versioned test cases with steps, tags and links to requirements, issues and source
  paths; JSON/CSV import and export; plans that pin case versions.
- **Manual execution** — runs with step-by-step results, notes and evidence, finalization and audited corrections.
- **Defects** — `DEF-n` keys, a fixed status workflow with optional verification before closing, retests from
  executions, GitHub issue drafts and correlation with synchronised pull requests and commits.
- **Evidence** — screenshots, videos, logs, JSON/CSV, PDFs and archives uploaded straight to a private S3 bucket through short-lived
  pre-signed URLs, with type, size and content checks.
- **Automated results** — CI pipelines and agents send JSON or JUnit reports to `POST /v1/qa/reports` with an API key;
  reports are queued, processed asynchronously and trended per suite. The outcome comes from the test results, never
  from the workflow conclusion.
- **Regression selection and release readiness** — rules map changed files to cases and propose regression plans;
  release candidates are assessed against configurable gates and approved or rejected by people.
- **Notifications inbox and live updates** — warnings move from the dashboard into a dismissible inbox; open pages
  refresh within about a second when something changes.

```bash
# v0.3 automated test report (JUnit XML or JSON results)
curl -X POST "${PML_API_URL%/v1/report}/v1/qa/reports" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"suite":"unit","project_id":"prj_…","results":[{"name":"test_login","status":"passed"}]}'
```

**v0.5 — development operations and remote orchestration** adds:

- **Host Manager** — enroll your own Linux, WSL or EC2 machines with short-lived single-use tokens; host-scoped
  credentials with rotation and revocation; heartbeats, computed status, resources and an infrastructure dashboard.
- **Orchestrator** (`orchestrator/`, `pml-orchestrator`) — a standard-library Python service that only makes outbound
  HTTPS requests (no inbound ports, SSH or AWS credentials), runs approved jobs in isolated Git worktrees through
  Claude Code, Codex CLI, OpenCode (v0.6, disabled by default, locked down), custom local adapters or a simulated
  provider, with systemd units for Linux and WSL.
- **Execution jobs** — jobs from tasks with deterministic prompt templates, approval bound to the prompt hash,
  deterministic dispatch, atomic claims with leases and fencing, cancellation, retries, Recovery Required for
  uncertain outcomes, and a log viewer.
- **Workflow rules and notifications** — a fixed rule catalogue that recommends by default, and stored,
  deduplicated notifications. A project command center brings it all together.

Everything is **off by default**: account, project, host and the local configuration must each enable execution, and
the website never sends a command.

```bash
pml-orchestrator register --token-stdin     # paste the one-time enrollment token from Infrastructure → Add host
pml-orchestrator doctor && pml-orchestrator start
```

**v0.6 — AI Project Manager** adds a shared AI Engine and advisory AI features, all **off by default**:

- **Shared AI Engine** — one place that talks to AI providers (Amazon Bedrock, OpenAI; Anthropic, Google Gemini,
  Azure OpenAI and OpenAI-compatible adapters not yet verified against the real services; a Simulated provider for
  CI, local development and demos), with credentials only in Secrets Manager, required daily and monthly budgets with
  atomic reservations, tenant-scoped redacted context with source references, a per-project knowledge base and
  schema-validated output.
- **AI Project Manager** — project status, portfolio, prioritization, requirements, development planning, risks and
  reports (scheduled reports opt-in); **agent coordination** — agent assignments, development prompts, multi-agent
  plans and execution monitoring; the **AI Command Center** for questions in plain language.
- **Recommendation Center** — everything AI proposes is a recommendation. Advisory mode (default) never applies
  anything; in Assisted or Policy mode a person approves an action bound to its exact content and target versions.
  AI never executes, approves or dispatches jobs: execution stays behind the Orchestrator's approvals, WIP limits,
  budgets and emergency stop.
- **OpenCode runtime** for the Orchestrator, disabled by default and locked down.

**v0.7 — AI QA Manager and AI Code Review** builds on the same engine, also **off by default** and advisory only:

- **AI QA Manager** (`/ai/qa`) — test plan and test case generation, a manual QA assistant, visual QA (opt-in per
  project, evidence metadata only), regression, coverage, defect and automated test failure analysis. AI never
  records a test result: approved proposals create **draft** cases and plans; defects are never changed by AI.
- **AI Code Review** (`/ai/review`) — code, security and architecture reviews of one exact commit of a linked
  repository, with every source reference checked against a stored snapshot, incremental reviews, a person-only
  finding workflow and corrective-work proposals. Deployed reviews use supplied diffs (the GitHub source is
  unavailable to the AI API in v0.7); **nothing is posted to GitHub** and reviews never start automatically.
- **AI release readiness** — an advisory analysis next to the QA Manager's deterministic gates, never more permissive
  than the gates and never a formal approval (`formal_approval: false`).

**Stack:** React 19 · TypeScript · Vite · React Router · Amazon Cognito · API Gateway (HTTP API) · Lambda (Python 3.13,
arm64) · SQS + DLQ · DynamoDB · AWS Amplify Gen 2 (CDK) · Tailwind CSS · CloudWatch · GitHub Actions CI.

## Quick start (local, no AWS)

```bash
make install
make dev            # http://localhost:5173 — mock sign-in (confirmation code 123456), local API on :8787
                    # includes an offline fake GitHub: "Connect GitHub" installs a demo App with demo-org repos
make check          # lint, unit tests, template validation, production build
make test-e2e       # Playwright
PML_ENVIRONMENT=local python scripts/seed_qa_samples.py --email you@example.com   # sample QA data (local API only)
```

## Documentation

| Topic | Link |
| --- | --- |
| Architecture & ADRs | [docs/architecture/overview.md](docs/architecture/overview.md), [database](docs/architecture/database.md), [entities](docs/architecture/entities.md), [designs](docs/architecture/designs.md), [ADRs](docs/architecture/adr/) |
| REST API / OpenAPI | [docs/api/rest-api.md](docs/api/rest-api.md), [docs/api/openapi.yaml](docs/api/openapi.yaml), [sample payloads](docs/api/sample-payloads.md) |
| GitHub App | [setup & permissions](docs/github/github-app-setup.md), [webhooks](docs/github/webhooks.md), [testing with a real App](docs/github/testing-with-a-real-github-app.md) |
| Python SDK | [docs/sdk/python.md](docs/sdk/python.md) |
| Remote orchestration (v0.5) | [overview](docs/orchestrator/overview.md), [installation](docs/orchestrator/installation.md), [Linux/systemd](docs/orchestrator/linux-systemd.md), [WSL](docs/orchestrator/windows-wsl.md), [EC2](docs/orchestrator/aws-ec2.md), [Claude Code](docs/orchestrator/claude-code.md), [Codex](docs/orchestrator/codex.md), [OpenCode](docs/orchestrator/opencode.md), [jobs and approvals](docs/orchestrator/jobs-and-approvals.md), [worktrees](docs/orchestrator/worktrees.md), [rules](docs/orchestrator/rules-and-recommendations.md), [notifications](docs/orchestrator/notifications.md), [emergency shutdown](docs/orchestrator/emergency-shutdown.md), [threat model](docs/orchestrator/threat-model.md), [security](docs/orchestrator/security.md), [troubleshooting](docs/orchestrator/troubleshooting.md), [costs](docs/orchestrator/costs.md), [migration](docs/orchestrator/migration.md), [samples](docs/orchestrator/samples.md), [API contract](docs/orchestrator/api-contract.md), [owner QA checklist](docs/orchestrator/owner-qa-checklist.md), [owner QA test plans](docs/orchestrator/owner-qa-plans.md), [package README](orchestrator/README.md) |
| v0.5.1: security, reliability, production readiness | [owner decisions (ADR-0029)](docs/architecture/adr/0029-v051-owner-decisions.md), [budgets](docs/orchestrator/budgets.md), [runtime safety](docs/orchestrator/runtime-safety.md), [concurrency](docs/orchestrator/concurrency.md), [WIP limits](docs/work/wip-limits.md), [task branches](docs/work/branches.md), [email notifications](docs/notifications/email.md), [readiness page](docs/operations/readiness.md), [installer platforms](docs/orchestrator/install-platforms.md), [upgrade and uninstall](docs/orchestrator/upgrade-and-uninstall.md), [deployment verification](docs/deployment/verification-v0.5.1.md), [Orchestrator pilot](docs/orchestrator/pilot-v0.5.1.md), [Trello pilot](docs/integrations/trello-pilot-v0.5.1.md), [consolidated owner QA](docs/qa/v0.5.1-owner-qa.md), [architecture review](docs/architecture/review-v0.5.1.md), [AI context interfaces (v0.6 preparation)](docs/architecture/ai-context-interfaces.md) |
| v0.5.2: modular infrastructure and scalability | [modular infrastructure](docs/architecture/modular-infrastructure.md), [infrastructure inventory](docs/architecture/infrastructure-inventory.md), ADRs [0030](docs/architecture/adr/0030-modular-infrastructure.md)–[0036](docs/architecture/adr/0036-ai-infrastructure-foundation.md), [v0.6/v0.7 infrastructure requirements](docs/architecture/v0.6-v0.7-infrastructure.md), [CSP enforcement plan](docs/operations/csp-enforcement.md), [v0.5.2 owner QA](docs/qa/v0.5.2-owner-qa.md) |
| v0.6: AI Project Manager and shared AI Engine | [AI overview](docs/ai/README.md), [AI Engine contract](docs/architecture/ai-engine-contract.md), [providers](docs/ai/providers.md), [credentials](docs/ai/credentials.md), [routing](docs/ai/routing.md), [budgets](docs/ai/budgets.md), [context and knowledge](docs/ai/context-and-knowledge.md), [security](docs/ai/security.md), [evaluation](docs/ai/evaluation.md), [operations](docs/ai/operations.md), [Command Center](docs/ai/command-center.md), [Recommendation Center](docs/ai/recommendations.md), [operating modes](docs/ai/operating-modes.md), [agent coordination](docs/ai/agent-coordination.md), [AI Project Manager](docs/ai/project-manager.md), [production defaults](docs/ai/production-defaults.md), [data privacy](docs/ai/privacy.md), [AI pilot](docs/ai/pilot.md), [ADR-0037](docs/architecture/adr/0037-ai-engine-architecture-and-safety-model.md), [OpenCode](docs/orchestrator/opencode.md), [v0.6 owner QA](docs/qa/v0.6-owner-qa.md) |
| v0.7: AI QA Manager and AI Code Review | [AI QA Manager](docs/ai/qa-manager.md), [test generation](docs/ai/qa-test-generation.md), [visual QA](docs/ai/qa-visual.md), [QA analyses](docs/ai/qa-analysis.md), [AI Code Review](docs/ai/code-review.md), [findings](docs/ai/code-review-findings.md), [reports and workflows](docs/ai/code-review-workflows.md), [release readiness](docs/ai/release-readiness.md), [ADR-0038](docs/architecture/adr/0038-ai-qa-and-code-review-safety-model.md), [v0.7 owner QA](docs/qa/v0.7-owner-qa.md) |
| Reporting integration for existing orchestrators | [docs/orchestrator/integration-guide.md](docs/orchestrator/integration-guide.md) |
| Local development | [docs/engineering/local-development.md](docs/engineering/local-development.md) |
| Deployment (Amplify Gen 2, costs) | [docs/deployment/amplify.md](docs/deployment/amplify.md), [cost-estimate.md](docs/deployment/cost-estimate.md) |
| Security | [docs/security/security.md](docs/security/security.md) |
| Operations | [monitoring](docs/operations/monitoring.md), [troubleshooting](docs/operations/troubleshooting.md) |
| Legacy S3 reports | [docs/migration/legacy-s3.md](docs/migration/legacy-s3.md) |
| Task Manager, requirements, milestones (v0.4) | [task manager](docs/work/task-manager.md), [Kanban](docs/work/kanban.md), [requirements](docs/work/requirements.md), [milestones](docs/work/milestones.md), [dependencies](docs/work/dependencies.md), [defect-to-task](docs/work/defect-to-task.md), [security](docs/work/security.md), [costs](docs/work/costs.md), [owner QA checklist](docs/work/owner-qa-checklist.md), [owner QA test plans](docs/work/owner-qa-plans.md) |
| Integrations (v0.4) | [overview](docs/integrations/overview.md), [Trello setup](docs/integrations/trello.md), [GitHub Issues](docs/integrations/github-issues.md), [synchronization policies](docs/integrations/synchronization-policies.md) |
| QA Manager (v0.3) | [overview](docs/qa-manager/overview.md), [automated results](docs/qa-manager/automated-results.md), [GitHub Actions](docs/qa-manager/github-actions.md), [security](docs/qa-manager/security.md), [infrastructure](docs/qa-manager/infrastructure.md), [owner QA checklist](docs/qa-manager/owner-qa-checklist.md), [self-test plan](docs/qa-manager/self-test-plan.md) |
| Owner QA checklist, QA integration | [docs/qa/owner-qa-checklist.md](docs/qa/owner-qa-checklist.md), [docs/qa/qa-integration.md](docs/qa/qa-integration.md) |
| Changes | [CHANGELOG.md](CHANGELOG.md) |
| Plan & progress | [docs/engineering/development-plan.md](docs/engineering/development-plan.md) |

## Repository layout

```
backend/      Lambda code (shared, authorizer, ingestion, processor, dashboard, accounts, api_keys, projects, github,
              correlation, activity, qa, notifications, realtime, work, integrations, execution, hosts, orchestrator_api, rules,
              context, ai_api, ai_engine, ai_features) + tests (backend/tests/fake_github.py is an offline GitHub for tests/local dev)
frontend/     React SPA (src/, e2e/)
sdk/python/   pjsmidnightlabs reporting SDK
orchestrator/ pml-orchestrator host service (Python, standard library), systemd unit, optional Dockerfile
scripts/      local_api.py (local dev server), migrate_s3_reports.py, seed_qa_samples.py (local QA sample data)
deploy/       Amplify rewrites and security headers
docs/         documentation
legacy/       V1 static site and read-only S3 reports Lambda (reference only, not deployed by V2)
amplify/      Amplify Gen 2 backend (Cognito + CDK resources)   amplify.yml  Amplify build (backend, then site)
```

## Status

Deployed by AWS Amplify: every push to `main` deploys the backend (`amplify/`) and then the website, the same way as
naughtychess ([docs/deployment/amplify.md](docs/deployment/amplify.md)). Existing S3 reports are preserved and untouched.

v0.2 resources are additive (a new `pml-platform` table, a GitHub queue and DLQ, a Secrets Manager secret, three
GitHub Lambdas, routes and alarms). GitHub features stay inactive until the GitHub App is registered and its
credentials are stored ([docs/github/github-app-setup.md](docs/github/github-app-setup.md)). Live AWS deployment and
a live GitHub App have not been verified by the automated tests; see the owner QA checklist.

v0.3 resources are additive as well (a QA reports queue and DLQ, a private QA evidence bucket, QA ingestion and
processor Lambdas, a WebSocket API with its Lambda, routes and alarms); see
[docs/qa-manager/infrastructure.md](docs/qa-manager/infrastructure.md). They have not been verified against a live AWS
deployment; see the [QA Manager owner checklist](docs/qa-manager/owner-qa-checklist.md).

v0.4 adds the Task Manager (tasks, Kanban board, requirements with traceability, milestones, dependencies,
defect-to-task) and the Universal Integration Engine (Trello, GitHub Issues). Task data lives in the existing
`pml-platform` table (no new table); integrations add a sync queue with DLQ, webhook/processor/reconcile Lambdas and
one Secrets Manager secret per Trello connection. External writes are disabled by default and GitHub stays read-only.
A real Trello account and the Amplify deployment have not been verified by the automated tests; see the
[v0.4 owner checklist](docs/work/owner-qa-checklist.md) and [Trello setup](docs/integrations/trello.md).

v0.5 adds remote orchestration: the Host Manager, the outbound-only Orchestrator (`orchestrator/`), execution jobs
with approvals, leases and fencing, workflow rules and stored notifications. Data lives in the existing
`pml-platform` table (no new table); the infrastructure adds the Orchestrator API Lambda and two every-minute
maintenance functions ([costs](docs/orchestrator/costs.md)). **Remote execution, automatic dispatch, project
execution and host execution are all disabled by default**, and deploying v0.5 enables none of them. Automated tests
use a simulated provider, an in-process fake host API and mocked AWS: no real host was enrolled against a deployed
environment, no real Claude Code or Codex run was performed, Copilot CLI flags are unverified, and the Amplify
deployment was not verified; see the [v0.5 owner checklist](docs/orchestrator/owner-qa-checklist.md).

v0.5.1 (security, reliability and production readiness) adds no new table or subsystem. It adds: budgets with atomic reservations and honest cost kinds; real concurrency tests against DynamoDB Local; disconnected-host safety (local watchdog, offline bound, process-tree termination); local resource limits reported per limit; reliable workflow rules (transactional outbox, retries, dead letters); enforced WIP limits; task-branch associations; provider authentication and capability reporting; SDK 2.1.0 structured context; optional SES email notifications (**off by default**); a readiness page; a user-level installer; a deployment verification report; Orchestrator and Trello pilot procedures; and a consolidated owner QA checklist with 60 importable cases. The header shows the inbox icon to the left of the avatar, and pages update live without a manual refresh button. Owner decisions are enforced: no execution of agent jobs as root (simulated jobs included, no bypass; non-root user `pmlsim` for root-only sandboxes and demos), simulated prompt echo only for synthetic data, and integration secrets under `pjsmidnightlabs/<env>/integrations/*` ([ADR-0029](docs/architecture/adr/0029-v051-owner-decisions.md)). Remote execution, automatic dispatch and external writes stay off by default. **Verification level:** automated tests only (moto, DynamoDB Local, fake GitHub and Trello, a simulated provider). No real AWS, real provider or real remote-host verification was performed. The Amplify deployment of v0.5.1 is unverified, and the owner QA items are all *Not run* ([v0.5.1 owner QA](docs/qa/v0.5.1-owner-qa.md), [changelog](CHANGELOG.md)).

v0.5.2 (modular infrastructure and scalability) changes infrastructure only; every existing resource, URL, webhook and
contract is preserved. The `pml` stack is frozen for identity, and new capabilities go into new Amplify-managed nested
stacks. The first one is `ai`: a separate AI API (`GET /v1/ai/health`, `GET /v1/ai/status`) on the shared Cognito
session, an AI request queue and DLQ, an AI worker that is off by default, a permissions boundary, and the credential
namespace `pjsmidnightlabs/<env>/ai/*`. **No AI provider is called, and no paid AI call exists.** It also adds
`custom.services` (one URL per service) for the website, the Cognito group `platform-operators` for the readiness
page's infrastructure section, a capacity gate (warn 70 %, high 80 %, block 90 %, temporary baseline exceptions for
`pml` at 461 of 500 resources and 271 of 300 routes), and a template diff guard that fails CI on any deletion or
replacement of a stateful resource ([modular infrastructure](docs/architecture/modular-infrastructure.md)).
**Verification level:** synthesized CloudFormation templates and automated tests only (CDK assertions, capacity gate,
diff guard, pytest with moto, Vitest). All resource and route counts are **synthesized**, not read from AWS. The AWS
credentials available to this work are denied on the production account, so neither the Amplify deployment nor any
deployed resource was verified. The owner QA items are all *Not run* ([v0.5.2 owner QA](docs/qa/v0.5.2-owner-qa.md)).

v0.6 (AI Project Manager) adds the shared AI Engine, the AI Project Manager, agent coordination, the Recommendation
Center, the AI Command Center and the native OpenCode runtime. Everything AI lives in the `ai` stack behind the AI API;
the `pml` stack only gains two outputs. **All of it is off by default**: `PML_AI_ENABLED`, `PML_AI_BEDROCK_ENABLED`
and `PML_AI_SCHEDULED_REPORTS_ENABLED` default to false, each account must turn AI on, allow a provider after
acknowledging its data handling and set daily and monthly budgets, and the operating mode defaults to Advisory
([production defaults](docs/ai/production-defaults.md)). **Verification level:** automated tests only. The Simulated
provider is tested end to end; the Bedrock and OpenAI adapters only against the SDK service models and recorded
responses; the other adapters only with mocked HTTP. **No real AI provider request was made during development**,
OpenCode was tested with fake binaries only, and no AWS deployment of v0.6 was verified. The owner QA items are all
*Not run* ([v0.6 owner QA](docs/qa/v0.6-owner-qa.md)); real-provider verification is the owner-authorized
[AI pilot](docs/ai/pilot.md) ([changelog](CHANGELOG.md)).

v0.7 (AI QA Manager and AI Code Review) adds features and routes to the same AI API, with no new stack, resource or
environment variable. Visual QA is off and opt-in per project; reviews start only on request; the GitHub review source
is unavailable to the AI API in deployed environments (`409 review_source_unavailable`, use supplied diffs); nothing is
posted to GitHub; AI release readiness is advisory with `formal_approval: false`. **Verification level:** automated
tests with the Simulated provider and the fake GitHub only; **no real AI provider request was made during
development** and no AWS deployment of v0.7 was verified. The owner QA items are all *Not run*
([v0.7 owner QA](docs/qa/v0.7-owner-qa.md)).
