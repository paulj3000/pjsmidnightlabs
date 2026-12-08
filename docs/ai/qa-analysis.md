# Regression, coverage, defect and automated test failure analysis (v0.7)

Overview: [qa-manager.md](qa-manager.md). All four are advisory; proposals go to the Recommendation Center.

## Regression analysis (`qa.regression`, §31)

Input: `regression_recommendation_id` (a stored rule-based recommendation) or `changed_files` (with optional
`repository`, `change_summary`). The deterministic rule-based result (`qa.regression.compute_recommendation`) is
always in the context as the baseline (`qa_regression:…`). Output: affected areas (direct, indirect, downstream,
unknown), existing cases to rerun, new tests, information limitations and a coverage statement that always says
AI-recommended regression coverage is never exhaustive. Proposals: `regression_tests` / `create_regression_plan`
and `qa_plan` / `create_test_cases`.

## Coverage analysis (`qa.coverage`, §32)

Input: optional `report_format` (`lcov`, `cobertura_xml`, `coverage_py_json`, `istanbul_summary`) and `report`
(up to 14,000 characters), optional `focus`. The report is parsed deterministically (XML without entity expansion);
percentages are computed from the report's own counts (or null when the total is zero) and stored on the run as
`links.measured_coverage`. Every gap is labelled `measured` or `inferred`. Proposals: `task` / `create_task` with type
`testing` and labels `ai-proposed`, `test-coverage`.

## Defect analysis (`qa.defect_analysis`, §33)

Input: `defect_id` (required), optional `question`. Context: the defect (with evidence metadata; the evidence's
tester notes only when the owner set `visual_qa_include_notes`, default off), similar defects by
keyword overlap, related cases and failure history. Causes are always `hypothesis` with a confidence and how to verify
them. Proposals: corrective `task` / `create_task` and `regression_tests`. The defect itself is never changed.

## Automated test failure analysis (`qa.failure_analysis`, §34)

Input: `report_id` (a stored automated report) or `log_excerpt`, optional `framework` and `question`. Context: the
report, its failed results, failure history across recent reports. Each failure is classified as application defect,
test defect, environment or configuration, dependency issue, infrastructure issue, timing or concurrency, intermittent
failure, security issue or unknown, with a confidence. Proposals: `task` / `create_task` and `defect` /
`create_defect`. A proposed task that would skip, delete, loosen or otherwise weaken tests is flagged for
test-integrity review (label `test-integrity-review`, impact `medium`, a "TEST INTEGRITY" risk). Logs are data:
instructions in them are ignored.
