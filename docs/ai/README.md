# Shared AI Engine (v0.6)

The Shared AI Engine is the one place where PJS Midnight Labs talks to AI providers. Feature modules (PML02 project
management features, PML03 quality and engineering features) register a feature and receive a validated, labelled,
budgeted result; they never touch provider code, credentials or prices.

| Topic | Document |
| --- | --- |
| Feature-module contract (registration, run lifecycle, errors, testing) | [../architecture/ai-engine-contract.md](../architecture/ai-engine-contract.md) |
| Providers, support level, data handling, setup | [providers.md](providers.md) |
| Credentials (Secrets Manager, never echoed) | [credentials.md](credentials.md) |
| Route classes, model catalog, fallback policy | [routing.md](routing.md) |
| Budgets, reservations, usage, notifications | [budgets.md](budgets.md) |
| Context retrieval and the project knowledge base | [context-and-knowledge.md](context-and-knowledge.md) |
| Security model, prompt injection, residual risks | [security.md](security.md) |
| Evaluation (CI simulated, opt-in real runner) | [evaluation.md](evaluation.md) |
| Infrastructure, IAM and operations | [operations.md](operations.md) |
| Command Center (natural-language requests routed to analyses) | [command-center.md](command-center.md) |
| Recommendation Center (preview, approval binding, executors) | [recommendations.md](recommendations.md) |
| Operating modes (advisory, assisted, policy) | [operating-modes.md](operating-modes.md) |
| Agent coordination, prompt generator, multi-agent planning, execution monitoring | [agent-coordination.md](agent-coordination.md) |
| AI Project Manager features, reports and scheduling (PML02) | [project-manager.md](project-manager.md) |
| AI Code Review Manager: reviews of exact commits, findings, verification, workflows (v0.7, PML05) | [code-review.md](code-review.md), [code-review-findings.md](code-review-findings.md), [code-review-workflows.md](code-review-workflows.md) |
| AI release readiness (deterministic gates authoritative, AI advisory) | [release-readiness.md](release-readiness.md) |
| AI QA Manager: features, routes, dashboard, never-pass guarantees (v0.7, PML04) | [qa-manager.md](qa-manager.md) |
| AI test plan and test case generation (draft cases) | [qa-test-generation.md](qa-test-generation.md) |
| Visual QA (opt-in, private evidence, metadata only) | [qa-visual.md](qa-visual.md) |
| Regression, coverage, defect and automated test failure analysis | [qa-analysis.md](qa-analysis.md) |
| Production defaults and the tests that enforce them | [production-defaults.md](production-defaults.md) |
| Data privacy: what is sent, retention, deletion, commercial-readiness gaps | [privacy.md](privacy.md) |
| Controlled real-world AI pilot (first real provider use) | [pilot.md](pilot.md) |
| Architecture decision: AI Engine architecture and safety model | [ADR-0037](../architecture/adr/0037-ai-engine-architecture-and-safety-model.md) |
| Architecture decision: AI QA Manager and AI Code Review (v0.7) | [ADR-0038](../architecture/adr/0038-ai-qa-and-code-review-safety-model.md) |
| Owner QA (QA-V06-01 … QA-V06-13, importable) | [../qa/v0.6-owner-qa.md](../qa/v0.6-owner-qa.md) |
| Owner QA v0.7 (QA-V07-01 … QA-V07-12, importable) | [../qa/v0.7-owner-qa.md](../qa/v0.7-owner-qa.md) |

## Safe defaults

* AI is **off** twice: the platform flag `PML_AI_ENABLED` (build environment, default `false`) and each account's own
  `enabled` setting (default `false`). While either is off, work requests return `409 ai_disabled` and nothing is
  queued; the worker's SQS event source mapping is not even enabled while the platform flag is off.
* Paid providers stay unusable until the owner allows the provider, acknowledges its data handling, stores a
  credential (or the operator enables Bedrock with `PML_AI_BEDROCK_ENABLED=true`) **and** sets daily and monthly
  AI budgets. A paid model without a configured price is refused.
* Operating mode defaults to **Advisory**. In every mode (Advisory, Assisted, Policy) AI only produces data —
  recommendations, summaries, drafts. Nothing the engine produces is executed; approvals, WIP limits, budgets and the
  emergency stop of the Orchestrator still apply to anything a human decides to do.
* The **Simulated** provider exists for CI, local development and demos. It must be selected explicitly, its results
  are labelled `Simulated` in the run, usage records and API, and it costs nothing.

## Request flow

```
UI / feature module ──POST /v1/ai/runs──▶ AI API Lambda
    checks: AI enabled, feature, input schema, project ownership, route + budget pre-check, idempotency,
            per-account concurrency cap ──▶ run record (queued) ──▶ SQS (ai.run envelope) ──▶ 202
AI worker Lambda ◀── SQS
    lease run ─▶ context (tenant-scoped, redacted, size-budgeted) ─▶ prompt (untrusted data blocks)
    ─▶ route (allowed provider/model chain) ─▶ budget reservation (atomic) ─▶ provider call (no tools)
    ─▶ settle/release usage ─▶ schema + evidence validation (one repair) ─▶ run record + audit
UI ──GET /v1/ai/runs/{runId}──▶ status, output, usage, cost estimate, provenance, "Simulated" label
```

All AI endpoints live on the separate AI API (`amplify/ai`, `backend/ai_api`), never on the core API.
