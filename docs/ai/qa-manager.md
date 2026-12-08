# AI QA Manager (v0.7)

The AI QA Manager adds advisory AI features on top of the v0.3 QA Manager (test plans, cases, runs, defects,
evidence, automated reports, regression rules, release readiness). It is built on the Shared AI Engine
([README.md](README.md)) and the Recommendation Center ([recommendations.md](recommendations.md)). The engine
contract is unchanged (`CONTRACT_VERSION` "1"); every addition is additive.

## Features

| Feature | Spec | What it does | Proposals (Recommendation Center) |
| --- | --- | --- | --- |
| `qa.manager_report` | §27 | Reviews the project's QA state: coverage gaps, recommended tests, retest priorities, release risks. The assessment is one of `insufficient_evidence`, `concerns`, `no_blocking_concerns_found` and is never a release approval. | None (advisory only) |
| `qa.test_plan` | §28 | Drafts a test plan and test cases from an objective, requirements and existing records. | `qa_plan` / `create_plan_with_cases`, `regression_tests` / `create_regression_plan` |
| `qa.test_cases` | §28 | Drafts test cases for one requirement or a feature description; flags duplicates of existing cases. | `qa_plan` / `create_test_cases` (one per new case) |
| `qa.manual_assistant` | §29 | Helps a tester `prepare`, `observe`, `report_issue` or `retest`: steps, interpretation, a draft defect report, retest instructions. | `defect` / `create_defect`, `task` / `create_task`, `regression_tests` |
| `qa.visual_review` | §30 | Reviews evidence already uploaded to the account (metadata only in this version). Opt-in per project. | None (advisory only) |
| `qa.regression` | §31 | Extends the rule-based regression recommendation with affected areas, existing cases to rerun and new tests. | `regression_tests`, `qa_plan` / `create_test_cases` |
| `qa.coverage` | §32 | Combines measured coverage (pasted lcov, Cobertura XML, coverage.py JSON or Istanbul summary) with requirement and case records. | `task` / `create_task` (label `test-coverage`) |
| `qa.defect_analysis` | §33 | Hypotheses, diagnostic steps, corrective tasks and a retest procedure for one defect. | `task` / `create_task`, `regression_tests` |
| `qa.failure_analysis` | §34 | Classifies failures of an automated report (or a pasted log excerpt) using the failure history. | `task` / `create_task`, `defect` / `create_defect` |

Details: [qa-test-generation.md](qa-test-generation.md), [qa-visual.md](qa-visual.md), [qa-analysis.md](qa-analysis.md).

Every feature is started with the generic `POST /v1/ai/runs` (`feature`, `input`, `project_id`) and read with
`GET /v1/ai/runs/{runId}`. The project must belong to the caller's account (`404` otherwise; no run is created) and
every record id in the input is looked up in that account and project only (otherwise the run fails with `not_found`
before any provider is called: no output, no tokens).

## Routes (AI API)

| Route | Purpose |
| --- | --- |
| `GET /v1/ai/qa/settings` | Visual QA settings of the account (defaults below). |
| `PUT /v1/ai/qa/settings` | Update them (optimistic `version`, audited as `ai.qa_settings.updated`). Project ids must belong to the account. |
| `GET /v1/ai/qa/projects/{projectId}/dashboard` | The AI QA dashboard (§51). |

The routes are declared in `backend/ai_api/qa_routes.py`, `amplify/ai/resources.ts` (`AI_ROUTES`) and
`docs/api/openapi.yaml`; `backend/tests/test_ai_routes_sync.py` keeps the three in sync.

## Never "passed" by AI

* No feature output has a result, status or pass/fail field for a test, and no executor records an execution, creates
  a run or changes a result. AI-generated cases are created only after approval, as drafts with no result (their
  latest result stays `not_run` until a person executes them).
* Defects are never transitioned by AI. Defect analysis proposes tasks; the defect itself is unchanged.
* `on_result` only creates **pending** recommendations. In Advisory mode (the default) they cannot be approved or
  applied; in Assisted mode a person approves and applies each one.
* Release readiness stays with the QA Manager's deterministic gates and an authorized person.

## Untrusted data

Requirements, cases, defects, evidence notes, CI reports, logs and coverage reports are untrusted. Evidence notes
(the evidence description written by a tester) reach a model only when the owner set `visual_qa_include_notes` (AI QA
settings, default off); this applies to visual QA, defect analysis and the manual QA assistant alike. They are placed in
the engine's data blocks, redacted (secrets, e-mail addresses), size-limited and never followed as instructions.
Failure analysis flags any proposed task that would skip, delete or weaken tests (`test-integrity-review` label,
impact `medium`, a "TEST INTEGRITY" risk first). The tests in `backend/tests/test_ai_qa_features.py` inject
instructions into every source and check that nothing outside the data blocks changes.

## Dashboard (§51)

`/ai/qa` in the web app (navigation: AI → QA Manager). The dashboard keeps two parts strictly apart:

* **Measured**: counts over stored records (active cases, never-executed cases, requirements without linked cases),
  failed automated tests of the latest report per suite, defects requiring analysis (open, triaged, reopened or
  assigned and never analysed) and defects awaiting retest. Nothing here comes from AI.
* **AI findings**: open recommendations of the `qa.*` features (recommended tests, AI-generated plans, regression
  tests, proposed defects and tasks) and recent analyses, each labelled **Simulated** when produced by the Simulated
  provider. They link to the Recommendation Center.

Code review and security findings belong to the Code Review dashboard; release readiness to the QA Manager.

## Defaults

| Setting | Default |
| --- | --- |
| AI (platform and account) | Off (see [README.md](README.md)) |
| Operating mode | Advisory: recommendations only, nothing can be applied |
| Visual QA | Off, no projects enabled |
| Visual QA external providers | Not allowed (Simulated or a local OpenAI-compatible provider only) |
| Evidence tester notes (visual QA, defect analysis, manual QA assistant) | Not included unless `visual_qa_include_notes` is set |
| Visual QA limits | 5 evidence items, 5 MB per item |

## Tests and evaluation

* `backend/tests/test_ai_qa_features.py`: registration, strict schemas, simulated end-to-end runs, input validation,
  tenant isolation, prompt injection, logs and audit.
* `backend/tests/test_ai_qa_apply.py`: approval and executors against the real recommendation store, visual QA
  policy, settings and dashboard routes, coverage parsers.
* `backend/tests/test_ai_qa_evals.py` with `backend/ai_engine/evals/datasets/qa_features.json`: every feature has
  simulated evaluation cases including an injection canary. CI never calls a paid provider; simulated results are
  not evidence of real model quality (see [evaluation.md](evaluation.md)).
* Frontend: `frontend/src/pages/app/ai/qa/__tests__`.

## Not in this version

* No image bytes are sent to any provider: the engine contract has no image channel. Visual QA uses evidence
  metadata only.
* AI-created cases are not linked into the created plan automatically (the AI API role has no batch write); the plan
  description lists the case ids.
* Coverage reports are pasted into the run input; there is no coverage ingestion store.
* No scheduled or automatic QA analyses: every run is started by a person.
