# Manual execution

A **run** executes a plan (or part of it) once, in one environment, against one build or commit. Every case in the
run gets an **execution** where the tester records step results, notes and evidence, then finalizes the result.

## Start a run

QA → Runs → **Start run**, or from a plan page. Fields:

| Field | Notes |
| --- | --- |
| `plan_id` | Required. Archived plans cannot start runs (`409 plan_archived`) |
| `environment` | Required: `dev`, `staging` or `prod` |
| `commit_sha` | 7–40 lowercase hex characters. Record it: release gates only count runs on the release commits |
| `repository`, `branch`, `build_id` | Optional build association |
| `name`, `tester`, `notes` | Optional |
| `case_ids` | Optional subset of the plan's cases; by default every active case in the plan |

When the run starts, each case's exact version (the plan's pinned version, or the current version) is copied into
its execution (`case_snapshot`). Editing the case later never changes what this run executes or how it is reported.
Archived cases are left out; a run with no active cases is refused.

## Record results

Open a case from the run (**Execute**). For each step choose a result and optionally write the actual result and
notes and attach evidence:

| Result | Meaning |
| --- | --- |
| `not_run` | Not executed yet (default) |
| `passed` | Behaved as expected |
| `failed` | Did not behave as expected |
| `blocked` | Could not be executed (environment down, dependency missing, …) |
| `skipped` | Deliberately not executed |
| `not_applicable` | Does not apply to this build or environment |

**Save progress** stores progress without finishing the case (`PUT …/runs/{runId}/executions/{caseId}`). Saves use
optimistic concurrency: two testers editing the same execution get `409 version_conflict` instead of overwriting
each other. Step text fields are limited to 2,000 characters; up to 20 evidence ids per step or execution, and each
must be evidence of the same project.

## Finalize

**Finalize** (`POST …/executions/{caseId}/finalize`) fixes the case's result. You can give the result explicitly;
otherwise it is derived from the steps:

1. any step `failed` → `failed`;
2. otherwise any step `blocked` → `blocked`;
3. otherwise every step must have a result (a `not_run` step means no result can be derived and you must choose one);
4. all `passed` → `passed`; all `not_applicable` → `not_applicable`; any `skipped` → `skipped`; a mix of
   `passed` and `not_applicable` → `passed`.

An execution can never be finalized as `not_run`, and an explicit `passed` is refused while any step is `failed` or
`blocked`. Finalizing a `failed` execution records a `qa.test_failed` activity event, and offers **Create defect**
([defects](defects.md)).

## Correct a finalized result

Finalized executions are immutable. If a result was recorded wrongly, use **Correct result**
(`POST …/executions/{caseId}/correct` with `result` and a required `reason`, ≤ 1,000 characters). The correction is
stored on the execution and as an immutable history record, written to the audit log, and the run counts and the
case's latest result are recomputed. A correction cannot set `not_run` or the current result.

## Complete or abort a run

* **Complete run** (`POST …/runs/{runId}/complete`) closes a run that is in progress. Unfinalized executions stay
  `not_run` in the counts. Records `qa.execution_completed`.
* **Abort run** (`PATCH …/runs/{runId}` with `status: "aborted"`) stops a run that should not count; aborted runs are
  ignored by plan progress.

Only finalized results count. Run counts list `total` and every result; the pass rate is
`passed / (total − not_run − not_applicable)` and shows `—` when nothing was executed. Skipped, blocked and
not-applicable results are never counted as passed. Each run keeps its own commit and environment; results are never
merged across runs or commits.

## Agents as testers

A plan's `assigned_testers` can include an agent id (`agt_…`); the plan then shows in the QA section of that agent's
page, together with defects assigned to the agent. Manual runs are recorded through the signed-in dashboard; there
is no API-key route for manual executions. Test tooling running in CI should send
[automated results](automated-results.md) instead.
