# AI data privacy (v0.6 and v0.7)

This page describes, factually, which customer data the AI Engine (v0.6) and the v0.7 AI QA Manager and AI
Code Review features send to AI providers, what it stores and for
how long, how tenants are isolated, how data is deleted, and what is **not** yet in place for commercial use. It
covers the AI Engine only (`backend/ai_engine`, `backend/ai_features`, the AI API). The Orchestrator's coding-agent
runtimes (Claude Code, Codex, OpenCode) run on the customer's own hosts with the customer's own provider logins and are
described in the [Orchestrator documentation](../orchestrator/opencode.md).

> **No real provider request was made during development.** The statements about providers below come from the
> providers' public documentation as read on 2026-12-07 and are summarized in [providers.md](providers.md). They
> describe the providers' default terms for API use, not a contract with PJS Midnight Labs. Nothing here claims
> universal zero retention or exclusion from model training.

## Nothing is sent by default

AI is off for the platform (`PML_AI_ENABLED=false`) and for every account (`enabled: false`), no provider is allowed
and no credential exists ([production defaults](production-defaults.md)). Data reaches a provider only after the
account owner has:

1. acknowledged that provider's data handling (`acknowledge_data_handling`; who and when are stored and audited),
2. allowed it (`allowed_providers`) and chosen it as default or as a listed fallback,
3. stored a credential (or the operator enabled Bedrock), set daily and monthly budgets and turned AI on.

The engine never sends data to a provider that is not in the account's `allowed_providers`, and never moves a request
to another provider unless that provider is listed in `fallback_providers`. The Simulated provider sends nothing
anywhere.

## What is sent to a provider

For each run, exactly one request body per provider call (at most 4 calls per run: retries, one repair, fallbacks):

| Part | Content | Source |
| --- | --- | --- |
| System instructions | The engine's security preamble and the feature's fixed prompt (trusted text, no customer data) | `backend/ai_engine/prompts.py`, `backend/ai_features/*.py` |
| Run input | What the user typed or the feature's parameters (for example a requirement description, a Command Center question), at most 16 KB | the request |
| Context items | Tenant-scoped snapshots of the run's project as declared by the feature: project, requirements, tasks, dependencies, milestones, agents and host availability, execution history, GitHub activity (event metadata only), QA results (aggregates), defects, release readiness, budget, workflow recommendations, knowledge documents (bounded excerpts), the account's project list for cross-project features | `backend/context/service.py`, `backend/ai_engine/context.py`, `backend/ai_engine/knowledge.py` |
| Output schema | The feature's JSON schema (no customer data) | the feature |

What is **not** sent by the v0.6 features (for v0.7 see [below](#what-v07-adds)):

* **Repository source code.** No v0.6 feature reads repository files. GitHub context is event metadata (type, title,
  repository name, time); event details, actors and URLs are omitted. A knowledge document can contain text copied from
  a repository only if a person uploads it; its GitHub source URL is stored as text and never fetched.
* **QA evidence.** Screenshots, videos, logs and other evidence files in the QA evidence bucket are never read. QA
  context is aggregated results; test output, evidence and tester identities are omitted; defect context omits
  reproduction steps, evidence and reporter identities.
* **Provider credentials, platform API keys and host credentials.** They are not part of any snapshot.

### What v0.7 adds

v0.7 features read more of the account's own records. They are sent only when a person starts the analysis or
review, with the same allow-list, acknowledgement, budget and redaction rules as above.

| Feature | Additional content sent | Not sent |
| --- | --- | --- |
| AI QA Manager (`qa.*`) | Requirements with acceptance criteria, test cases with steps and expected results, plan names, QA facts; for defect analysis and the manual assistant the defect's description, reproduction steps, expected and actual behaviour (each clipped to 1,500 characters) and the metadata of its evidence (file name, type, size, links), plus the tester's evidence description **only when `visual_qa_include_notes` is on** (default off; the setting applies to every QA feature that reads evidence); automated test failure names and messages (clipped); a log excerpt or coverage report the person pasted into the request; tester observations typed into the manual assistant and, when a run and case are named, the recorded execution's step results, actual results and notes (clipped) | Evidence file content (screenshots, videos, logs in the evidence bucket) is never read; reporter and tester identities are not part of the context |
| Visual QA (`qa.visual_review`) | Only when the owner enabled it for the project: evidence **metadata** of at most 5 items (default); the tester's notes only with `visual_qa_include_notes` | **No image bytes**, no URL, no object key (the engine has no image channel). External providers are refused unless `visual_qa_allow_external_providers` is set; by default only the Simulated provider or a local OpenAI-compatible endpoint may be used |
| AI Code Review (`review.*`) | The **source code the person supplied**: a unified diff and/or up to 20 files (limits: 80 files, 50 KB of patch and 100 KB of content per file, 800 KB in total), redacted line by line before it is stored or sent; supplied static-analysis results; unresolved prior findings of the review thread; project knowledge | Nothing is fetched from GitHub in deployed environments: the AI API has no GitHub App credentials in v0.7, so the GitHub source returns `409 review_source_unavailable`. Where GitHub App credentials exist (local development with the fake GitHub, tests), only read-only `GET` requests are made for the repository linked to the project |
| AI release readiness (`review.release_readiness`) | Release candidate name, environment, commits and gates; deterministic gate results; owner decisions; unresolved review findings of the project | — |

Review sources are authorized: the repository must be tracked by the caller's account in GitHub Manager and linked
to the review's project. A supplied diff is the person's own content; the review records `verified_against_github:
false` and whether GitHub Manager has seen the commit. Nothing is ever posted to GitHub (`github_posting:
"disabled"`).

### Redaction and size limits

* Free text in snapshots is clipped (500 characters; titles 200) and secrets are masked by the context service.
* The engine masks secrets **again** on every string (`execution.redaction`: private keys, `Authorization` values,
  bearer tokens, platform/host/enrollment credentials, GitHub tokens, AWS access keys and secrets, JWTs, `sk-…` keys,
  Slack tokens, `password=`/`token=`/`api_key=`-style assignments) and replaces e-mail addresses with `[email]`
  before anything is sent. Knowledge documents are redacted when they are stored.
* Each feature has a context budget (`max_context_tokens`); items beyond it are dropped and the truncation recorded.
* Redaction is pattern-based. Unusual secret formats and personal data other than e-mail addresses (names, phone
  numbers, free-text personal details in task descriptions) are **not** detected. Do not put personal or sensitive
  data into tasks, requirements or knowledge documents of projects that use AI.

## Provider data handling (summary)

Read each provider's own terms before acknowledging it. Summary of the documentation read on 2026-12-07:

| Provider | Training on API data | Retention by the provider | Residency | Engine settings |
| --- | --- | --- | --- | --- |
| Amazon Bedrock | Governed by AWS's Bedrock data-protection terms | AWS documents that Bedrock retains traffic for some models for up to 30 days for automated abuse detection (see the Bedrock abuse-detection page for the current list); cross-Region inference may store prompts in opt-in destination Regions for abuse detection | `us.` geographic profiles called from the deployment Region keep processing in US Regions (us-east-1, us-east-2, us-west-1, us-west-2); `global.` profiles (any commercial Region) are refused unless the account opts in, and IAM denies them | IAM role, no stored key |
| OpenAI | Not used for training by default (unless the customer opts in) | Abuse-monitoring logs up to 30 days by default; Zero Data Retention only with OpenAI's prior approval | Not controlled by the engine | `store: false` on every request |
| Anthropic (adapter not verified against the real service) | Not used for training by default | Inputs and outputs deleted within 30 days by default; longer for Usage Policy violations; some models require 30-day retention; zero retention only by agreement | Not controlled by the engine | — |
| Google Gemini (adapter not verified) | Paid tier: not used to improve products. **Free tier: used, and humans may review** | Paid tier: logged for a limited period for abuse detection, possibly in any country; grounding (never enabled by the engine) stores for 30 days | No residency control (Vertex AI is Google's option for residency and zero retention) | Paid-tier keys only (`paid_tier_confirmed`); grounding tools never enabled |
| Azure OpenAI (adapter not verified) | Not available to OpenAI; not used for training without permission | Abuse monitoring may store prompts for human review; modification needs Microsoft's approval | Within the chosen geography unless a Global or DataZone deployment is used; prefer Data Zone (US) | `store: false` |
| OpenAI-compatible (adapter not verified) | Entirely up to the endpoint operator | Entirely up to the endpoint operator | Up to the endpoint operator | Only `https` on public hosts in deployed environments |

Provider-specific retention and processing options (OpenAI Zero Data Retention, Anthropic zero retention agreements,
Azure modified abuse monitoring, Vertex AI) are **account arrangements between the customer and the provider**. The
engine does not detect or verify them; where they exist, they apply to the customer's own credential.

## What the platform stores, and for how long

All AI records live in the shared `pml-platform` DynamoDB table under account-scoped keys (`ACCT#<account_id>#AI…`).
DynamoDB TTL on that table uses the attribute `expires_at`; deletion by TTL happens some time after expiry, and
expired items are already hidden by the code.

| Data | Contains | Retention |
| --- | --- | --- |
| Run body (`BODY#<run>`) | The redacted prompt messages and the raw response, for owner review (`GET /v1/ai/runs/{runId}/body`) | `prompt_retention_days`, default **30** days (account setting) |
| Run record | Feature, input, validated output, provenance (context references), route, usage, cost, error | `run_retention_days`, default **90** days (account setting) |
| Usage records and budget counters | Provider, model, tokens, estimated cost, simulated flag — no content | **400** days |
| Command Center conversations | Questions, replies and run links | **90** days after the last message, or until deleted |
| Knowledge documents | Redacted document text, source metadata | Until deleted, or `retention_days` per document (1–3650) |
| Recommendations | Title, summary, action, targets, evidence references, history | 180 days after a terminal transition, or 180 days after the recommendation's own expiry if it is never decided (DynamoDB TTL attribute `expires_at`, fixed before the v0.6 merge; a legacy open recommendation stored before that fix gains the TTL on its next transition). No delete endpoint ([recommendations](recommendations.md)). |
| Report schedule claims and history | Period, report type, status | 60 days |
| Code reviews (v0.7, `ACCT#<account_id>#AIREVIEW`) | Review records, the **redacted snapshot** of the reviewed files (`SNAP#…`), findings with server-extracted code evidence, status history | **180** days after the last change (`expires_at`, `RETENTION_DAYS` in `backend/ai_features/_review/store.py`); idempotency records 1 day |
| AI release readiness analyses (v0.7) | Link from the release candidate to its AI runs | 180 days |
| AI QA settings (v0.7) | Visual QA switches, project ids, limits | Until changed |
| Audit log | Actor, action, ids, provider, model, tokens, cost — **never** prompt or response text | `AUDIT_RETENTION_DAYS` of the platform, default 730 days |
| CloudWatch Logs | Ids, codes, counts and costs only; prompts, responses and keys are never logged | Log group retention of the `ai` stack |
| Provider credentials | Secrets Manager only | Until replaced or deleted |

## Tenant isolation

* Every AI request is resolved to one account from the Cognito token, exactly like the core API. Every read and write
  is keyed by that account; ids and list cursors are validated and the key is rebuilt from the authenticated
  account, so a crafted id or cursor cannot reach another partition.
* Context is built only from the tenant-scoped context service; a foreign project is a 404 and the run is not
  created; snapshot results are checked again.
* Model outputs may cite only references that were in the run's own context; `on_result` hooks take ids from the
  run's account and context, never from model text.
* Credentials are per account (`pjsmidnightlabs/<env>/ai/<account_id>/<provider>`); the secret name is built from the
  authenticated account id.
* There is no cross-account cache, index, vector store or shared conversation.

Tests: `backend/tests/test_ai_engine_context.py`, `backend/tests/test_ai_recommendations.py::test_tenant_isolation_get_list_decide`,
`backend/tests/test_ai_recommendations.py::test_cursor_cannot_cross_tenants`,
`backend/tests/test_ai_coord.py::test_feature_runs_are_tenant_scoped`,
`backend/tests/test_ai_pm_features.py::test_foreign_evidence_ids_are_rejected`,
`backend/tests/test_ai_engine_config.py::test_credentials_are_isolated_per_account`.

## Deletion

| What | How |
| --- | --- |
| Provider credential | `DELETE /v1/ai/providers/{provider}/credentials` — Secrets Manager `ForceDeleteWithoutRecovery` (no recovery window); audited |
| Conversation | `DELETE /v1/ai/conversations/{conversationId}` (or ✕ in the Command Center) — conversation and messages; audited |
| Knowledge document | `DELETE /v1/ai/projects/{projectId}/knowledge/{docId}`; audited |
| Run records and bodies | No delete endpoint; they expire by retention. Lower `prompt_retention_days` / `run_retention_days` to shorten it for new runs. |
| Recommendations | No delete endpoint; expired by TTL (see above). |
| Code reviews, snapshots and findings (v0.7) | No delete endpoint; they expire after 180 days. Dismissing a finding does not delete it. |
| Usage records | No delete endpoint; 400-day TTL. |
| Data already sent to a provider | Governed by the provider's retention (table above); the platform cannot delete it. |

## Customer-level configuration (spec §59) — what exists in v0.6

| Control | v0.6 |
| --- | --- |
| Permitted AI providers | Yes: `allowed_providers`, data-handling acknowledgement per provider, explicit fallbacks |
| Permitted projects | Partial: runs are per project and per account; per-project routing exists, but there is no per-project AI allow/deny list |
| Repository content access | v0.7: only content a person supplies with a review request, for a repository tracked by the account and linked to the project; no GitHub fetch from deployed environments; no per-repository AI opt-out beyond not linking the repository |
| QA evidence access | Evidence files are never read. v0.7 sends evidence metadata; the tester's evidence description only with `visual_qa_include_notes` (default off, all QA features); visual QA is opt-in per project, metadata only |
| External provider data sharing | Provider allow-list and acknowledgement only; no per-data-class sharing policy |
| Conversation retention | Fixed at 90 days (not configurable per account) |
| Report retention | Reports are runs: `run_retention_days` |
| Knowledge base retention | Per document (`retention_days`) |
| AI usage retention | Fixed at 400 days |
| Sensitive data handling | Pattern-based secret redaction and e-mail masking; no PII classification |

## Commercial-readiness gaps

v0.6 is suitable for the owner's own projects and synthetic pilot data. Before offering AI features to customers, the
following are **not** in place:

* No data processing agreement (DPA) template, sub-processor list or customer-facing AI terms; no record of
  processing activities for the AI features.
* No contractual or technical verification of a provider's zero-retention or no-training arrangement; the platform
  relies on the provider's default API terms and the owner's acknowledgement.
* No per-customer region or residency choice beyond the Bedrock `us.` default.
* No PII detection or classification; redaction is pattern-based for secrets and e-mail addresses only.
* No self-service export of AI data, and no delete endpoint for runs, recommendations or usage records (they expire by TTL).
* Conversation and usage retention are fixed, not configurable per customer.
* No per-project AI opt-out and no per-data-class sharing policy (v0.7 visual QA is the only per-project opt-in).
* v0.7 code reviews keep redacted source snapshots for 180 days with no delete endpoint; secret redaction is
  pattern-based, so do not review code that contains unusual secret formats or personal data.
* Provider adapters other than Bedrock and OpenAI are not verified against the real services, and no real provider
  has been exercised from this repository yet ([pilot](pilot.md)).
* No external security or privacy audit has been performed. Before the v0.7 merge an independent, read-only internal
  code review of the v0.7 QA and code review features found no high-severity issue; its two medium and four low
  findings were fixed with regression tests (see the v0.7 CHANGELOG). The v0.6 features had no separate review.

Related: [security model](security.md), [providers](providers.md), [credentials](credentials.md),
[context and knowledge](context-and-knowledge.md), [ADR-0037](../architecture/adr/0037-ai-engine-architecture-and-safety-model.md).
