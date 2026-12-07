# QA Manager API contract (v0.3)

Source of truth for shapes: `frontend/src/types/qa.ts` (JSON field names are exact).
Client: `frontend/src/services/qaApi.ts`. Storage layout: `backend/qa/keys.py`.
Shared helpers: `backend/qa/common.py`.

All dashboard routes below are Cognito-authenticated (JWT authorizer), handled by the
dashboard Lambda, and must be listed in `amplify/pml/resources.ts` `DASHBOARD_ROUTES`
(`backend/tests/test_qa_routes.py` enforces it). `{projectId}` must belong to the
authenticated account (`qa.common.project_pk` / `require_project`), otherwise 404.

Responses: `ok(data)`; lists return `ok({"items": [...]}, pagination={"limit", "next_cursor"})`.
Writes on versioned entities accept `expected_version` and fail with 409 `version_conflict`.
Validation failures: 422 `validation_error` with `details: [{field, issue}]`.

## Routes by module

| Module | Method + path | Returns |
|---|---|---|
| overview | GET /v1/qa/overview (`project_id`, `repository`, `subsystem`, `environment`, `release`, `from`, `to`, `test_type`, `severity`) | QaOverview |
| overview | GET /v1/qa/projects/{projectId}/summary | ProjectQaSummary |
| overview | GET /v1/qa/agents/{agentId} | AgentQaSummary |
| settings | GET, PUT /v1/qa/projects/{projectId}/settings | QaSettings |
| plans | GET, POST /v1/qa/projects/{projectId}/plans (`status`, `q`, `sort`=name/updated/created/priority, `limit`, `cursor`) | TestPlan list / TestPlan |
| plans | GET, PATCH /v1/qa/projects/{projectId}/plans/{planId} | TestPlanDetail / TestPlan |
| plans | POST /v1/qa/projects/{projectId}/plans/{planId}/archive | TestPlan |
| plans | POST /v1/qa/projects/{projectId}/plans/{planId}/duplicate | TestPlan (new; runs stay on the source) |
| plans | PUT /v1/qa/projects/{projectId}/plans/{planId}/cases | TestPlanDetail |
| cases | GET, POST /v1/qa/projects/{projectId}/cases (`q`, `test_type`, `priority`, `tag`, `feature`, `status`, `sort`, `limit`, `cursor`) | TestCase list / TestCase |
| cases | POST /v1/qa/projects/{projectId}/cases/import (body ≤ 1 MiB) | CaseImportResult |
| cases | GET /v1/qa/projects/{projectId}/cases/export (`format`=json/csv) | CaseExport |
| cases | GET, PATCH /v1/qa/projects/{projectId}/cases/{caseId} | TestCase |
| cases | POST /v1/qa/projects/{projectId}/cases/{caseId}/archive | TestCase |
| cases | GET /v1/qa/projects/{projectId}/cases/{caseId}/versions | {items: TestCaseVersion[]} |
| cases | GET /v1/qa/projects/{projectId}/cases/{caseId}/versions/{version} | TestCaseVersion |
| runs | GET, POST /v1/qa/projects/{projectId}/runs (`plan_id`, `status`, `environment`, `commit_sha`, `limit`, `cursor`) | TestRun list / TestRunDetail |
| runs | GET, PATCH /v1/qa/projects/{projectId}/runs/{runId} | TestRunDetail / TestRun |
| runs | POST /v1/qa/projects/{projectId}/runs/{runId}/complete | TestRunDetail |
| runs | GET, PUT /v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId} | TestExecution |
| runs | POST /v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}/finalize | TestExecution |
| runs | POST /v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}/correct | TestExecution |
| defects | GET, POST /v1/qa/projects/{projectId}/defects (`status` csv, `severity` csv, `assignee`, `q`, `case_id`, `run_id`, `open`=true, `sort`, `limit`, `cursor`) | Defect list / Defect |
| defects | GET, PATCH /v1/qa/projects/{projectId}/defects/{defectId} | DefectDetail |
| defects | POST /v1/qa/projects/{projectId}/defects/{defectId}/retest | DefectDetail |
| defects | GET /v1/qa/projects/{projectId}/defects/{defectId}/github | DefectGitHubCorrelation |
| defects | GET /v1/qa/projects/{projectId}/defects/{defectId}/issue-draft | IssueDraft |
| evidence | GET /v1/qa/projects/{projectId}/evidence (`run_id`, `case_id`, `defect_id`, `limit`, `cursor`) | EvidenceAttachment list |
| evidence | POST /v1/qa/projects/{projectId}/evidence/uploads | EvidenceUpload |
| evidence | POST /v1/qa/projects/{projectId}/evidence/{evidenceId}/complete | EvidenceAttachment |
| evidence | POST /v1/qa/projects/{projectId}/evidence/{evidenceId}/download | {url, expires_at} |
| evidence | DELETE /v1/qa/projects/{projectId}/evidence/{evidenceId} | {deleted} |
| automated | GET /v1/qa/projects/{projectId}/automated/reports (`suite`, `branch`, `commit_sha`, `environment`, `outcome`, `limit`, `cursor`) | AutomatedReport list |
| automated | GET /v1/qa/projects/{projectId}/automated/reports/{reportId} | AutomatedReportDetail |
| automated | GET /v1/qa/projects/{projectId}/automated/reports/{reportId}/results (`status`, `limit`, `cursor`) | AutomatedResult list |
| automated | GET /v1/qa/projects/{projectId}/automated/summary (`branch`) | {items: AutomatedSummaryEntry[]} |
| regression | GET, POST /v1/qa/projects/{projectId}/regression/rules | {items: RegressionRule[]} / RegressionRule |
| regression | PATCH, DELETE /v1/qa/projects/{projectId}/regression/rules/{ruleId} | RegressionRule / {deleted} |
| regression | GET, POST /v1/qa/projects/{projectId}/regression/recommendations | list / RegressionRecommendation |
| regression | GET /v1/qa/projects/{projectId}/regression/recommendations/{recId} | RegressionRecommendation |
| regression | POST /v1/qa/projects/{projectId}/regression/recommendations/{recId}/decision | RegressionRecommendation |
| readiness | GET, POST /v1/qa/projects/{projectId}/releases | list / ReleaseCandidate |
| readiness | GET, PATCH /v1/qa/projects/{projectId}/releases/{rcId} | ReleaseCandidateDetail / ReleaseCandidate |
| readiness | POST /v1/qa/projects/{projectId}/releases/{rcId}/assess | ReadinessAssessment |
| readiness | GET /v1/qa/projects/{projectId}/releases/{rcId}/assessments | {items: ReadinessAssessment[]} |
| readiness | POST /v1/qa/projects/{projectId}/releases/{rcId}/decision | QaApproval |

## Automated ingestion (API key, not JWT)

| Method + path | Auth | Purpose |
|---|---|---|
| POST /v1/qa/reports | `X-API-Key` | Submit a JSON or JUnit report (inline ≤ 200 KiB), or reference an uploaded artifact (`upload_id`). 202 + `{report_id, status: "queued"}`. |
| POST /v1/qa/reports/uploads | `X-API-Key` | Get a pre-signed S3 POST for a large report (≤ 20 MiB). Returns `{upload_id, upload: {url, fields, expires_at}}`. |

Optional `Idempotency-Key` header (same semantics as `/v1/report`). `/v1/report` is unchanged.

## Activity event types

`qa.plan_created`, `qa.execution_started` (run created), `qa.execution_completed` (run completed),
`qa.test_failed` (execution finalized as failed), `qa.defect_created`, `qa.defect_status_changed`,
`qa.automated_received`, `qa.regression_recommended`, `qa.readiness_assessed`, `qa.release_approved`
(also used for rejection with `details.decision`).
