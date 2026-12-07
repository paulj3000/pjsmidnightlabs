# AI release readiness (v0.7)

The QA Manager's **Release Readiness Manager** evaluates release candidates against deterministic quality gates
(manual QA plans, automated tests, GitHub checks, code review approvals, defect thresholds, regression, owner
approval). That evaluation is the **only authority**; only the owner's approval decision in the QA Manager approves a
release. The AI release readiness analysis (`review.release_readiness`, spec section 43) sits next to it and is
**advisory**.

## What the AI analysis does

`POST /v1/ai/projects/{projectId}/releases/{rcId}/readiness` starts a run that reads:

* the release candidate (name, environment, commits, gates);
* the latest deterministic assessment, one item per gate result (`gate:<gateId>.<result>`), or
  `gate:none.unassessed`;
* owner decisions;
* unresolved AI review findings of the project (labelled as AI recommendations).

It returns a summary, critical blockers, outstanding verification, known risks, mitigations, suggested QA actions, a
recommended decision (`do_not_release`, `insufficient_information`, `release_after_blockers_resolved`,
`ready_for_owner_decision`), a rationale, missing information and limitations.

## Gates stay authoritative

`GET /v1/ai/projects/{projectId}/releases/{rcId}/readiness` returns both side by side:

* `authoritative`: the deterministic status, gate results and owner decision, unchanged;
* `ai_advisory`: the latest AI run with its recommended decision and the **effective** AI recommendation, clamped so
  it is never more permissive than the gates allow:

| Deterministic result | Most permissive AI recommendation shown |
| --- | --- |
| not assessed | `insufficient_information` |
| blocked, or any required gate failed | `do_not_release` |
| in progress / incomplete gates | `release_after_blockers_resolved` |
| ready for approval | `ready_for_owner_decision` |

When the model attempts to override a gate, `conflicts_with_gates` is true and the page says so. The response always
carries `formal_approval: false` and the decision authority statement.

The AI analysis never runs or changes an assessment, never records an approval, never changes the release candidate
status, never merges and never deploys. It is subject to the account's AI budgets and concurrency limit like any run.

## Page

**/ai/review/readiness**: choose a project and a release candidate; the deterministic result is shown first as
authoritative, then the AI analysis labelled advisory (and Simulated where applicable).

## Tests

`backend/tests/test_ai_review_release.py` (a model that tries to declare a blocked release ready is clamped to
`do_not_release`; no approval is recorded; the release candidate is unchanged; tenant isolation),
`backend/tests/test_ai_review_evals.py` (blocked, ready, unassessed and injection cases) and
`frontend/src/pages/app/ai/review/__tests__/ReleaseReadiness.test.tsx`.
