# AI test plan and test case generation (v0.7)

Features `qa.test_plan` and `qa.test_cases` (spec §28). Overview: [qa-manager.md](qa-manager.md).

## Input

* `qa.test_plan`: `objective` (required), optional `scope`, `release`, `requirement_ids`, `focus_areas`.
* `qa.test_cases`: `requirement_id` or `feature_description` (one is required), optional `focus_areas`, `max_cases`.

Requirement ids must belong to the run's project in the caller's account. The context contains the requirements with
their acceptance criteria, the project's existing cases and plans, measured QA facts and defect titles.

## Output

Each proposed case has a key, title, description, test type, priority, preconditions, steps with expected results,
an expected result, requirement references, evidence references and `duplicate_of` (the reference of an existing
case it duplicates, or null). A plan has objectives, scope, out of scope, preconditions, environments, test data,
expected outcomes, acceptance criteria and a priority. No output field can carry a test result.

## Recommendations and executors

* `qa.test_cases` creates one `qa_plan` / `create_test_cases` recommendation per new case. Cases marked as duplicates
  of a known case are not proposed.
* `qa.test_plan` creates one `qa_plan` / `create_plan_with_cases` recommendation (the draft plan and its cases) and,
  when the output names existing cases to rerun, a `regression_tests` / `create_regression_plan` recommendation.

When a person approves and applies one (Assisted mode):

* every case is created through `qa.cases.create_case` with tags `ai-generated` and `needs-review` and metadata
  `ai_generated`, `review_status: draft`, the recommendation id, run id, feature and evidence references;
* a case whose normalized title equals an existing active case is skipped and reported as `duplicate_title`;
* the plan is created through `qa.plans.create_plan` with status `draft`; its description lists the created case ids;
* the executor refuses an empty list, more than 30 cases, any case carrying a result or status, a plan without a name
  or a plan status other than `draft` (`422 executor_invalid_action`).

The QA data model has no draft status for cases, so the tags and metadata mark them as drafts. A reviewer removes
`needs-review` after checking a case. Results come only from executed runs.
