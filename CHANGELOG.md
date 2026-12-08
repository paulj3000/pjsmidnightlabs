# Changelog

All notable changes to this project are documented here. Versions follow the product release names.

## v0.7 (unreleased) — AI QA Manager, AI Code Review and AI release readiness

> **Verification level.** Automated tests only, all with the **Simulated** provider (backend tests, evaluation
> datasets, frontend tests and Playwright against the local API); the GitHub review source was tested only with the
> fake GitHub. **No real AI provider request was made during development** and **no AWS deployment of v0.7 was
> verified.** Simulated results prove the platform's controls, not model quality. The owner QA items are all *Not run*
> ([v0.7 owner QA](docs/qa/v0.7-owner-qa.md)); real-provider verification is part of the owner-authorized
> [AI pilot](docs/ai/pilot.md).

### Added
- **AI QA Manager** ([docs](docs/ai/qa-manager.md)) at `/ai/qa`, on the shared AI Engine: QA manager report, test
  plan and test case generation ([docs](docs/ai/qa-test-generation.md)), manual QA assistant (prepare, observe,
  report issue, retest), visual QA ([docs](docs/ai/qa-visual.md)), regression, coverage, defect and automated test
  failure analysis ([docs](docs/ai/qa-analysis.md)). Dashboard that keeps measured QA facts apart from AI findings.
  AI never records a test result: applied proposals create **draft** cases (`ai-generated`, `needs-review`, no result)
  and draft plans through the QA Manager's own code; defects are never transitioned by AI; test-weakening proposals
  are flagged for test-integrity review.
- **Visual QA** off by default and opt-in **per project** (`GET`/`PUT /v1/ai/qa/settings`): evidence **metadata
  only** (no image bytes, URLs or object keys), tester notes only by opt-in, external providers refused unless
  allowed.
- **AI Code Review Manager** ([docs](docs/ai/code-review.md), [findings](docs/ai/code-review-findings.md),
  [workflows](docs/ai/code-review-workflows.md)) at `/ai/review`: code, security and architecture reviews of one
  exact commit of a repository tracked by the account and linked to the project; server-side snapshots (redacted,
  bounded) as the ground truth for every source reference; unverified references flagged, never shown as valid;
  incremental reviews that never resolve findings; a person-only finding workflow with reasons and evidence; security
  findings suspected until confirmed with evidence; corrective task, QA plan and defect proposals through the
  Recommendation Center; Markdown/JSON reports; independent verification ledger; 21-stage lifecycle and twelve
  workflow templates (guidance only). **Sources:** supplied diffs/files; the read-only GitHub source answers
  `409 review_source_unavailable` in deployed environments (the AI functions have no GitHub App credentials).
  **Nothing is posted to GitHub**; reviews never start automatically.
- **AI release readiness** ([docs](docs/ai/release-readiness.md)): an advisory analysis next to the QA Manager's
  deterministic gates, clamped so it is never more permissive than the gates; `formal_approval` is always `false`;
  no approval, assessment or release-candidate change is recorded by AI.
- **API:** 3 AI QA routes and 12 code review/readiness routes on the AI API (`amplify/ai/resources.ts`
  `AI_ROUTES`, `docs/api/openapi.yaml`); QA analyses run through `POST /v1/ai/runs`. Two executors on the existing
  `qa_plan` kind (`create_test_cases`, `create_plan_with_cases`); no new recommendation kind; engine contract
  unchanged (`CONTRACT_VERSION` "1", additive change log).
- **Evaluation:** `qa_features` (22 cases) and `review_features` (15 cases) datasets with prompt-injection canaries
  for every feature, run against the Simulated provider in CI with network access blocked.
- **Documentation:** [v0.7 owner QA](docs/qa/v0.7-owner-qa.md) QA-V07-01 … QA-V07-12 (26 cases, importable
  `docs/qa/v0.7-owner-qa-plans.json`, all *Not run*, one paid real-provider case gated by the pilot);
  [ADR-0038](docs/architecture/adr/0038-ai-qa-and-code-review-safety-model.md); v0.7 sections in the
  [production defaults](docs/ai/production-defaults.md), [data privacy](docs/ai/privacy.md) and
  [AI pilot](docs/ai/pilot.md) (steps 9–11).
- **Tests:** backend feature, apply, review, release and evaluation tests; frontend tests for every AI QA and code
  review page; Playwright `frontend/e2e/ai-qa-review.spec.ts` (AI QA Manager and Code Review against the local API with
  the Simulated provider); `backend/tests/test_owner_qa_plans.py` imports the v0.6 and v0.7 owner QA plans through
  the QA Manager's importer.

### Changed
- The readiness page's *Required owner QA* component links the v0.7 owner QA checklist
  (`/docs/operations/owner-qa-v0.7`).

### Fixed (independent security review before merge)
- Code review snapshots are bounded in UTF-8 bytes per stored record and validated before the first write
  (`413 review_file_too_large`); a failed write leaves no partial snapshot.
- AI Engine: the stored run body is bounded in UTF-8 bytes with an explicit truncation marker; a run whose record
  cannot be stored is finalized as `failed` (`ai_storage_error`) and releases its in-flight slot instead of staying
  `running` (this also affects v0.6 features).
- Review file paths with ``? # % ` < >`` are refused and GitHub content paths are URL-quoted, so a path cannot select
  another ref; file paths are escaped in Markdown reports and copied comments.
- AI-drafted test cases link only requirements that were in the run's context and belong to the project.
- Tester evidence descriptions reach any QA feature's context only with `visual_qa_include_notes` (default off).
- Repeated proposals for the same finding and kind return the open recommendation (`200`, `existing: true`).

### Not in this version
- No image content for visual QA (the engine has no image channel); no GitHub source for reviews in deployed
  environments; no automatic reviews; no posting to GitHub; no custom workflow templates or verification policies;
  no stored report history; AI-created cases are not linked into the created plan automatically; coverage reports
  are pasted, not ingested; no delete endpoint for reviews (they expire after 180 days).

## v0.6 (unreleased) — AI Project Manager, shared AI Engine and native OpenCode runtime

> **Verification level.** Automated tests only. The **Simulated** provider is tested end to end (API, worker, features,
> Recommendation Center, Command Center, scheduler, frontend and Playwright against the local API). The **Amazon
> Bedrock** and **OpenAI** adapters are verified only against the SDK service models (botocore Stubber) and recorded
> responses; the **Anthropic, Google Gemini, Azure OpenAI and OpenAI-compatible** adapters only with mocked HTTP and
> are unverified against the real services. **No real AI provider request was made during development.** OpenCode was
> tested with fake 1.x/2.x binaries only; no real OpenCode run against a real model was performed. **No AWS
> deployment of v0.6 was verified.** The owner QA items are all *Not run* ([v0.6 owner QA](docs/qa/v0.6-owner-qa.md));
> real-provider verification is the separate, owner-authorized [AI pilot](docs/ai/pilot.md).

### Added
- **Shared AI Engine** (`backend/ai_engine`, [docs](docs/ai/README.md), [contract](docs/architecture/ai-engine-contract.md),
  [ADR-0037](docs/architecture/adr/0037-ai-engine-architecture-and-safety-model.md)): feature registration with
  strict input/output schemas and versioned prompts; asynchronous runs (AI API enqueues, AI worker executes);
  provider adapters for Amazon Bedrock (Converse, IAM role, `us.` profiles), OpenAI (Responses API, `store: false`),
  Anthropic, Google Gemini, Azure OpenAI and OpenAI-compatible endpoints, plus a deterministic **Simulated** provider
  that is never used implicitly and is always labelled *Simulated*; model routing by route class with an explicit
  fallback policy; a model and price catalog with sources and read dates (owner-editable); tenant-scoped, redacted,
  size-budgeted context with provenance; a per-project knowledge base; untrusted-data prompt envelopes; no tools;
  schema and evidence validation with one repair; run records, usage records and audit events without prompt text.
- **Credentials** only in Secrets Manager (`pjsmidnightlabs/<env>/ai/<account_id>/<provider>`), masked status,
  immediate deletion; the AI API can write but never read secret values ([credentials](docs/ai/credentials.md)).
- **Budgets** ([docs](docs/ai/budgets.md)): daily and monthly limits required before any paid call, per-request caps,
  feature/provider/project limits, atomic reservations settled exactly once, `budget.warning`/`budget.exhausted`
  notifications, estimated costs.
- **AI Project Manager** ([docs](docs/ai/project-manager.md)): project status, cross-project portfolio, task
  prioritization, requirements generation, development planning, risk and dependency analysis, daily/weekly reports;
  dashboard at `/ai/pm`; **scheduled reports** opt-in at platform (`PML_AI_SCHEDULED_REPORTS_ENABLED`, default off;
  no schedule resources while off) and account level.
- **Agent coordination** ([docs](docs/ai/agent-coordination.md)): agent coordinator, development prompt generator
  (prompts are data, never executed), multi-agent planning and execution monitoring.
- **Recommendation Center** ([docs](docs/ai/recommendations.md)) and **operating modes**
  ([docs](docs/ai/operating-modes.md)): every AI proposal is a recommendation with preview, evidence, risks and
  impact; approval bound to a hash of the action and target versions; stale targets supersede; typed confirmation for
  high impact; Advisory (default), Assisted and Policy (three low-impact auto-apply rules only). Applying uses the
  existing code paths; execution jobs are created only as drafts; external writes are refused.
- **AI Command Center** ([docs](docs/ai/command-center.md)) at `/ai`: questions routed to registered analyses with
  deterministic rules; execution requests refused; searchable, exportable, deletable conversations.
- **AI navigation group**, AI usage page and AI settings (general, providers, routing, budgets, knowledge base).
- **Evaluation** ([docs](docs/ai/evaluation.md)): versioned datasets (engine core, PM features, coordination) run
  against the Simulated provider in CI; an opt-in, capped real-provider runner that refuses to run in CI.
- **OpenCode runtime** (`opencode`, template `opencode_run`; [docs](docs/orchestrator/opencode.md)), **disabled by
  default**: runs only when enabled in the host's Orchestrator config and selected in an agent profile. OpenCode 2.x
  2.2.6 to below 3.0.0 (verified 2.4.5, `--standalone` private server, full lockdown); 1.x only with `allow_v1`
  (1.19.6+, reduced lockdown). Every job runs in a private HOME/XDG/TMPDIR with a generated deny-by-default
  configuration; repository configuration, AGENTS.md/CLAUDE.md, plugins, MCP, skills, sharing, auto-update and the
  hosted free models are disabled; `--auto` is never used; credentials come only from the host's environment for the
  selected model provider. Tokens and an estimated cost (models.dev pricing) are reported per step and budgets are
  enforced by the Orchestrator; unsupported controls are reported, never ignored.
- **Runtime vs model provider:** agent profiles and jobs expose `runtime` and `model_provider` (anthropic, openai,
  google, bedrock, openrouter, ollama, other; configured or derived) next to `model`. Backward compatible: `provider`
  is unchanged. Hosts report OpenCode version, compatibility, lockdown level and unsupported controls.
- **Documentation:** [production defaults](docs/ai/production-defaults.md) (every default with the code and test that
  enforce it), [data privacy](docs/ai/privacy.md), [controlled AI pilot](docs/ai/pilot.md),
  [ADR-0037](docs/architecture/adr/0037-ai-engine-architecture-and-safety-model.md), and the
  [v0.6 owner QA](docs/qa/v0.6-owner-qa.md) QA-V06-01 … QA-V06-13 with 25 importable cases
  (`docs/qa/v0.6-owner-qa-plans.json`, validated with the QA Manager importer against moto: 25 created, 0 skipped).
  All registered in the docs center.

### Changed
- AI API routes and resources stay in the `ai` stack and on the AI API; the `pml` stack gains only the two outputs the
  AI worker needs (agents table name and ARN).
- Local development: `python scripts/local_api.py --ai` serves every AI route with the Simulated provider.

### Safety defaults
- AI off at the platform (`PML_AI_ENABLED=false`, worker event source mapping disabled) and per account; Bedrock off
  (`PML_AI_BEDROCK_ENABLED=false`); scheduled reports off; Advisory mode; no provider allowed; external writes off;
  OpenCode off. AI never executes, approves or dispatches jobs. Details and tests:
  [production defaults](docs/ai/production-defaults.md).

### Known limitations
- No real provider, AWS deployment or real OpenCode run verified (see the verification level above).
- Terminal recommendations are not expired by DynamoDB TTL yet (the code sets `ttl_epoch`, the table's TTL attribute is
  `expires_at`); there is no delete endpoint for runs or recommendations ([privacy](docs/ai/privacy.md)).
- Some account defaults are enforced in code without a test that reads the untouched default
  ([list](docs/ai/production-defaults.md#defaults-without-a-test-open-items)).
- Provider failure-rate and spend alarms are not emitted yet; spend is enforced by budgets.

## v0.5.2 — Modular Infrastructure and Scalability

Infrastructure only. Every existing resource, URL, webhook, output key and API contract is preserved.

> **Verification level.** Synthesized CloudFormation templates and automated tests only (CDK assertions, the capacity
> gate, the template diff guard, pytest with moto, Vitest, Playwright against the local API). All resource and route
> counts below are **synthesized** from `amplify/backend.ts`, not read from AWS. The available AWS credentials are
> denied on the production account, so the Amplify deployment, the deployed stacks and the live endpoints are
> **unverified**. The owner QA items are all *Not run* ([v0.5.2 owner QA](docs/qa/v0.5.2-owner-qa.md)).

### Added
- **`ai` nested stack** (Amplify-managed, `amplify/ai/`): its own **AI HTTP API** with `GET /v1/ai/health`
  (data-free) and `GET /v1/ai/status` (Cognito JWT on the shared user pool, account-scoped, reports AI disabled and no
  providers), AI API and worker functions (`backend/ai_api/`), an AI request queue and DLQ (SSE, TLS only), a worker
  event source mapping created **disabled** unless `PML_AI_ENABLED=true`, a **permissions boundary** for both AI roles,
  the credential namespace `pjsmidnightlabs/<env>/ai/*`, optional region-scoped Bedrock invoke permissions
  (`PML_AI_BEDROCK_ENABLED`, off by default) and four alarms when an alarm e-mail is set. 26 resources (synthesized).
  **No AI provider is integrated and no paid AI call can be made.** The worker refuses valid requests with an
  idempotent `ACCT#<a>#AIUSAGE` record and dead-letters malformed ones
  ([ADR-0036](docs/architecture/adr/0036-ai-infrastructure-foundation.md)).
- **Cognito group `platform-operators`** (created empty). Members see an infrastructure section on the readiness page:
  synthesized stack and API capacity, queue health, AI configuration and deployment status (`unverified`). Nobody,
  operators included, gets ARNs, account ids or queue URLs
  ([how to add a user](docs/deployment/amplify.md#platform-operators)).
- **`custom.services`** in `amplify_outputs.json` (core, reporting, GitHub webhook, QA upload, Orchestrator, realtime,
  AI URLs) next to the unchanged `custom.pml`; the frontend reads all URLs through `frontend/src/config/services.ts`
  and shares one Cognito session across APIs. The AI API URL is optional.
- **Capacity gate** (`npm run infra:capacity`): synthesizes every stack and checks resources, outputs, parameters,
  mappings, template size, routes, integrations, authorizers and Lambda environment size against documented AWS
  limits (fixed vs adjustable, with sources) and thresholds warn 70 / high 80 / block 90, with temporary baseline
  exceptions for `pml` (max 470 resources, 271 routes; expire at v0.6). Machine- and human-readable reports in
  `infra/capacity/` and a copy for the readiness page ([ADR-0034](docs/architecture/adr/0034-capacity-management.md)).
- **Template diff guard** (`npm run infra:diff`): lists every create, update, replace-risk and delete per stack against
  the base commit and fails on any deletion, type change or replacement-triggering change of a stateful resource, or
  weakened retention ([ADR-0035](docs/architecture/adr/0035-stateful-resource-protection.md)). Both run in CI.
- **Documentation:** [infrastructure inventory](docs/architecture/infrastructure-inventory.md) of the v0.5.1
  production design (synthesized) with read-only export commands for the deployed inventory;
  [modular infrastructure](docs/architecture/modular-infrastructure.md) with current/proposed architecture, stack
  dependency and AI request-flow diagrams; ADR-0030 to ADR-0036; [v0.6/v0.7 infrastructure
  requirements](docs/architecture/v0.6-v0.7-infrastructure.md); [CSP enforcement plan](docs/operations/csp-enforcement.md);
  [v0.5.2 owner QA](docs/qa/v0.5.2-owner-qa.md) with 14 importable cases (`docs/qa/v0.5.2-owner-qa-plans.json`,
  validated with the QA Manager importer against moto). All registered in the docs center.

### Changed
- `pml` stack: Lambda code updates and five additive outputs referenced by `ai`. Synthesized diff: **0 creates,
  0 replacements, 0 deletions**; every logical ID, name and URL unchanged (`infra/capacity/diff-v0.5.2.md`). The core
  HTTP API stays at 271 routes; no catch-all route was introduced.
- The core and AI APIs share one CORS definition (`httpApiCorsPreflight`), access-log format and Lambda packaging.
- Deployment and operations docs: new environment variables (`PML_AI_ENABLED`, `PML_AI_BEDROCK_ENABLED`,
  `PML_AI_API_THROTTLE_*`, `PML_AI_WORKER_MAX_CONCURRENCY`), operator group, rollback of the `ai` stack, AI alarms,
  AI stack costs (idle ≈ $0, ≈ $0.40/month for the four alarms), security of the AI boundary.

### Fixed (documentation)
- The readiness doc no longer describes the v0.5.1 email-detection gap that was fixed in v0.5.1, and the deployment
  verification doc reflects that the deploy check accepts the report-only CSP (which still blocks nothing).

### Capacity (synthesized, production scenario)
| Stack | v0.5.1 | v0.5.2 |
| --- | ---: | ---: |
| root | 9 | 10 |
| `auth` | 6 | 7 |
| `pml` | 461 (470 with SES) | 461 (470 with SES) |
| `ai` | — | 26 |
| Core HTTP API routes | 271 | 271 |
| Realtime API routes | 3 | 3 |
| AI API routes | — | 2 |

### Rollback
Revert the v0.5.2 commit(s) on `main`. Amplify deletes the `ai` stack and the operator group; no table, bucket, secret
or URL changes and no data is lost. Delete the three retained AI log groups before re-deploying v0.5.2
([ADR-0033](docs/architecture/adr/0033-deployment-strategy.md#rollback)).

## v0.5.1 — Security, Reliability and Production Readiness

### Owner decisions ([ADR-0029](docs/architecture/adr/0029-v051-owner-decisions.md))
- **No root execution.** The Orchestrator never executes agent jobs as root, simulated jobs included, and there is no
  bypass. `--allow-root-simulated` is removed from `scripts/simulate_host.py`, which now refuses to start as root.
  Root-only sandboxes and demos use the dedicated non-root user `pmlsim` (`scripts/setup_sim_user.sh`,
  `scripts/run_tests_unprivileged.sh`). The container image runs as `pml`. CI runs unprivileged with
  `PML_TESTS_REQUIRE_NON_ROOT=1`.
- **Simulated prompt logging** is allowed only for synthetic test data. Controlled fixtures verify plain-text markup
  rendering and redaction, and simulated execution is labelled unmistakably.
- **Integration secrets** live under the Secrets Manager namespace `pjsmidnightlabs/<env>/integrations/*`, with
  strict environment isolation and least-privilege IAM. Documented in the security and architecture docs.

### Added
- **Budgets and cost enforcement**: per-job, per-agent-profile, per-project (daily/monthly) and per-account
  (daily/monthly) limits; time and token limits; warning and exhaustion notifications. Atomic budget reservations in
  the claim transaction mean simultaneous jobs cannot exceed a shared budget. A job is cancelled on lease renewal when
  a provider-reported limit is reached. Cost kinds (*provider reported*, *estimated*, *subscription*, *unknown*) are
  shown separately, and estimates are never presented as exact. An optional hard-cost-limit policy has an audited
  exception. Provider limitations for Claude Code, Codex, Copilot CLI and custom providers are documented separately
  ([budgets](docs/orchestrator/budgets.md)). Infrastructure → **Budgets** page and a job budget panel.
- **Real concurrency tests**: the real dashboard and Orchestrator API handlers race from threads and separate processes
  against DynamoDB Local. Covered races: simultaneous claims, competing hosts, simultaneous renewals, expired leases,
  stale workers, duplicate completions, cancel vs complete, retries, credential revocation during execution, approval
  races, and account and project limits. A CI job runs the suite. An opt-in procedure against isolated non-production
  AWS exists but **has not been run** ([concurrency](docs/orchestrator/concurrency.md)).
- **Disconnected-host safety**: a per-job local watchdog, a configurable connectivity timeout, a maximum offline
  duration (default 300 s, max 3600 s) with automatic local cancellation, local enforcement of job expiry and maximum
  duration, detection of lost leases, and safe termination of the managed process tree (process group, recorded
  descendants, job marker, systemd scope). Interrupted jobs become **Recovery Required** and are reconciled after
  reconnect; they are never retried automatically. Processes the Orchestrator did not start are never terminated
  ([runtime safety](docs/orchestrator/runtime-safety.md)).
- **Local resource limits**: maximum concurrent jobs, CPU, memory, process count, minimum free disk, maximum duration,
  log and artifact size, enforced through a systemd user scope (cgroup v2) or rlimits, without root. Each limit is
  reported as *enforced*, *unavailable*, *unsupported* or *not configured* on the host detail page. Required limits
  that cannot be enforced block execution.
- **Reliable workflow rules**: a transactional outbox, durable execution records (pending, processing, completed,
  failed, dead letter), idempotency keys, retries with backoff, recovery of interrupted executions, reconciliation, a
  `rule.failed` notification, user retry, and an atomic maximum rule count. Exactly-once delivery to external systems
  is not claimed.
- **Work-in-progress limits** for Kanban stages, projects, agents, agent profiles, capability groups and hosts. They
  are enforced on status changes, assignment, task creation and dispatch, cannot be bypassed by concurrent requests,
  return clear `wip_limit_reached` messages, and allow overrides only by project policy, with audit
  ([WIP limits](docs/work/wip-limits.md)).
- **Task-branch associations**: repository, base branch, development branch, worktree, jobs, commits and pull requests
  per task (up to 20), shown in the Task Manager, GitHub Manager, Project Manager and Orchestrator. Advisory warnings
  cover shared branches, shared worktrees, missing branches, uncommitted changes and configuration conflicts. Existing
  tasks read as `[]` ([task branches](docs/work/branches.md)).
- **Provider authentication and capabilities**: an explicit `pml-orchestrator doctor --check-auth`. Authentication
  stays *unknown* unless it is verified and is never inferred from a credential file. Codex and Claude Code structured
  event parsing distinguishes progress, warnings, errors, completion and usage. Copilot CLI stays disabled by default.
  Each provider reports installation, version, authentication, execution availability, cost enforcement, usage
  reporting, cancellation and resource isolation support.
- **Python SDK 2.1.0**: optional structured context (host, agent, project, task, job, attempt, session, repository,
  branch, commit, pull request, provider, model, duration, resource usage, provider-reported cost). The original
  lightweight contract (API key, agent, message, optional status and data) is unchanged, and older servers fall back
  automatically ([SDK](docs/sdk/python.md)).
- **Optional email notifications (Amazon SES)**: **off by default** and `not_configured` until the owner configures a
  verified SES identity. Per-account and per-project preferences, severity thresholds, immediate or daily summary,
  duplicate suppression, rate limits, delivery history, and a recipient that is always the owner's own verified
  address ([email](docs/notifications/email.md)).
- **Production readiness page** (`/readiness`, `GET /v1/readiness`): configuration, GitHub App, Trello, Orchestrator
  API, email, hosts, providers, budgets, remote execution, rules, queues and required owner QA, with honest statuses.
  An unverified component is never shown as healthy, and no secrets or infrastructure identifiers are shown
  ([readiness](docs/operations/readiness.md)).
- **Installation**: a user-level installer and uninstaller (`orchestrator/install/`, never `sudo`, refuses root),
  monitoring, hybrid and managed configuration templates, `config validate`, `doctor` with a version compatibility
  check, `migrate` for existing Python-based Orchestrators, and platform notes for Linux Mint, Ubuntu, Debian, WSL 2
  and EC2 ([platforms](docs/orchestrator/install-platforms.md),
  [upgrade and uninstall](docs/orchestrator/upgrade-and-uninstall.md)). Managed execution is never enabled
  automatically.
- **Deployment verification report** ([verification v0.5.1](docs/deployment/verification-v0.5.1.md)) with read-only
  scripts (`scripts/verify_deployment.sh`, `scripts/verify_deployment.mjs`). Findings: the site is reachable over
  valid TLS; the deployed frontend is `fac6f82` by inference; sampled API routes and CORS behave correctly. **Gaps:**
  no security headers are sent, SPA deep links answer HTTP 404, and hashed assets are not cached. Fixes are proposed,
  not applied. AWS-side checks (Amplify build, outputs, route count, Lambdas, DynamoDB, queues, alarms, secrets) were
  **not possible** with the available credentials; owner commands are provided.
- **Pilots**: a 22-step [Orchestrator pilot](docs/orchestrator/pilot-v0.5.1.md) (one noncritical computer, one
  disposable repository, never Learning Adventure Island, PJSStocks or another important repository, non-root user,
  manual approval, conservative limits, rollback) and a read-only [Trello pilot](docs/integrations/trello-pilot-v0.5.1.md)
  on a disposable board with writes disabled.
- **Consolidated owner QA** for v0.1–v0.5.1: QA-01 … QA-20 in [docs/qa/v0.5.1-owner-qa.md](docs/qa/v0.5.1-owner-qa.md),
  with 60 importable QA Manager test cases (`docs/qa/v0.5.1-owner-qa-plans.json`, validated with the platform's own
  importer). Every item is **Not run**; nothing is marked as passed automatically.
- **Architecture and technical-debt review** ([review v0.5.1](docs/architecture/review-v0.5.1.md)): route inventory
  (243 HTTP routes registered for v0.5, 271 after v0.5.1 registration), module, cross-cutting and debt assessment.
  The highest items are the CloudFormation stack resource count and the HTTP API route quota.
- **v0.6 preparation**: a read-only, tenant-scoped context service for the future AI subsystem, with no routes and no
  model calls ([AI context interfaces](docs/architecture/ai-context-interfaces.md)).

### Changed
- The notifications inbox icon sits to the **left of the account avatar** in the header.
- Pages **update live** (WebSocket hints, with polling as the fallback). The manual **Refresh now** button and the
  *Updated* time label are removed.
- The docs center adds the v0.5.1 guides (pilots, owner QA, readiness, deployment verification, email, architecture
  review, AI context interfaces, owner decisions).

### Safety defaults (unchanged or stricter)
- Remote execution, automatic dispatch and external writes stay **off by default**; nothing enables them globally.
  Email is off by default. Budgets and WIP limits only add restrictions.
- No execution as root and no bypass; no permission-bypass provider flags; no remote shell; no destructive Git
  operations; no termination of processes the Orchestrator did not start.

### Not verified
- **No real AWS verification**: concurrency was verified against DynamoDB Local and moto only. Infrastructure is
  verified by CDK synth tests, not in a live account.
- **No real provider verification**: Claude Code, Codex and Copilot CLI behaviour, authentication detection and cost
  reporting are tested with recorded or fake output only.
- **No real remote-host verification**: no host was enrolled against a deployed environment. The systemd-scope
  (cgroup) resource mode was designed for but not run on a real systemd host.
- **No real SES or Trello**: SES was tested against moto; Trello against an offline fake.
- **Amplify deployment unverified**: the AWS-side checks of the deployment verification could not be performed.
- **Owner QA not performed**: all QA-01 … QA-20 items are *Not run*.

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
