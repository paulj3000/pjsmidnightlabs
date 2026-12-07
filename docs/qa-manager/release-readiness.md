# Release readiness

QA → Readiness answers one question for a specific build: *is this exact set of commits ready to release to this
environment?* A **release candidate** names the commits and the quality gates; an **assessment** evaluates every
gate strictly against those commits; the owner then **approves** or **rejects**. Nothing here deploys, merges or
writes to GitHub.

## Release candidates

| Field | Notes |
| --- | --- |
| `name` | Required, ≤ 120 characters |
| `environment` | Required: `dev`, `staging` or `prod`. Manual runs only count in this environment |
| `commits` | Up to 20 `{repository: "owner/name", commit_sha: <full 40-character SHA>, pull_number?}` |
| `gates` | Quality gates; copied from the project's QA settings (default gates) when not given |
| `version_label`, `notes` | Optional (≤ 64 / 5,000 characters) |

Statuses: `not_assessed`, `in_progress`, `blocked`, `ready_for_approval`, `approved`, `rejected`. Changing the
commits, gates or environment resets the candidate to `not_assessed`: the evidence the last assessment and approval
were based on no longer applies.

## Gates

Each gate has a `type`, a `label`, `required` (default true) and a `config`. Results are `passed`, `failed`,
`incomplete`, `unknown` or `not_applicable`; each result carries a summary, details and links to the evidence
(runs, reports, pull requests, commits).

**The commit rule applies to every gate:** results recorded for any other commit never count. A run or report
matches a release commit when its `commit_sha` is the full SHA or a prefix of at least 7 characters of a release
commit, and — when it names a repository — the repository is the release commit's repository. Missing or unknown
evidence never passes a gate.

### `manual_plans` (config `plan_ids`)

For each configured plan, the latest **completed** run of that plan on a release commit **in the release
environment** is used:

* `passed` when every execution is finalized and `passed` (`not_applicable` executions are ignored, but at least one
  case must have passed);
* `failed` when any execution is `failed` or `blocked`;
* `incomplete` when an execution is `skipped`, `not_run` or not finalized, when the run passed no case, when the plan
  does not exist, or when there is no completed run on the release commits in that environment.

No plans configured → `incomplete`.

### `automated_suites` (config `suites`)

Uses automated reports whose `commit_sha` matches a release commit. For each configured suite — or, with no suites
configured, for every suite that reported — the **latest** report (by time received) must have outcome `passed`.
A suite whose latest report `failed` fails the gate; `no_tests` is `incomplete`; a configured suite with no report is
`unknown`. No reports at all → `unknown`. The CI workflow conclusion is not used
([outcome vs. workflow conclusion](automated-results.md#outcome-vs-workflow-conclusion)).

### `github_checks` (config `check_names`)

For each release commit in a tracked repository, the synced check runs (latest run per check name):

* with `check_names`: each named check must be `completed` with conclusion `success`; a named check that was not
  reported is `unknown`;
* without names (all-checks mode): every reported check must be `completed` with `success`, `neutral` or `skipped`;
* any other conclusion → `failed`; checks still running → `incomplete`; repository not tracked or no check runs
  → `unknown`.

### `code_review` (config `min_approvals`, default 1)

Each release commit needs a `pull_number`. The synced pull request must have at least `min_approvals` approvals and
no outstanding change requests, and it must be merged or have the release commit as its head. Changes requested →
`failed`; too few approvals or reviewed at another head → `incomplete`; no pull number, repository not tracked or
pull request not synced → `unknown`.

### `defect_threshold` (config `max_critical`, `max_high`, `max_medium`, `max_low`)

Counts the project's **open** defects (open, triaged, assigned, in development, ready for retest, retesting,
reopened) by severity. `max_critical` and `max_high` default to 0; `max_medium` and `max_low` are unlimited unless
set. Any count above its limit → `failed` (the details list the defect keys); otherwise `passed`. This gate looks at
the project's defects as they are now, not only defects found on the release commits.

### `regression` (config `recommendation_id`)

Uses the configured recommendation, or else the newest **approved** recommendation whose commit matches a release
commit. It passes only when the recommendation is approved, its coverage is complete, and the plan created from it
passes under the `manual_plans` rules. Not found, not approved, incomplete coverage or no plan → `incomplete`.

### `security` and `performance` (config `plan_ids`, `suites`)

The configured plans are evaluated like `manual_plans` and the configured suites like `automated_suites` (only the
named suites); the worst result wins. Nothing configured → `incomplete`.

### `owner_approval`

Always `incomplete` in an assessment. It is satisfied only by an approval decision on that assessment.

When a gate combines several parts (plans, suites, commits), the worst result wins:
`failed` > `incomplete` > `unknown` > `passed`.

## Assessment status

`POST …/releases/{rcId}/assess` evaluates every gate and stores an immutable assessment with all gate results:

| Status | Rule |
| --- | --- |
| `blocked` | Any **required** gate `failed` |
| `ready_for_approval` | Every required gate other than `owner_approval` is `passed` or `not_applicable` |
| `in_progress` | Anything else (something is incomplete or unknown) |

Gates with `required: false` are shown but never change the status. Each assessment records
`qa.readiness_assessed` activity; earlier assessments stay in the history.

## Approval

`POST …/releases/{rcId}/decision` with `decision: "approve"` or `"reject"` and optional `notes`:

* **Approve** is allowed only when the latest assessment is `ready_for_approval` **and** the candidate's commits
  are still those of the assessment (`409 not_ready` otherwise).
* **Reject** is always allowed.
* The decision is stored as an immutable approval record (who, when, which assessment), written to the audit log and
  recorded as `qa.release_approved` activity (with the decision in its details).
* A new assessment, or a change of commits, gates or environment, replaces any earlier approval.

## Recommended setup

1. In QA → Settings, configure default gates: the release plans in `manual_plans`, the CI suite names in
   `automated_suites`, required check names in `github_checks`.
2. Run manual plans with the release commit SHA and environment recorded on the run.
3. Make CI send automated reports with `commit_sha` (the SDK and the example workflow do this automatically).
4. Create the release candidate with the full commit SHAs and pull request numbers, assess, fix what is missing,
   assess again, then approve.
