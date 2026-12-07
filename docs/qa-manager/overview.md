# QA Manager

The QA Manager (v0.3) brings test planning, manual execution, defect tracking, evidence, automated test results,
regression selection and release readiness into Pjs Midnight Labs, next to the projects, agents and GitHub data the
platform already tracks. Everything is per project and isolated per account.

## What it does

| Area | What you get | Guide |
| --- | --- | --- |
| Test plans | Ordered sets of test cases for a release, subsystem or environment; pinned case versions; duplicate and archive | [Test plans](test-plans.md) |
| Test cases | Reusable cases with steps and expected results, immutable versions, JSON/CSV import and export | [Test cases](test-cases.md) |
| Manual execution | Runs that snapshot the exact case version, step-by-step results, derived outcomes, audited corrections | [Manual execution](manual-execution.md) |
| Defects | `DEF-<n>` defects with a status workflow, verification policy, retests, read-only GitHub correlation and issue drafts | [Defects](defects.md) |
| Evidence | Screenshots, videos, logs and files in a private bucket through short-lived pre-signed URLs | [Evidence](evidence.md) |
| Automated results | `POST /v1/qa/reports` for JSON and JUnit reports from CI, queued and processed asynchronously | [Automated results](automated-results.md) |
| GitHub Actions and SDK | Ready-made workflow, curl script and Python SDK helpers | [GitHub Actions](github-actions.md), [Python SDK](sdk.md) |
| Regression | Deterministic recommendations from changed files and rules, approved into a plan | [Regression](regression.md) |
| Release readiness | Release candidates with quality gates evaluated strictly against the release commits; owner approval | [Release readiness](release-readiness.md) |

Related: [security](security.md), [infrastructure](infrastructure.md), [costs](costs.md),
[troubleshooting](troubleshooting.md), [owner QA checklist](owner-qa-checklist.md) and the
[self-test plan](self-test-plan.md) that tests the platform with itself.

## Where to find it

* **QA** in the main navigation opens the overview: latest and historical results, cases awaiting execution, open
  defects by severity, defects awaiting retest, and 14-day manual and automated trends. Filters: project,
  repository, subsystem, environment, release, date range, test type and severity.
* Pages under QA: Test Plans, Test Cases, Runs, Automated, Defects, Regression, Readiness and Settings. Each page
  works on the project chosen in the project picker.
* Every project has a **QA** tab with its plans, recent runs, open defects and latest automated results.
* Agents assigned as testers or defect assignees show their QA work on the agent page.

## Core rules

* **Only `passed` counts as passing.** `skipped`, `blocked`, `not_applicable` and `not_run` never count as passed.
  A pass rate is shown as `—` when nothing was executed.
* **Results belong to one run and one commit.** Runs keep their own `commit_sha` and environment; results are never
  merged across runs or commits. Release gates only count evidence for the release commits.
* **Runs execute snapshots.** Editing a case creates a new version; an existing run keeps executing the version it
  was started with.
* **Automated outcome comes from the tests.** The CI workflow conclusion is stored and shown, but a green workflow is
  never treated as passing tests.
* **Nothing changes by itself.** Defects never move, close or verify automatically; GitHub data is only used as a
  read-only hint; nothing writes to GitHub, merges or deploys.
* **Unknown is shown as unknown.** Missing GitHub data, missing reports or partial coverage are reported as
  `unknown` or `incomplete`, never as passed.

## Data model in one paragraph

All QA data of a project lives in one DynamoDB partition, `ACCT#<account_id>#QA#<project_id>`, in the existing
`pml-platform` table: settings, plans and their case membership, cases and immutable case versions, runs and
executions, defects and their history, evidence records, automated reports with suites and results, regression rules
and recommendations, release candidates, assessments and approvals. Evidence files and large uploaded reports live
in a private S3 bucket under `acct/<account_id>/projects/<project_id>/`. See [ADR-0014](../architecture/adr/0014-qa-manager-single-table.md)
and the key layout in `docs/architecture/database.md`.

## QA settings

Per project (QA → Settings):

| Setting | Default | Effect |
| --- | --- | --- |
| Require verification to close | on | Defects can only close from `verified`, `deferred` or `duplicate` |
| Evidence retention (days) | 365 | Evidence records expire after this many days (1–365; see [evidence](evidence.md#retention)) |
| Default gates | Manual plans, Automated suites, GitHub checks, Code review (1 approval), Defect threshold (0 critical, 0 high), Owner approval | Copied into new release candidates |

Changes use optimistic concurrency (`expected_version`) and are written to the audit log.

## Activity

QA writes these activity events (category QA): `qa.plan_created`, `qa.execution_started` (run created),
`qa.execution_completed` (run completed), `qa.test_failed` (an execution finalized as failed),
`qa.defect_created`, `qa.defect_status_changed`, `qa.automated_received`, `qa.regression_recommended`,
`qa.readiness_assessed` and `qa.release_approved` (also used for a rejection, with the decision in the details).
Open pages refresh through [live updates](troubleshooting.md#live-updates-do-not-arrive) when these events are recorded.

## API

Dashboard routes are under `/v1/qa/...` (Cognito sign-in); automated ingestion is `POST /v1/qa/reports` with an API
key. The full list is in `docs/qa-manager/api-contract.md`, `docs/api/rest-api.md` and `docs/api/openapi.yaml`.
