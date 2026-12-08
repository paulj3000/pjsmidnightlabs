# AI code review findings (v0.7)

Findings are the structured result of an [AI code review](code-review.md) (spec sections 36-38 and 40-41). Each is an
**AI recommendation** to verify, not verification of software behaviour and not an approval.

## Finding schema (section 37)

The model returns, per finding:

| Field | Meaning |
| --- | --- |
| `file_ref`, `line_start`, `line_end` | the snapshot file it refers to (`file:fNNN`) and the new-side line range, or `null` |
| `category` | one category of the review kind (below) |
| `severity` | `critical`, `high`, `medium`, `low` or `informational` |
| `title`, `explanation`, `impact` | what is wrong, why, and what it affects |
| `recommended_correction`, `recommended_tests` | the suggested fix and tests to add |
| `limitations` | what the reviewer could not see or check |
| `standard` | `project_standard` (from the project knowledge base) or `general_recommendation` |
| `evidence_refs` | the context items it is based on (validated by the engine) |

The server adds the reviewed SHA, the verified location (`file_path`, `line_start`, `line_end`), the model's original
claim (`reference`), **code evidence extracted from the stored snapshot** (never text from the model), the status,
history, security confirmation, incremental marker, linked task and proposals, the `Simulated` label and copyable
texts.

### Categories

* **Code** (section 36): functional correctness, maintainability, readability, architecture consistency, error
  handling, input validation, authentication, authorization, multi-tenant isolation, data integrity, concurrency,
  race conditions, resource management, logging, performance, backward compatibility, API compatibility,
  infrastructure safety, security, test coverage, documentation, dependency risk.
* **Security** (section 40): authentication, authorization, cross-account access, credential exposure, unsafe input
  handling, injection, insecure API endpoints, excessive IAM permissions, public storage exposure, unsafe
  dependencies, sensitive logging, insecure remote execution, unsafe file access, resource exhaustion, missing rate
  limits, other.
* **Architecture** (section 41): module boundaries, service responsibilities, code duplication, dependency structure,
  database access, API design, event processing, observability, scalability, reliability, operational complexity,
  infrastructure cost, maintainability, technical debt.

## Reference validation

Every reference is checked against the stored snapshot of the review:

| `reference.status` | When | Shown as |
| --- | --- | --- |
| `verified` | the file was given to the model and every line of the range is visible in the snapshot | location with code evidence |
| `verified_file` | file-level finding (no lines) on a file that was given to the model | file only |
| `invalid_lines` | lines outside the visible snapshot (or spanning a gap), or lines without a file | **Unverified reference** |
| `unknown_file` | a file that is not in the snapshot, or that was cut from the model's context | **Unverified reference** |
| `not_applicable` | no file and no lines | no location |

An invalid reference is never shown as valid: the location fields are `null`, the model's claim is kept in
`reference` for transparency, no source context is offered and the dashboard counts it under "Unverified references".
Evidence citing anything outside the run's context fails the run (`ai_output_invalid`).

## Status workflow

| From | To |
| --- | --- |
| `open` | `acknowledged`, `assigned`, `addressed`, `dismissed`, `accepted_risk`, `superseded` |
| `acknowledged` | `open`, `assigned`, `addressed`, `dismissed`, `accepted_risk`, `superseded` |
| `assigned` | `open`, `acknowledged`, `addressed`, `dismissed`, `superseded` |
| `addressed` | `open`, `awaiting_verification`, `superseded` |
| `awaiting_verification` | `open`, `verified`, `superseded` |
| `verified`, `dismissed` | `open` |
| `accepted_risk` | `open`, `dismissed`, `superseded` |

* `dismissed`, `accepted_risk`, `verified` and `superseded` need a **reason**; `verified` also needs **evidence**
  (for example a QA run or test report); `assigned` needs an existing task of the project; `superseded` names the
  superseding finding. A dismissal keeps its reason and evidence.
* Only people change statuses (`POST .../status`, audited as `ai.review.finding_updated`, with `expected_version` for
  optimistic concurrency). The AI never resolves or verifies a finding.
* **Security findings** start as `suspected`. Only a person can mark one `confirmed`, and only with evidence.

## Incremental reviews (section 38)

A review with `base_review_id` continues the base review's **thread**. It reviews only the files changed between the
base review's head and the new head (GitHub comparison, or the supplied diff) and receives the unresolved prior
findings of those files as context.

* A finding matching an existing finding of the thread (same category, file and normalized title) is **not reported
  again**: the existing finding is marked `still_present` and attributed to the new SHA. Duplicates within one review
  are suppressed too. Dismissed findings are not reopened.
* Unresolved prior findings that were not reported again are marked:
  * `potentially_addressed` when their file changed (it stays open: **never resolved automatically**);
  * `stale` when their file was removed;
  * `carried_forward` when their file did not change (still attributed to the older SHA);
  * `needs_reevaluation` when they have no file.
* The base review is marked as superseded and shown as **out of date**.
* Same SHA again: `409 review_up_to_date`. Different project, repository, kind or pull request:
  `409 review_base_mismatch`. The base must have completed.

## Proposals (section 39)

`POST .../propose` with `action`:

| Action | Recommendation kind | Executor (existing) | Result after approval and apply |
| --- | --- | --- | --- |
| `corrective_task` | `task` | `create_task` | backlog task (draft) in the Task Manager |
| `qa_plan` | `qa_plan` | `create_plan` | draft QA plan |
| `defect` | `defect` | `create_defect` | defect in the QA Manager |

The recommendation is created as `proposed` with the finding as evidence (`finding:<id>`); nothing changes until an
owner approves and applies it in the Recommendation Center (Assisted or Policy mode). Closed findings cannot be
proposed (`409 finding_closed`). Review runs never create recommendations by themselves. Proposing is idempotent
per finding and kind: while a recommendation of that kind proposed from the finding is still open (draft, proposed,
awaiting approval or approved), a repeated request returns it (`200`, `existing: true`) instead of creating another.
