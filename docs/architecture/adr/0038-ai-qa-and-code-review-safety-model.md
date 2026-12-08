# ADR-0038: AI QA Manager and AI Code Review — advisory results, exact snapshots, no external writes

* Status: Accepted (v0.7)
* Related: [ADR-0037](0037-ai-engine-architecture-and-safety-model.md) (one engine, recommendations only, operating
  modes, approval binding), [ADR-0036](0036-ai-infrastructure-foundation.md) (AI stack and credential boundary),
  [AI Engine contract](../ai-engine-contract.md) (§7 change log), [AI QA Manager](../../ai/qa-manager.md),
  [AI Code Review](../../ai/code-review.md), [AI release readiness](../../ai/release-readiness.md)

## Context

v0.7 adds AI help for quality assurance (test plan and case generation, a manual QA assistant, visual QA, regression,
coverage, defect and automated test failure analysis) and for engineering review (code, security and architecture
reviews of commits, incremental reviews, release readiness). These features touch exactly the records that decide
whether software is released: test results, defects, review findings and release approvals. A model that could mark a
test as passed, close a defect, approve a release or post to GitHub would turn an unverified opinion into a quality
gate, and prompt injection in a diff, log or defect description could steer it.

Constraints: the v0.6 engine contract stays at version `"1"` (additive changes only); no new stack, function,
queue, table or environment variable; the core (`pml`) stack is frozen, so the AI functions do not get the GitHub App
credentials in v0.7; no paid provider call in CI.

## Options considered

1. **Let AI write QA results and review statuses directly** (for example mark a regression test as passed when the
   analysis finds no risk, resolve a finding when the next commit changes the file). Fast, but it makes AI output a
   quality gate and gives prompt injection a write path.
2. **Review whatever the model is told the code is** (send the diff, trust the model's file and line references).
   Simple, but references cannot be checked, and an old commit could be reviewed as the current code.
3. **Advisory features on the shared engine, server-side ground truth for every reference, people for every state
   change (chosen).**

## Decision

### QA: AI proposes, people execute

* QA features are ordinary engine features (`backend/ai_features/qa_*.py`) started with `POST /v1/ai/runs`. No output
  schema has a result, status or pass/fail field for a test.
* Their only effect is **pending** recommendations of existing kinds (`qa_plan`, `regression_tests`, `defect`,
  `task`). Two executors were added to the existing `qa_plan` kind (`create_test_cases`, `create_plan_with_cases`);
  they call the QA Manager's own `create_case`/`create_plan`, create **drafts** tagged `ai-generated` and
  `needs-review`, skip duplicate titles and refuse anything that carries a result or a non-draft status.
* Defects are never transitioned by AI. Measured QA facts and AI findings are kept in separate sections of the AI QA
  dashboard.
* Visual QA is opt-in **per project** (`PUT /v1/ai/qa/settings`, all off by default) and sends evidence **metadata**
  only: the engine contract has no image channel, so no image bytes, URLs or object keys reach a model. External
  providers are refused for visual QA unless the owner allows them.

### Code review: authorized snapshots bound to one SHA

* A review names one repository (tracked by the account and linked to the project), one target and one head commit
  SHA. The server builds a **snapshot** (redacted line by line, bounded) and stores it with the review; findings are
  validated against that stored snapshot. A reference outside it is kept for transparency but flagged as unverified;
  code evidence shown with a finding is extracted from the snapshot by the server, never copied from model text.
* Sources: `supplied` (the person's diff or files; labelled `verified_against_github: false`) and `github`
  (read-only `GET` calls through the GitHub Manager client; a pull request whose head moved is refused). The AI
  functions have no GitHub App credentials in v0.7, so the GitHub source answers `409 review_source_unavailable` in
  deployed environments. Granting them is a later, separate infrastructure decision.
* Review features have no `on_result` hook: findings are materialized from the stored, validated run output when a
  review is read. Incremental reviews mark earlier findings (`still_present`, `potentially_addressed`, `stale`,
  `carried_forward`) but never resolve them; only people change finding statuses, with reasons and evidence; security
  findings stay `suspected` until a person confirms them with evidence.
* Nothing is posted to GitHub (`github_posting: "disabled"`); copyable comment and prompt texts are offered instead.
  Reviews start only on a person's request (`automatic_reviews: "off"`).

### Release readiness: deterministic gates are the authority

* The QA Manager's deterministic gates and the owner's decision remain the only release authority. The AI readiness
  analysis is shown next to them, **clamped** so it is never more permissive than the gates allow, with
  `formal_approval: false` in every response. It never records an approval, changes an assessment or a release
  candidate, merges or deploys.
* The verification ledger counts AI reviews as `ai_recommendation` evidence only: any number of AI reviews is not
  independent verification.

### Untrusted data

Diffs, source files, commit messages, tool output, prior findings, defect descriptions, logs, coverage reports and
tester notes are data: wrapped as untrusted context, redacted, size-limited and never followed. Every feature has
prompt-injection fixtures and simulated evaluation cases with canaries (`qa_features`, `review_features` datasets).

## Consequences

* AI cannot pass a test, close a defect, resolve a finding, approve a release or write to GitHub, whatever a model or
  an injected instruction says; the cost is extra clicks for people.
* Code review in deployed environments needs a pasted diff until the AI functions get read-only GitHub App
  credentials; supplied content is the person's assertion, which the review labels as such.
* Visual QA is weak until the engine gains an image channel (metadata and notes only).
* Redacted source snapshots are stored for 180 days with no delete endpoint ([data privacy](../../ai/privacy.md)).
* Simulated runs prove the controls, not model quality; real-provider behaviour is verified only in the
  [controlled pilot](../../ai/pilot.md) and the [v0.7 owner QA](../../qa/v0.7-owner-qa.md).
