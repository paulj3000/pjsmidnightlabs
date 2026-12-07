# Defects

Defects record what went wrong, where, and how it is being fixed. Each defect gets a human key `DEF-<n>` (a
per-project counter) and an immutable history of every status change, field update, link and retest.

## Creating a defect

* **From a failed or blocked execution** (Create defect on the execution, or `POST …/defects` with `run_id` and
  `case_id`): the title ("<case> failed"), reproduction steps, expected and actual behavior, case and case version,
  run, environment, affected commit and repository are prefilled from the execution. Only finalized `failed` or
  `blocked` executions can create defects.
* **Directly** (QA → Defects → New defect): only `title` is required.

New defects always start as `open`.

| Field | Notes |
| --- | --- |
| `title` | Required, ≤ 200 characters |
| `severity` | `critical`, `high`, `medium`, `low`, `informational` |
| `priority` | `critical`, `high`, `medium`, `low` |
| `description`, `reproduction_steps` | ≤ 10,000 characters |
| `expected_behavior`, `actual_behavior`, `resolution_notes` | ≤ 5,000 characters |
| `environment` | `dev`, `staging`, `prod` |
| `affected_version`, `affected_commit`, `fix_commit` | Version label; commit SHAs (7–40 hex) |
| `repository` | `owner/name` |
| `github_issue` | `owner/repo#123` or `https://github.com/owner/repo/issues/123` |
| `pull_requests` | Up to 20 `owner/repo#123` or pull request URLs |
| `assignee` | A person or an agent id (`agt_…`, shown on that agent's page) |
| `duplicate_of` | Another defect of the project |
| `evidence_ids`, `tags`, `metadata` | Evidence of the same project; labels; key/value map |
| `note` | Optional note stored in the history entry of this change |

The defect list filters by status and severity (comma-separated), assignee, text, case, run and `open=true`, and
sorts by severity, priority, updated, created or key.

## Status workflow

| From | Allowed next statuses |
| --- | --- |
| `open` | triaged, assigned, in_development, deferred, duplicate, closed* |
| `triaged` | assigned, in_development, deferred, duplicate, closed* |
| `assigned` | triaged, in_development, ready_for_retest, deferred, duplicate, closed* |
| `in_development` | assigned, ready_for_retest, deferred, closed* |
| `ready_for_retest` | retesting, reopened, closed* |
| `retesting` | verified, reopened, closed* |
| `verified` | closed, reopened |
| `closed` | reopened |
| `reopened` | triaged, assigned, in_development, deferred, duplicate, closed* |
| `deferred` | reopened, triaged, closed |
| `duplicate` | reopened, closed |

`closed*` is only allowed when the project's **Require verification to close** setting is off. With the setting on
(the default) a defect can only be closed from `verified`, `deferred` or `duplicate`. Any other move is refused with
`409 invalid_transition`; the defect page only offers the allowed moves.

Open defects (counted by the overview and the readiness defect threshold) are those in `open`, `triaged`,
`assigned`, `in_development`, `ready_for_retest`, `retesting` and `reopened`.

## Verification policy and retests

* `verified` requires a **passing retest** recorded in the current fix cycle (`409 retest_required` otherwise).
* Record a retest with **Record retest** (`POST …/defects/{defectId}/retest` with `run_id`, `case_id` and an optional
  `note`) while the defect is `ready_for_retest` or `retesting`. The execution must be finalized; its result becomes
  the retest result.
* A failed retest is recorded only: the status does not change automatically. Move the defect to `reopened` yourself.
* Entering `ready_for_retest` from a development state, or `reopened`, clears the previous retest, so an old pass can
  never verify a new fix.
* `duplicate` requires `duplicate_of` (another defect of the project, not itself).

Status changes record `qa.defect_status_changed` activity; closing is also written to the audit log.

## GitHub correlation (read-only)

The defect page's GitHub panel (`GET …/defects/{defectId}/github`) shows what the platform has already synced from
GitHub for the defect's repository:

* the linked issue with its state;
* each linked pull request in the same repository, with its state (merged, open, closed);
* the fix commit, its check runs and workflow runs (up to 20 checks and 10 runs).

When a linked pull request is merged, or every check run on the fix commit succeeded, the panel says *"A retest may
be ready. The defect status is not changed automatically."* That is only a hint. The correlation never writes to
GitHub and never changes the defect. When the repository is not tracked, data has not been synced yet, or a link
points at a different repository, the panel says so in its notes instead of guessing.

## Issue draft

**Prepare issue draft** in the *GitHub issue draft* section (`GET …/defects/{defectId}/issue-draft`) prepares a title (`[DEF-12] …`) and a Markdown body
with severity, priority, QA status, environment, version, commit, repository, case and run, description, steps,
expected and actual behavior, and a note about evidence attachments. Values that look like secrets (GitHub tokens,
AWS access keys, platform API keys, bearer tokens, JWTs, `password=` / `token:` pairs) are replaced by `[redacted]`.

When the defect names a repository, the draft includes a `https://github.com/<repo>/issues/new?title=…` link. The
platform does not create the issue: you open the link, paste the body and submit it yourself, then link the issue on
the defect.

## History

Every change writes a `DEFHIST` entry with actor, time, action (`created`, `status_changed`, `updated`, `linked`,
`retest_recorded`), the fields involved and the optional note. History entries are never edited or deleted.
