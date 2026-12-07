# QA integration foundation

A full QA platform (test plans, test runs, results, sign-off) is **out of scope for v0.2**. v0.2 only lays the
foundation so a future QA module can plug in without changing existing data or APIs. This page lists what exists now
and where a QA module would attach. The owner's manual release checks are in
[owner-qa-checklist.md](owner-qa-checklist.md) (that is release QA for this platform, not the QA product feature).

## What exists now

| Building block | Where | How QA would use it |
| --- | --- | --- |
| Activity event model | `backend/activity/service.py` | Categories already accept `qa` (also `deployment`, `ai`, `trello`); the category is the first segment of the dotted `type` (e.g. `qa.run.completed`). Severities: `debug`, `info`, `success`, `warning`, `error`. Events can reference projects, a repository and an agent, carry an actor, an https URL and a `details` object (max 8 KiB, `schema_version` 1). Retried producers pass a `dedupe_key` |
| Activity API | `GET /v1/activity` | Already filters by `category=qa`, `type=qa.` prefix, project, repository, agent, severity, date range and text |
| Agent reports | `POST /v1/report` | A QA agent can report today: `status` `testing` is a canonical active status (synonyms `test`, `qa`, `verifying`, `validating`); `session_id` and `execution.started_at/completed_at` create an execution record; `metadata` (≤ 50 flat key/value pairs) and `data` carry results such as counts; `git` ties the run to a repository, branch, commit or PR |
| Executions | `GET /v1/agents/{agentId}/executions` | One record per session/execution with status, reported status, assignment, git context, project ids and timestamps — the natural anchor for a test run |
| Correlation | `backend/correlation/service.py` | Explicit git identifiers already link a run to commits, PRs and workflow runs; warning codes are an open list rendered generically by the UI |
| Project status | `projects/service.py` | `testing` and `ready_for_release` exist as **user-set** statuses; nothing (including QA results) changes them automatically |
| Project settings | `projects/service.py` (`SETTINGS_RULES`) | Validated integer settings per project; a QA setting is added by extending the rules (unknown keys are rejected today) |
| Project metadata | `metadata` on projects | ≤ 50 flat key/value pairs for free-form configuration |
| Audit log | `record_audit` | Append-only record for QA sign-off or configuration changes |
| Module registry | `frontend/src/modules/registry.tsx` | A QA module registers its navigation entry and routes; the activity timeline component can be embedded with a fixed scope |
| Storage | `pml-platform` | New item families fit the account- or project-prefixed key scheme ([database.md](../architecture/database.md)) without changing existing tables |

## What a QA module would add (future, not implemented)

* QA entities (e.g. test plans, runs, cases, results) as new `pml-platform` item families under `ACCT#<account_id>`
  with their own retention.
* Producers emitting `qa.*` activity events (run started/completed/failed, sign-off), with dedupe keys.
* Dashboard routes under a new prefix (e.g. `/v1/qa/...`) behind the existing Cognito authorizer, added to
  `DASHBOARD_ROUTES` in `amplify/pml/resources.ts` and the dashboard handler's route table.
* A `qa` entry in the module registry with its pages, and `qa` added to the activity filter's category list (the UI
  offers agent, GitHub, project and system today; the API already accepts `qa`).
* Optional QA-specific warnings in the correlation layer (for example a PR marked ready without a passing run), kept
  to the rule that unknown results stay unknown.

## Out of scope for v0.2

No QA data model, API routes, pages, scheduling, result ingestion format, reports or automatic status changes exist.
Nothing in v0.2 infers project or agent status from QA results.
