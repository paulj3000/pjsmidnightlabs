# ADR-0036: AI infrastructure foundation — AI API, workers, credentials, budgets and storage

* Status: Accepted (v0.5.2)
* Related: [ADR-0030](0030-modular-infrastructure.md), [ADR-0031](0031-domain-specific-apis.md),
  [ADR-0032](0032-shared-resources-and-cross-stack-references.md), [ADR-0029](0029-v051-owner-decisions.md)
  (secret namespace), [AI context interfaces](../ai-context-interfaces.md)

## Context

v0.6 introduces a shared AI Engine (AI project manager, QA manager, code reviewer, knowledge retrieval,
recommendations, scheduled analysis, usage and cost tracking) with Amazon Bedrock, OpenAI and possibly other model
providers. v0.7 adds AI engineering intelligence. These need an API, asynchronous workers, provider credentials, IAM,
monitoring and enforceable spend limits — and none of it may go into `pml` ([ADR-0030](0030-modular-infrastructure.md)).

v0.5.2 must lay that foundation **without functioning paid AI calls** and **without idle AWS cost**.

Separately, the Orchestrator runs coding agents (Claude Code, Codex, OpenCode, Copilot CLI where verified, custom
commands) on the user's own hosts with the user's own provider logins. Those runtimes are not model providers of the
platform.

## Decision

### The `ai` stack (v0.5.2)

| Part | Decision |
| --- | --- |
| AI API | Own HTTP API (`AiHttpApi`), `$default` stage, 10 req/s burst 20 (`PML_AI_API_THROTTLE_*`), access logs with request id, CORS identical to the core API. Routes: `GET /v1/ai/health` (no authorizer, data-free), `GET /v1/ai/status` (Cognito JWT on the shared pool and client, account-scoped). One API-scoped Lambda permission for all routes. |
| AI API function | `ai_api.handler.handler`, 256 MB, 10 s. Resolves the account exactly like the core API (Cognito `sub` → `pml-accounts`, read-only; it never provisions accounts). Returns configuration status only. Never calls a provider, never reads a secret value, never returns ARNs, queue URLs or secret names. |
| Request queue + DLQ | `pjsmidnightlabs-ai-requests` (visibility 360 s, 4 days, long polling) → `pjsmidnightlabs-ai-requests-dlq` after 3 receives (14 days). SQS-managed SSE, TLS only, deleted with the stack (transient). |
| AI worker | `ai_api.worker.handler`, 256 MB, 60 s. Validates a versioned envelope; malformed messages go to the DLQ; valid ones are refused (AI disabled / no provider) with one idempotent `ACCT#<a>#AIUSAGE` / `REFUSED#<request_id>` record, `cost_usd = 0`. No provider call. |
| Event source mapping | Created **disabled** unless `PML_AI_ENABLED=true`, so nothing polls SQS while AI is off. Batch 5, partial batch failures, max concurrency `PML_AI_WORKER_MAX_CONCURRENCY` (default 2). |
| Alarms | DLQ not empty, AI API 5xx, AI API errors, worker errors — only when `PML_ALARM_EMAIL` is set, on the `pml` alarm topic. |
| Settings | `PML_AI_ENABLED` (default false; even true makes no paid call in v0.5.2), `PML_AI_BEDROCK_ENABLED` (default false). CORS origins are the platform's. |

### Credentials and IAM

* **Credential namespace:** provider credentials will live in Secrets Manager under
  `pjsmidnightlabs/<env>/ai/*` (for example `pjsmidnightlabs/prod/ai/openai`). AI roles may read only that prefix;
  `pml` roles cannot read it; AI roles cannot read `pjsmidnightlabs/<env>/integrations/*` or the GitHub App secret.
  v0.5.2 grants no `GetSecretValue` at all because no code reads a secret yet; the boundary below caps future grants.
* **Least privilege:** the AI API function gets `GetItem`/`Query` on `pml-platform` and `GetItem` on `pml-accounts`;
  the worker gets `PutItem` on `pml-platform` and queue consumption. No other table, no bucket, no GitHub secret.
* **Permissions boundary:** both AI roles have a managed-policy boundary (`AiPermissionsBoundary`) that allows at most:
  the platform-table actions above (table and its indexes), `GetItem` on the accounts table, the AI queues, secrets
  under `…/ai/*`, their own log groups, `cloudwatch:PutMetricData` in namespace `PML/AI`, and — only when
  `PML_AI_BEDROCK_ENABLED=true` — `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream` on foundation
  models and inference profiles **in this region**. Anything attached later beyond this is ineffective.
* **Bedrock flag:** with `PML_AI_BEDROCK_ENABLED=true` the worker role gets the invoke actions above. No model ids are
  configured in infrastructure; models are chosen at run time by future code, and model access must be enabled by the
  owner in the Bedrock console. Default off.
* No AWS credential, provider key or secret is ever sent to the browser or placed in `amplify_outputs.json`.

### Budget and usage boundary

* Every future AI request is attributed to an account and recorded in the shared platform table under
  `pk = ACCT#<account_id>#AIUSAGE` (sort keys per request/outcome, TTL). v0.5.2 writes only `REFUSED#<request_id>`
  records.
* Before any provider call, future code must reserve the estimated cost against the account's budget (the v0.5.1
  budget model with atomic reservations) and record the provider-reported cost afterwards. A request without a
  successful reservation is refused, not queued indefinitely.
* Spend controls are layered: per-account budgets (application), worker max concurrency and API throttling (AWS),
  and an AWS Budgets alert set by the owner (account level).

### Storage evaluation

| Data | v0.6 decision | Reason |
| --- | --- | --- |
| AI usage and cost records | `pml-platform`, `ACCT#<a>#AIUSAGE` | Small items, per-account queries, TTL; same table as budgets for transactional reservations. |
| AI conversations (metadata + bounded messages) | `pml-platform`, account-scoped partitions (for example `ACCT#<a>#AICONV#<id>`) | Tenant isolation by key like every other module; items stay well under 400 KB by truncating or moving large content to S3. |
| Execution histories of AI jobs | `pml-platform` (summary, status, cost, links) | Same access patterns as Orchestrator executions; large transcripts go to S3. |
| Knowledge documents and large content (transcripts, retrieved files, embeddings input) | **S3**, a private bucket owned by the `ai` stack (or the domain stack that ingests them): SSE, all public access blocked, TLS only, per-account prefixes `acct/<account_id>/...`, lifecycle expiry, presigned access only through the API | Objects can be large; S3 is cheap per GB and supports lifecycle rules. Created only when the first feature needs it (no idle resources in v0.5.2). |

A **separate DynamoDB table** for AI is justified only if one of these is true: (1) AI write volume would consume a
large share of `pml-platform` throughput or make its on-demand cost hard to attribute; (2) AI data needs a different
retention, backup or encryption policy (for example a customer-managed KMS key); (3) access patterns need indexes that
would not fit `pml-platform`'s single sparse GSI; (4) a vector index or search store is needed (that would be a
purpose-built service, decided in its own ADR). A new table would be owned by the `ai` stack, never by `pml`.

### Runtimes are separate from model providers

* The Orchestrator's agent **runtimes** (Claude Code, Codex, OpenCode, Copilot CLI where verified, custom commands)
  run on the user's hosts with the user's own logins and subscriptions. The AI Engine's **model providers** (Bedrock,
  OpenAI, later others) run in AWS with platform-managed credentials under `pjsmidnightlabs/<env>/ai/*`.
* Local agents, including OpenCode, never receive or share Midnight Labs provider credentials, and the AI
  infrastructure never requires them to. The OpenCode adapter runs in the Orchestrator on hosts, not in AWS.
* A runtime may use any model its user configures; the platform does not route runtime traffic through the AI API.

## Consequences

* The AI stack costs about nothing while idle: HTTP API, Lambda and SQS are billed per request, the event source
  mapping is disabled, and there is no VPC, NAT gateway or provisioned concurrency
  ([cost estimate](../../deployment/cost-estimate.md#v052-ai-stack)).
* v0.6 adds providers by adding code, secrets under `…/ai/*`, routes on the AI API and resources in the `ai` stack (or
  a new domain stack) — never in `pml` ([v0.6/v0.7 requirements](../v0.6-v0.7-infrastructure.md)).
* Until a provider integration ships, `GET /v1/ai/status` reports AI disabled and no providers, and the readiness page
  never shows AI as healthy.
