# Code review reports, verification and workflows (v0.7)

Companion to [AI code review](code-review.md): reports, the independent verification ledger (section 42), the
development lifecycle and workflow templates (sections 44-45), reporting (section 46) and how the platform reviews its
own development (section 47). Everything here is advisory or guidance; nothing runs automatically.

## Reports (section 46)

`GET /v1/ai/reviews/{reviewId}/report` returns the report as JSON (`format=json`, default) or Markdown
(`format=markdown`). It separates:

* **Current facts**: repository, pull request, reviewed SHA, base SHA, snapshot source and whether it was verified
  against GitHub, snapshot completeness, files, status, staleness, reference validation counts.
* **Historical information**: the base review of the thread, findings carried forward from older SHAs, and the
  decision history (every status change people made, with reasons and evidence).
* **AI recommendations (advisory)**: summary, findings, artifacts, missing information, limitations.

Simulated reviews are marked **Simulated** at the top. All untrusted text is escaped in Markdown (links, HTML and
emphasis are neutralized), so a report can be pasted into a pull request or document safely. Reports are generated on
request; report history and scheduled review reports are deferred.

## Independent verification (section 42)

`GET /v1/ai/reviews/{reviewId}/verification` lists the evidence for the reviewed commit, by type:

| Evidence type | Source |
| --- | --- |
| `ai_recommendation` | AI reviews of this SHA (never counts as verification) |
| `agent_reported` | status of tasks linked to the thread's findings (a claim, not evidence) |
| `automated_test_evidence` | automated test reports for the SHA (QA Manager) |
| `verified_github_activity` | GitHub checks and pull request reviews synced by GitHub Manager |
| `human_qa_evidence` | completed manual QA runs for the SHA |
| `formal_approval` | an owner approval of a release candidate containing the SHA |

The default policy lists implementation, an independent (human) code review on the reviewed head, the AI code review
(advisory), automated tests, manual QA and the owner's release approval. `independently_verified` is true only when every required step has non-AI evidence: the
development agent is never the sole authority on its own work, and any number of AI reviews is still not
verification. The policy is not customizable in v0.7 (`policy_customizable: false`).

## Development lifecycle (section 44)

`GET /v1/ai/review/workflow-templates` returns the 21-stage lifecycle from "Owner defines the project" to "Owner makes
the release decision", with the platform component and the control that applies at each stage (approvals, WIP
limits, budgets, emergency stop, deterministic gates). AI-assisted stages are marked advisory.

## Workflow templates (section 45)

Twelve built-in templates (new feature development, bug correction, major release, multi-agent development, QA
failure correction, regression testing, code review, security audit, architecture review, technical debt,
infrastructure improvement, production readiness) are lists of built-in step types only. Validation
(`templates.validate`) enforces:

* only known step types (no scripts, commands or URLs);
* at most 20 steps and at most 6 AI-assisted steps;
* a human decision before any step that changes work or releases;
* no recursion (templates cannot start templates or runs that start runs) and no spending outside the account's AI
  budgets.

Templates are **guidance**: the platform never executes a template. Custom templates are not available in v0.7
(`customization: "not_available"`).

## Self-management (section 47)

The platform's own development uses the same flow as any project:

1. Agents implement work through the Orchestrator (approvals, WIP limits, budgets, emergency stop).
2. GitHub Manager syncs the pull request and checks.
3. A person requests an AI code, security or architecture review of the exact head SHA (supplied diff until the AI
   API has GitHub read credentials).
4. People triage findings: dismiss with reasons, assign to existing tasks, or propose corrective tasks that the owner
   approves in the Recommendation Center.
5. Corrections get an incremental review; potentially addressed findings are verified by people with evidence.
6. Deterministic quality gates and the owner decide the release ([release-readiness.md](release-readiness.md)).

The AI reviewer never approves its own platform's changes, never merges and never deploys.
