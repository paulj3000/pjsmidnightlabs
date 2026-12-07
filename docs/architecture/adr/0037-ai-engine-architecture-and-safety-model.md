# ADR-0037: AI Engine architecture and safety model

* Status: Accepted (v0.6)
* Related: [ADR-0036](0036-ai-infrastructure-foundation.md) (AI stack, credential namespace, permissions boundary),
  [ADR-0026](0026-approval-bound-to-prompt-hash.md) (approval bound to a hash),
  [ADR-0028](0028-rules-engine-recommend-first.md) (recommend first),
  [ADR-0021](0021-integration-credentials-secrets-manager.md) (credentials in Secrets Manager),
  [AI Engine contract](../ai-engine-contract.md), [v0.6/v0.7 infrastructure rules](../v0.6-v0.7-infrastructure.md)

## Context

v0.6 adds AI features (project status, portfolio, prioritization, requirements, planning, risks, reports, agent
coordination, prompt generation, multi-agent planning, execution monitoring, the Command Center) and v0.7 will add QA
and code-review features. All of them need a model provider, credentials, spend control, tenant-scoped context and
protection against prompt injection. The platform already executes real work through the Orchestrator (jobs,
approvals, WIP limits, budgets, emergency stop), and an AI that could act on its own would bypass those controls.

Constraints: multi-tenant; AWS serverless in `us-west-1`; idle cost near zero; no AI endpoint or resource in the
`pml` stack ([ADR-0036](0036-ai-infrastructure-foundation.md)); several providers with different data-handling
terms; model identifiers and prices change faster than releases; no real provider may be called from CI.

## Options considered

1. **Each feature calls its provider directly.** Simple at first; duplicates credentials, budgets, prompt handling
   and validation in every feature, and makes a safety review per feature necessary.
2. **An agent framework with tools** (the model calls platform functions). Powerful, but every tool becomes an
   execution path that prompt injection can reach, and approvals would have to be re-implemented inside it.
3. **One shared engine that returns validated data, and recommendations as the only output channel (chosen).**

## Decision

### One shared engine, features declare what they need

* `backend/ai_engine` owns settings and the on/off switches, provider adapters, credentials, routing and fallback,
  budgets, context retrieval, prompt construction, redaction, output validation, run records, usage and audit.
  Features (`backend/ai_features/*.py`) register a `FeatureSpec` (input/output schemas, versioned prompt, context
  needs, route class, limits, simulated output, optional `on_result`) and never import a provider, read a secret or
  build a prompt envelope. The contract is versioned ([AI Engine contract](../ai-engine-contract.md)).
* Runs are asynchronous: the AI API validates and enqueues (never calls a provider, never reads a secret value); the
  AI worker executes. Both live in the `ai` stack behind the AI API.

### Providers

* Adapters for Amazon Bedrock (Converse, IAM role, `us.` geographic profiles; `global.` refused unless opted in and
  denied by IAM), OpenAI (Responses API, `store: false`, strict JSON schema), Anthropic, Google Gemini, Azure OpenAI
  and OpenAI-compatible endpoints, plus a deterministic **Simulated** provider for CI, local development and demos.
* Support levels are reported honestly: Bedrock and OpenAI are "supported" (verified against the SDK service model
  and recorded responses, not against the live services); the others are "adapter, not verified against the real
  service".
* No tools are ever sent; a tool call makes the response invalid. Every response must match the feature's strict
  JSON schema and cite only references from the run's context (one repair, then a typed failure).
* Model ids, context windows and prices are configuration (`catalog.json` with source and read date, overridable per
  account); no feature or engine logic names a model.
* Custom endpoints are SSRF-checked (https, public hosts, DNS checked, no redirects, size-capped).

### Credentials

* Per account in Secrets Manager under `pjsmidnightlabs/<env>/ai/<account_id>/<provider>`; never in DynamoDB, logs,
  SQS, run records or the browser; responses show only a masked status. The API role can write and delete secrets
  but not read them; only the worker reads, just before a call. Bedrock uses the worker's IAM role, granted only with
  `PML_AI_BEDROCK_ENABLED=true`. The `AiPermissionsBoundary` caps both roles.
* A provider can be allowed only after the owner acknowledges its data handling (who and when, audited).

### Budgets

* Paid calls need both a daily and a monthly account limit; a paid model without a price is refused.
* Before every provider call the engine reserves a conservative upper bound in one DynamoDB transaction across all
  applicable counters (account, feature, provider, project); concurrent requests cannot overspend. Each reservation
  is settled or released exactly once; an interrupted run is settled conservatively and never re-run automatically.
* Per-request caps, at most 4 provider calls per run, bounded retries, a per-account concurrency cap and worker
  concurrency limit the rate. All amounts are labelled estimates.

### Recommendations only

* AI output is data. The only way a feature turns output into a possible change is `on_result` creating **pending**
  recommendations in the Recommendation Center (`backend/ai_features/recommendations.py`). The engine has no code
  path that executes, dispatches, approves, merges, deploys or changes settings.
* Applying a recommendation calls the platform's **existing** code paths in-process with the approving person as the
  actor, so every existing rule applies. Execution jobs are created only as **drafts** through the existing jobs
  code; submitting, approving and dispatching stay Orchestrator decisions with their approvals, WIP limits, budgets
  and emergency stop. External writes (Trello, GitHub Issues) are refused in v0.6.

### Operating modes

* **Advisory** (default): recommendations can be read, rejected and dismissed; approve and apply are refused.
* **Assisted**: an authorized person approves and then applies each recommendation.
* **Policy**: in addition, owner-enabled auto-apply rules for three low-impact kinds only (draft task, internal
  report, owner notification), recorded as approved by `ai-policy`. Everything medium, high or irreversible —
  execution jobs, cancellations, agent assignments, external sync, project status — always needs a person.
* No mode changes Orchestrator settings; AI settings have no Orchestrator keys.

### Approval binding

* A recommendation's `approval_hash` is sha256 over the canonical JSON of kind, action, targets **with the versions
  seen at proposal time**, project scope, impact and limits (canonicalisation is stable across storage, `None` and
  number types).
* Approve requires the hash the reviewer saw; high and irreversible impact also need the typed phrase
  `APPROVE HIGH-IMPACT ACTION`; kinds have a minimum impact the AI cannot lower.
* Before approving and again before applying, targets are re-read; any version change supersedes the recommendation
  and invalidates the approval. Apply recomputes the hash; a mismatch supersedes it. Every transition is a
  conditional write and is audited.

### Safe defaults

AI off at the platform (`PML_AI_ENABLED`) and per account; Bedrock off; scheduled reports off (platform flag and
account opt-in, no schedule resources while off); Advisory mode; no provider allowed; Simulated never implicit and
always labelled; external writes off; OpenCode off ([production defaults](../../ai/production-defaults.md)).

## Consequences

* One place to review for provider, credential, budget and injection safety; features stay small and testable with
  the Simulated provider and failure injection.
* Prompt injection can still make a model produce misleading text within the schema. Because outputs are advisory,
  cite checkable evidence and can only become pending recommendations, the impact is limited to what a person then
  approves.
* Some useful automation (auto-dispatch of AI-planned work, external sync) is deliberately unavailable in v0.6.
* Costs are estimates from provider-reported tokens and configured prices; a provider's bill can differ.
* Adapters not verified against the real services may need fixes on first live use; the [pilot](../../ai/pilot.md)
  is the first real verification.
* Retention and deletion of AI data are only partly configurable; see [data privacy](../../ai/privacy.md) for the gaps.
