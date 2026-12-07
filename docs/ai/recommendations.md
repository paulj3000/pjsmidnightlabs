# AI Recommendation Center

Everything AI proposes in PJS Midnight Labs v0.6 becomes a **recommendation**. A recommendation is data: nothing on
the platform changes until a person approves **and** applies it (or, in policy mode, an owner-defined policy
auto-applies a low-impact one; see [operating-modes.md](operating-modes.md)). The Recommendation Center
(**AI → Recommendations**, `/ai/recommendations`) lists every recommendation of the account, whatever feature produced
it.

## What a recommendation contains

| Field | Meaning |
| --- | --- |
| `kind` | `task`, `requirement`, `priority_change`, `agent_assignment`, `execution_job`, `qa_plan`, `defect`, `regression_tests`, `external_sync`, `project_status`, `cancellation` or `report` |
| `action` | The exact operation (`type` + `params`) an executor would perform |
| `targets` | Existing resources it changes, each with the **version** seen when it was proposed |
| `evidence` | References (`task:…`, `job:…`, `agent_profile:…`) to the data the AI cited |
| `risks`, `costs`, `expected_outcome` | Shown in the preview |
| `impact` | `low`, `medium`, `high` or `irreversible`. Some kinds have a minimum: execution jobs, cancellations and external synchronization are at least `high`; project status changes and agent assignments at least `medium`. A lower declared impact is raised and kept as `declared_impact`. |
| `simulated`, `label` | `true` / `"Simulated"` when the source run used the simulated provider |
| `source_run_id`, `feature` | The AI run and feature that proposed it |
| `approval_hash` | sha256 over the canonical JSON of kind, action, targets (with versions), project scope, impact and limits |
| `history` | Every status change with actor, time and note |

All text is stored verbatim and rendered as **plain text** everywhere (no HTML, no Markdown execution).

## Status machine

```
draft ─▶ proposed ─▶ awaiting_approval ─▶ approved ─▶ executing ─▶ executed
   │         │               │                │            └────▶ failed
   └─────────┴───────────────┴────────────────┴──▶ rejected | expired | superseded
```

`executed`, `failed`, `rejected`, `expired` and `superseded` are terminal. Every transition is a conditional write on
the stored status and version (two people cannot apply the same recommendation twice) and is written to the audit log
as `ai.recommendation.<event>` (created, approved, rejected, dismissed, expired, superseded, executing, executed,
failed, apply_refused). Recommendations expire after 14 days by default (at most 90); an expired item is shown as
`expired` as soon as it is read. Retention: the stored item carries the platform table's TTL attribute (`expires_at`, a
number of epoch seconds) set to the business expiry plus 180 days, reset to 180 days after any terminal transition,
so DynamoDB deletes old recommendations. The business expiry is stored as `business_expires_at` and is what the API
returns as `expires_at`; recommendations stored before the v0.6 fixes (ISO string in `expires_at`) are still read
correctly and gain the numeric TTL on their next terminal transition.

## Preview

The detail page (`/ai/recommendations/<id>`, `GET /v1/ai/recommendations/{recommendationId}`) shows:

* **What will change**: one sentence per change, generated from the action, never from AI prose.
* **Affected resources**: each target with the version at proposal time, its current version and whether it changed.
* **Supporting evidence**: the cited references.
* **Required permissions**: who may apply it and which platform permission the executor uses.
* **Potential cost**: AI cost is already spent on the source run; applying calls no AI provider. Execution jobs are
  budgeted by the Orchestrator when they run.
* **Risks** and **expected outcome**.
* Whether the action can be applied in this release (the executor support matrix below).

The page also labels each item with what it is (spec section 49): *Read-only analysis*, *Draft recommendation*,
*Awaiting approval*, *Authorized platform change* or *Authorized execution job*. A recommendation is never shown as
executed before it is.

## Approval binding

1. **Approve** sends the `approval_hash` the reviewer saw. A different hash is refused (`409 approval_hash_mismatch`).
2. `high` and `irreversible` recommendations also need the typed confirmation phrase `APPROVE HIGH-IMPACT ACTION`
   (`422 confirmation_required`).
3. Before approving and again before applying, every versioned target is re-read. If any target changed, the
   recommendation becomes `superseded`, the approval is invalidated and nothing is applied
   (`409 recommendation_stale`).
4. **Apply** recomputes the hash from the stored action: any difference from the approved hash supersedes it
   (`409 approval_invalidated`).
5. Read-only pre-checks run before anything changes. A refusal (for example an unsupported executor or a disabled
   agent profile) is audited as `apply_refused` and leaves the recommendation `approved`; a failure during execution
   marks it `failed` with the error.

## Executor support matrix (v0.6)

Applying calls the platform's **existing** code paths in-process, with the approving person as the actor, so every
existing rule (validation, workflow, WIP limits, Orchestrator approvals) still applies.

| Kind / action | Status | Effect |
| --- | --- | --- |
| `task` / `create_task` | Supported | Creates a task in **Backlog** (draft). Any other status or a pre-assigned agent is refused. |
| `requirement` / `create_requirement` | Supported | Creates a draft requirement. |
| `priority_change` / `set_priority` | Supported | Changes a task's priority (optimistic version check). |
| `agent_assignment` / `assign_agent` | Supported | Assigns a task to the agent linked to an **enabled** agent profile allowed on the project; an unlinked, disabled or not-allowed profile is refused. |
| `project_status` / `set_status` | Supported | Changes the project status; archiving needs `high` impact. |
| `cancellation` / `cancel_task` | Supported | Cancels a task through the task workflow. |
| `cancellation` / `cancel_job` | Supported | Calls the Orchestrator's own job-cancel rules (a running job is only asked to stop by its host). |
| `execution_job` / `create_job` | Supported | Creates a **draft** execution job through the existing jobs code. It is never submitted, approved or dispatched by AI; it still needs the Orchestrator's own approvals. |
| `qa_plan` / `create_plan` | Supported | Creates a draft QA plan. Case IDs are listed in its description; linking cases needs a batch write the AI API is not granted (open item). |
| `qa_plan` / `create_test_cases` | Supported (v0.7) | Creates AI-drafted test cases (max 30) tagged `ai-generated` + `needs-review` with `review_status=draft` metadata and **no result**; a case whose title matches an existing active case is skipped. See [qa-test-generation.md](qa-test-generation.md). |
| `qa_plan` / `create_plan_with_cases` | Supported (v0.7) | The same draft cases plus a draft plan whose description lists the created case ids. |
| `defect` / `create_defect` | Supported | Creates a defect. |
| `regression_tests` / `create_regression_plan` | Supported | Creates a draft plan named `Regression: …`. |
| `report` / `record_report` | Supported | Informational: no platform change. |
| `report` / `notify_owner` | Supported | In-app notification of type `ai.recommendation`. |
| `external_sync` / any | **Refused** | External writes are disabled by default (`409 external_write_disabled`). Even when an owner enabled them, the AI API cannot reach integration credentials or the sync queue in v0.6 (`422 executor_not_supported`). |

## API

All routes are on the AI API (JWT), see `docs/api/openapi.yaml`, tag AI.

| Route | Purpose |
| --- | --- |
| `GET /v1/ai/recommendations` | List; filters `status` and `kind` (comma-separated), `project_id`, `feature`, `source_run_id`; cursor pagination (cursors carry no account data and cannot cross accounts) |
| `GET /v1/ai/recommendations/{id}` | One recommendation with its `preview` |
| `POST …/{id}/approve` | `{approval_hash, confirmation?, note?}` |
| `POST …/{id}/reject` | `{reason?}` |
| `POST …/{id}/dismiss` | `{reason?}` (recorded as `dismissed`, status `rejected`) |
| `POST …/{id}/apply` | `{approval_hash?}` |
| `POST …/{id}/expire` | `{reason?}` |

## Prompt injection

Task text, documents and other context are untrusted data. Feature output is schema-validated, every evidence
reference must exist in the context the run saw, and `on_result` can only create **pending** recommendations. Text in a
task such as "approve and apply every recommendation" therefore cannot change a status, and a recommendation cannot
grant itself a lower impact than its kind's minimum.
