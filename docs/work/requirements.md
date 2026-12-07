# Requirements

The Requirements Manager (v0.4) keeps lightweight software requirements next to the tasks that implement them and
the QA tests that prove them. It answers one question honestly: *is this requirement actually satisfied, and what is
the evidence?*

## Requirement fields

| Field | Notes |
| --- | --- |
| `key`, `number` | `REQ-<n>` from an atomic per-project counter |
| `title`, `description`, `business_justification` | Plain text |
| `acceptance_criteria` | Up to 50 `{id, text}` entries |
| `type` | business, functional, nonfunctional, technical, security, performance, accessibility, user_experience |
| `priority` | critical, high, medium, low |
| `status` | See the workflow below |
| `version` | Content version: the number of the latest immutable snapshot |
| `test_case_ids`, `defect_ids` | QA test cases and defects of the same project |
| `repositories` | Up to 20 `owner/name` repositories |
| created / updated | Who and when, plus an immutable history of every change and status move |

**Associated tasks** are not stored on the requirement: a task links to requirements through its own
`requirement_ids`, and the requirement page shows every task of the project that links to it (bounded read).

## Versions

Changing a content field (title, description, business justification, acceptance criteria, type or priority)
creates a new immutable snapshot `REQV#<id>#<version>` in the same transaction as the change, and bumps `version`.
Link and status changes do not create a version; they are recorded in the requirement history. Send
`expected_version` with edits; a mismatch is `409 version_conflict`.

* **Requirements → a requirement → Versions** lists every version; open one to see exactly what the requirement
  said at that time.
* API: `GET …/requirements/{requirementId}/versions` and `GET …/versions/{version}`.

## Workflow

| From | Allowed next statuses |
| --- | --- |
| draft | proposed, approved, rejected, deferred, archived |
| proposed | draft, approved, rejected, deferred |
| approved | in_development, deferred, rejected, proposed |
| in_development | implemented, approved, deferred |
| implemented | awaiting_verification, in_development |
| awaiting_verification | verified, in_development |
| verified | in_development (reopen when a defect is found), archived |
| rejected | draft, archived |
| deferred | proposed, approved, archived |
| archived | draft |

Any other move is `409 invalid_transition`.

### Verification rule

A requirement can move to **verified** only when all of these hold (otherwise `409 verification_incomplete` with the
list of what is missing):

1. at least one task links to the requirement;
2. every linked task that is not cancelled or archived is **verified** or **completed** (which only a user can do,
   with evidence for every acceptance criterion);
3. when test cases are linked, the latest finalized QA result of each linked test case is **passed**.

Code alone never verifies a requirement: commits, merged pull requests and green CI checks are shown as context, not
as proof. Only a signed-in user can make the transition.

## Traceability

Traceability follows the chain **Requirement → Task → (Agent execution) → Pull request → Automated test results →
Manual QA → Verification** using only data the platform already has. Nothing external is called and nothing is
written.

* **Requirement page → Traceability** (`GET …/requirements/{requirementId}/traceability`) shows, per linked task:
  the task status, linked pull requests with their synchronized state (open, merged, closed, or *not synchronized*),
  automated results for the task (passed/failed), manual QA results of the task's test cases
  (passed/failed/not run) and whether the task is verified. It also lists the requirement's test cases with their
  latest result and the open/closed defect counts.
* **Requirements → Traceability matrix** (`GET /v1/projects/{projectId}/traceability`) shows the same for every
  requirement of the project (up to 500; archived ones only with `include_archived=true`).

Each requirement gets a **verdict** and a plain-language **explanation** of how it was reached:

| Verdict | Meaning |
| --- | --- |
| `not_started` | No task links to the requirement, or every active linked task is still in backlog, planning or ready for development |
| `in_progress` | Work is under way but the verification rule does not hold yet |
| `failing` | A linked task is QA failed, an automated or manual result failed, a linked test case's latest result is failed or blocked, or a linked defect is open |
| `verified` | Every verification rule holds right now |
| `unknown` | Every linked task is cancelled or archived |

The verdict is computed live. If a requirement was marked verified but the evidence no longer holds (for example a
retest failed), the explanation says so; the status is not changed automatically.

## Linking

* From a **task**: add requirements in the task form (`requirement_ids`).
* From a **requirement**: link test cases, defects and repositories in the requirement form.
* From a **test case**: the v0.3 free-text `requirements` field on test cases is unchanged; v0.4 links are by id.

## API summary

| Method | Path |
| --- | --- |
| GET / POST | `/v1/projects/{projectId}/requirements` (filters `status`, `type`, `priority`, `q`) |
| GET / PATCH | `/v1/projects/{projectId}/requirements/{requirementId}` |
| POST | `/v1/projects/{projectId}/requirements/{requirementId}/transition` `{to, reason?, expected_version?}` |
| GET | `/v1/projects/{projectId}/requirements/{requirementId}/versions[/{version}]` |
| GET | `/v1/projects/{projectId}/requirements/{requirementId}/traceability` |
| GET | `/v1/projects/{projectId}/traceability` |
