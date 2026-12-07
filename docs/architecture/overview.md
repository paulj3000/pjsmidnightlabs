# Architecture overview

v0.2 adds a Project Manager, a read-only GitHub App integration, agent heartbeats/connectivity, correlation warnings
and a unified activity/audit log. Every v0.2 resource is **additive**: the v0.1 reporting path and its four tables are
unchanged ([ADR-0013](adr/0013-platform-single-table.md)).

```
External applications / orchestrators / CI                       GitHub (App installation on a user/org)
        │  HTTPS POST /v1/report  (X-API-Key)                              │  HTTPS POST /v1/github/webhook
        │  {agent, message?, status?, data?, event?, git?, host?, …}       │  (X-Hub-Signature-256 HMAC)
        ▼                                                                  ▼
Amazon API Gateway (HTTP API, stage throttling, CORS for dashboard origins; both routes above have no JWT)
        │                                                                  │
        ▼                                                                  ▼
Ingestion Lambda                                              GitHub webhook Lambda
  API key auth, validation, rate limit/quota,                   constant-time HMAC check of the raw body,
  project-scoped keys pin project_id                            compacts the payload; no DB access, never
  └─ SendMessage → 202                                          calls GitHub └─ SendMessage → 202
        ▼                                                                  ▼
SQS pjsmidnightlabs-agent-events (+ DLQ)                  SQS pjsmidnightlabs-github-events (+ DLQ)
        ▼                                                         ▲        │
Processor Lambda (batch 10)                                       │        ▼
  ├─ pml-messages / pml-agents (ADR-0008, unchanged)              │  GitHub processor Lambda (batch 5)
  │   + heartbeats, reported status, git/host/AI context          │    ├─ webhook: resolve account via GHINST#<id>,
  └─ pml-platform: activity events, executions, hosts,            │    │   version-guarded upserts, GHDELIVERY dedupe
      project auto-link (all idempotent)                          │    ├─ sync: read-only GitHub REST (installation token)
                                                                  │    └─ purge: delete data of untracked/revoked repos
EventBridge rule (every PML_GITHUB_RECONCILE_HOURS, default 6 h)  │
  └─ GitHub reconcile Lambda: one `sync` job per tracked repo ────┘ (spread over ≤ 15 min with SQS delays)
                                                                           │
Amazon DynamoDB  pml-accounts · pml-api-keys · pml-agents · pml-messages · pml-platform  ◄──┘
        ▲
Dashboard Lambda ◄── HTTP API JWT authorizer (Cognito) ◄── React SPA (Amplify Hosting, module registry)
  │  /v1/overview, /v1/projects…, /v1/github…, /v1/activity, /v1/audit, /v1/agents/{id}/correlation …
  ├─ reads the GitHub App secret (Secrets Manager) for the connect flow
  └─ SendMessage to the GitHub queue (initial sync, manual refresh, purge)
```

```mermaid
flowchart LR
  A[Agents / CI] -- POST /v1/report --> I[Ingestion λ] --> Q1[(agent-events SQS)] --> P[Processor λ]
  P --> T1[(pml-agents / pml-messages)]
  P --> T5[(pml-platform)]
  G[GitHub] -- POST /v1/github/webhook --> W[Webhook λ] --> Q2[(github-events SQS)]
  S[EventBridge schedule] --> R[Reconcile λ] --> Q2
  D[Dashboard λ] -- sync / purge jobs --> Q2
  Q2 --> GP[GitHub processor λ] --> T5
  GP -- read-only REST --> G
  U[React SPA] -- Cognito JWT --> D
  D --> T1 & T5
  D -. connect flow .-> SM[(Secrets Manager: GitHub App)]
  W -.-> SM
  GP -.-> SM
```

## Data flows

| Flow | Path |
| --- | --- |
| Agent report | `POST /v1/report` → ingestion → agent-events queue → processor → message + agent record (unchanged v0.1 transaction), then `processor/platform.py`: `agent.message`/`agent.status_changed`/`agent.registered` activity, execution (`session_id` or `execution.started_at`), host, project auto-link (`project_id`) |
| Heartbeat | Same path with `"event": "heartbeat"`: updates `last_heartbeat_at` only (no message); an `agent.heartbeat` activity event is written only for the first heartbeat or when an agent comes back from offline |
| GitHub webhook | `POST /v1/github/webhook` → signature check → github-events queue → processor resolves the account from the installation id; deliveries for unknown installations or untracked repositories are dropped |
| Sync | Tracking a repository, *Refresh* (60 s cooldown) and the reconcile schedule queue `sync` jobs; the processor reads bounded, recent data through the GitHub REST API; rate limits re-queue the job with a delay |
| Untrack / disconnect | Repository marked untracked/revoked, `purge` job deletes its synchronised data |
| Dashboard | SPA polls the dashboard API every 60 s; `GET /v1/overview`, project overview and agent correlation compute status, correlation and warnings at request time (nothing is precomputed) |

* Everything is serverless (no EC2, RDS, containers or always-on servers).
* GitHub access is read-only and uses short-lived installation tokens kept in memory; the browser never receives
  GitHub credentials ([ADR-0011](adr/0011-github-app-integration.md)).
* Agent *reported status* and observed *connectivity* are separate ([ADR-0012](adr/0012-agent-status-and-connectivity.md)).
* CloudWatch: one log group per function, API access logs without headers, alarms on both DLQs, both queue ages,
  Lambda errors (all six functions), processor throttles, API 5xx and GitHub signature failures,
  routed to an SNS topic.
* Deployment: AWS Amplify Gen 2 — every push deploys the backend (`amplify/`) and then the website for that branch
  ([ADR-0010](adr/0010-amplify-gen2-backend.md), [deployment guide](../deployment/amplify.md)). `main` is production.

## v0.5.1: security, reliability and production readiness

v0.5.1 adds no new table and no new subsystem. It hardens v0.5:

* **Owner decisions** ([ADR-0029](adr/0029-v051-owner-decisions.md)):
  * no execution of agent jobs as root, simulated jobs included, with no bypass (dedicated non-root user `pmlsim` for
    root-only sandboxes and demos, `pml` in the container image, unprivileged CI);
  * simulated prompt echo only for synthetic test data, with simulated output unmistakably labelled;
  * integration secrets under `pjsmidnightlabs/<env>/integrations/*`, with IAM scoped to one environment and least
    privilege per function.
* **Budgets** with atomic reservations in the claim transaction, cost kinds (provider reported, estimated,
  subscription, unknown) and cancellation on lease renewal (`backend/execution/budgets.py`,
  [budgets](../orchestrator/budgets.md)).
* **Disconnected-host safety and resource limits** enforced on the host: watchdog, offline bound, process-tree
  termination, systemd scope or rlimits, reported per limit as enforced, unsupported, unavailable or not configured
  ([runtime safety](../orchestrator/runtime-safety.md)).
* **Concurrency** verified against DynamoDB Local with real handlers from racing threads and processes (no real AWS
  run) ([concurrency](../orchestrator/concurrency.md)).
* **Reliable workflow rules**: a transactional outbox, durable executions, retries, dead letters and an atomic rule
  limit, processed by the existing every-minute maintenance function.
* **WIP limits and task-branch associations** in the Task Manager (`docs/work/wip-limits.md`,
  `docs/work/branches.md`).
* **Optional SES email notifications** (off by default, [email](../notifications/email.md)), a **readiness page**
  ([readiness](../operations/readiness.md)), **SDK 2.1** structured context, and provider capability reporting.
* **v0.6 preparation:** a read-only, tenant-scoped context service with no routes and no model calls
  ([AI context interfaces](ai-context-interfaces.md)).
* Findings and technical debt: [architecture review v0.5.1](review-v0.5.1.md). Production deployment findings:
  [verification v0.5.1](../deployment/verification-v0.5.1.md).

## v0.5.2: modular infrastructure and scalability

v0.5.2 changes infrastructure only and keeps every existing resource, URL and contract
([modular infrastructure](modular-infrastructure.md), [inventory](infrastructure-inventory.md)):

* **Nested stacks per domain** ([ADR-0030](adr/0030-modular-infrastructure.md)): Amplify stays the only deployer
  ([ADR-0033](adr/0033-deployment-strategy.md)); `pml` is frozen for identity (no moved, renamed or replaced
  resources); new capabilities go into new Amplify-managed nested stacks.
* **`ai` stack and AI API** ([ADR-0031](adr/0031-domain-specific-apis.md), [ADR-0036](adr/0036-ai-infrastructure-foundation.md)):
  its own HTTP API (`GET /v1/ai/health`, `GET /v1/ai/status`) on the shared Cognito pool, an AI request queue + DLQ,
  an AI worker whose event source is disabled unless `PML_AI_ENABLED=true`, a permissions boundary, the credential
  namespace `pjsmidnightlabs/<env>/ai/*` and optional, region-scoped Bedrock invoke permissions (off by default). No
  provider is called; idle cost is about zero.
* **Shared resources stay where they are** ([ADR-0032](adr/0032-shared-resources-and-cross-stack-references.md)):
  `ai` references `auth` (user pool) and `pml` (platform and accounts tables, alarm topic) through CDK nested-stack
  parameters; `pml` never references `ai`. AI usage records go to `pml-platform` under `ACCT#<a>#AIUSAGE`.
* **Guardrails** ([ADR-0034](adr/0034-capacity-management.md), [ADR-0035](adr/0035-stateful-resource-protection.md)):
  a capacity gate (warn 70 %, high 80 %, block 90 %, temporary baseline exceptions for `pml`) and a template diff guard
  that fails on any deletion or replacement of a stateful resource, both in CI.
* **Frontend service configuration:** `custom.services` in `amplify_outputs.json` and
  `frontend/src/config/services.ts`; all APIs share one Cognito session.
* **Operators:** the Cognito group `platform-operators` unlocks the readiness page's infrastructure section.
* What v0.6/v0.7 must follow: [v0.6/v0.7 infrastructure requirements](v0.6-v0.7-infrastructure.md).

Decisions are recorded in [adr/](adr/). Database design: [database.md](database.md) (v0.2 entities:
[entities.md](entities.md)). Module and status design:
[designs.md](designs.md).

## Code map

| Path | Purpose |
| --- | --- |
| `backend/shared/` | config, validation, ULIDs, cursors, responses, redacting logger, table schema, `platform_keys.py` (pml-platform key layout), `agent_status.py` (status model) |
| `backend/authorizer/` | API key authentication used by ingestion (incl. project-scoped keys) |
| `backend/ingestion/` | `POST /v1/report` handler |
| `backend/processor/` | SQS handler + idempotent store; `platform.py` writes v0.2 side effects |
| `backend/dashboard/` | authenticated REST API + read models |
| `backend/projects/` | Project Manager (CRUD, status, repository/agent links, settings) |
| `backend/github/` | GitHub App auth/client, webhook receiver, queue processor, sync, reconcile, store, dashboard service |
| `backend/correlation/` | agent ↔ GitHub correlation, warnings, `/v1/overview` and project overview |
| `backend/activity/` | activity timeline and audit log |
| `backend/accounts/` | provisioning, settings (plus an optional Cognito PostConfirmation handler, not deployed) |
| `backend/api_keys/` | key generation/hashing and management service |
| `frontend/` | React SPA; `src/modules/registry.tsx` defines navigation and routes |
| `sdk/python/` | `pjsmidnightlabs` reporting SDK |
| `scripts/` | local API server (with offline fake GitHub), legacy S3 migration |
| `amplify/` | Amplify Gen 2 backend: `auth/` (Cognito), `pml/resources.ts` (CDK), `pml/settings.ts` (build settings), `ai/` (v0.5.2 AI stack), `capacity/` (capacity and diff-guard tests) |
| `backend/ai_api/` | v0.5.2 AI API handler (`/v1/ai/*`) and AI worker (no provider calls) |
| `infra/` | v0.5.2 capacity limits, thresholds, baseline exceptions, reports, diff allowlist and their TypeScript library |
| `scripts/infra_capacity.ts`, `scripts/infra_diff.ts` | Capacity gate and template diff guard (`npm run infra:capacity`, `npm run infra:diff`) |
| `amplify.yml` | Amplify build: backend deploy, then frontend build |
