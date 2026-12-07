# Test plans

A test plan is an ordered list of test cases with the context they are run in: a subsystem or feature, a target
release, a repository and branch, an environment, testers, prerequisites and acceptance criteria. Runs are started
from plans ([manual execution](manual-execution.md)).

## Fields

| Field | Notes |
| --- | --- |
| `name` | Required, up to 200 characters |
| `description`, `prerequisites`, `acceptance_criteria` | Free text, up to 5,000 characters each |
| `subsystem`, `feature`, `owner` | Up to 200 characters. `subsystem` is also used by the overview filter and by regression rules |
| `priority` | `critical`, `high`, `medium` (default) or `low` |
| `target_release` | Up to 100 characters; used by the overview's release filter |
| `repository`, `target_branch` | `owner/name` and a branch name |
| `environment` | `dev`, `staging` or `prod` |
| `assigned_testers` | Up to 50 names or agent ids (`agt_…`). The first agent id makes the plan show on that agent's page |
| `status` | `draft` (default), `ready`, `in_progress`, `blocked`, `completed`, `archived` |
| `metadata` | Small key/value map |
| `case_ids` | Only when creating; afterwards use the plan's case list (below) |

Plan statuses are set by people; nothing changes a plan's status automatically.

## Cases in a plan

* A plan holds up to 500 cases in a fixed order (`PUT /v1/qa/projects/{projectId}/plans/{planId}/cases` with
  `case_ids` in the wanted order).
* A case can be **pinned** to a version (`pinned_versions: {"tc_…": 3}`). Runs then execute that version even after
  the case is edited. Unpinned cases run at their current version at the moment the run starts.
* Archived cases cannot be added and are left out of new runs.

## Progress

The plan page shows, for every case currently in the plan, its latest **finalized** result taken from the plan's
runs (the 50 most recent runs that were not aborted). A case without a finalized result counts as `not_run`.
The plan pass rate is `passed / (total − not_run − not_applicable)`, shown as `—` when nothing has been executed.
Skipped and blocked results lower the pass rate; they never count as passed.

## Duplicate and archive

* **Duplicate** creates a new `draft` plan named "Copy of …" (or the name you give) with the same fields, cases and
  pinned versions. Runs and results stay with the original.
* **Archive** sets the status to `archived`. Archived plans keep their runs and history but cannot start new runs.

## Concurrency and audit

Every write sends the plan's `version` as `expected_version`. If someone else saved first, the API answers
`409 version_conflict` and the page asks you to reload. Plan creation is recorded as `qa.plan_created` activity;
updates and archiving go to the audit log.

## Tips

* Make one plan per release candidate and environment; the release readiness `manual_plans` gate uses the latest
  completed run of each configured plan on the release commits.
* Use the [self-test plan](self-test-plan.md) as a model for a full platform regression plan.
