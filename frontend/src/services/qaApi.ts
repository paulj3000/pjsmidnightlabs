/**
 * QA Manager API client (v0.3). Every path here has a matching route in `backend/qa/*.py`
 * and in `amplify/pml/resources.ts`. Responses use the standard `{ success, data, pagination }` envelope.
 */
import type {
  AgentQaSummary,
  AutomatedReport,
  AutomatedReportDetail,
  AutomatedResult,
  AutomatedSummaryEntry,
  CaseExport,
  CaseImportResult,
  Defect,
  DefectDetail,
  DefectGitHubCorrelation,
  DefectInput,
  EvidenceAttachment,
  EvidenceUpload,
  EvidenceUploadRequest,
  ExecutionSaveInput,
  IssueDraft,
  ProjectQaSummary,
  QaApproval,
  QaOverview,
  QaSettings,
  ReadinessAssessment,
  RegressionRecommendation,
  RegressionRequest,
  RegressionRule,
  RegressionRuleInput,
  ReleaseCandidate,
  ReleaseCandidateDetail,
  ReleaseCandidateInput,
  TestCase,
  TestCaseInput,
  TestCaseVersion,
  TestExecution,
  TestPlan,
  TestPlanDetail,
  TestPlanInput,
  TestRun,
  TestRunDetail,
  TestRunInput,
} from '../types/qa';
import type { ApiClient, ApiResult } from './apiClient';

type Query = Record<string, string | number | undefined | null>;
type Page<T> = Promise<ApiResult<{ items: T[] }>>;

export interface QaApi {
  getOverview(query: Query, signal?: AbortSignal): Promise<QaOverview>;
  getProjectSummary(projectId: string, signal?: AbortSignal): Promise<ProjectQaSummary>;
  getAgentSummary(agentId: string, signal?: AbortSignal): Promise<AgentQaSummary>;

  getSettings(projectId: string, signal?: AbortSignal): Promise<QaSettings>;
  updateSettings(
    projectId: string,
    patch: Partial<QaSettings> & { expected_version?: number },
  ): Promise<QaSettings>;

  listPlans(projectId: string, query: Query, signal?: AbortSignal): Page<TestPlan>;
  createPlan(projectId: string, input: TestPlanInput): Promise<TestPlan>;
  getPlan(projectId: string, planId: string, signal?: AbortSignal): Promise<TestPlanDetail>;
  updatePlan(projectId: string, planId: string, patch: TestPlanInput): Promise<TestPlan>;
  archivePlan(projectId: string, planId: string): Promise<TestPlan>;
  duplicatePlan(projectId: string, planId: string, name?: string): Promise<TestPlan>;
  setPlanCases(
    projectId: string,
    planId: string,
    input: { case_ids: string[]; pinned_versions?: Record<string, number>; expected_version?: number },
  ): Promise<TestPlanDetail>;

  listCases(projectId: string, query: Query, signal?: AbortSignal): Page<TestCase>;
  createCase(projectId: string, input: TestCaseInput): Promise<TestCase>;
  getCase(projectId: string, caseId: string, signal?: AbortSignal): Promise<TestCase>;
  updateCase(projectId: string, caseId: string, patch: TestCaseInput): Promise<TestCase>;
  archiveCase(projectId: string, caseId: string): Promise<TestCase>;
  listCaseVersions(projectId: string, caseId: string, signal?: AbortSignal): Promise<TestCaseVersion[]>;
  getCaseVersion(
    projectId: string,
    caseId: string,
    version: number,
    signal?: AbortSignal,
  ): Promise<TestCaseVersion>;
  importCases(
    projectId: string,
    input: { format: 'json' | 'csv'; content: string },
  ): Promise<CaseImportResult>;
  exportCases(projectId: string, format: 'json' | 'csv', signal?: AbortSignal): Promise<CaseExport>;

  listRuns(projectId: string, query: Query, signal?: AbortSignal): Page<TestRun>;
  createRun(projectId: string, input: TestRunInput): Promise<TestRunDetail>;
  getRun(projectId: string, runId: string, signal?: AbortSignal): Promise<TestRunDetail>;
  updateRun(
    projectId: string,
    runId: string,
    patch: { notes?: string; status?: 'aborted'; expected_version?: number },
  ): Promise<TestRun>;
  completeRun(projectId: string, runId: string): Promise<TestRunDetail>;
  getExecution(
    projectId: string,
    runId: string,
    caseId: string,
    signal?: AbortSignal,
  ): Promise<TestExecution>;
  saveExecution(
    projectId: string,
    runId: string,
    caseId: string,
    input: ExecutionSaveInput,
  ): Promise<TestExecution>;
  finalizeExecution(
    projectId: string,
    runId: string,
    caseId: string,
    input: ExecutionSaveInput,
  ): Promise<TestExecution>;
  correctExecution(
    projectId: string,
    runId: string,
    caseId: string,
    input: { result: string; reason: string },
  ): Promise<TestExecution>;

  listDefects(projectId: string, query: Query, signal?: AbortSignal): Page<Defect>;
  createDefect(projectId: string, input: DefectInput): Promise<Defect>;
  getDefect(projectId: string, defectId: string, signal?: AbortSignal): Promise<DefectDetail>;
  updateDefect(projectId: string, defectId: string, patch: DefectInput): Promise<DefectDetail>;
  recordRetest(
    projectId: string,
    defectId: string,
    input: { run_id: string; case_id: string; note?: string },
  ): Promise<DefectDetail>;
  getDefectGitHub(
    projectId: string,
    defectId: string,
    signal?: AbortSignal,
  ): Promise<DefectGitHubCorrelation>;
  getIssueDraft(projectId: string, defectId: string, signal?: AbortSignal): Promise<IssueDraft>;

  listEvidence(projectId: string, query: Query, signal?: AbortSignal): Page<EvidenceAttachment>;
  requestEvidenceUpload(projectId: string, input: EvidenceUploadRequest): Promise<EvidenceUpload>;
  completeEvidenceUpload(projectId: string, evidenceId: string): Promise<EvidenceAttachment>;
  getEvidenceDownload(projectId: string, evidenceId: string): Promise<{ url: string; expires_at: string }>;
  deleteEvidence(projectId: string, evidenceId: string): Promise<{ deleted: boolean }>;

  listAutomatedReports(projectId: string, query: Query, signal?: AbortSignal): Page<AutomatedReport>;
  getAutomatedReport(
    projectId: string,
    reportId: string,
    signal?: AbortSignal,
  ): Promise<AutomatedReportDetail>;
  listAutomatedResults(
    projectId: string,
    reportId: string,
    query: Query,
    signal?: AbortSignal,
  ): Page<AutomatedResult>;
  getAutomatedSummary(
    projectId: string,
    query: Query,
    signal?: AbortSignal,
  ): Promise<AutomatedSummaryEntry[]>;

  listRegressionRules(projectId: string, signal?: AbortSignal): Promise<RegressionRule[]>;
  createRegressionRule(projectId: string, input: RegressionRuleInput): Promise<RegressionRule>;
  updateRegressionRule(
    projectId: string,
    ruleId: string,
    patch: RegressionRuleInput,
  ): Promise<RegressionRule>;
  deleteRegressionRule(projectId: string, ruleId: string): Promise<{ deleted: boolean }>;
  listRecommendations(projectId: string, query: Query, signal?: AbortSignal): Page<RegressionRecommendation>;
  createRecommendation(projectId: string, input: RegressionRequest): Promise<RegressionRecommendation>;
  getRecommendation(
    projectId: string,
    recId: string,
    signal?: AbortSignal,
  ): Promise<RegressionRecommendation>;
  decideRecommendation(
    projectId: string,
    recId: string,
    input: { decision: 'approve' | 'reject'; plan_name?: string; case_ids?: string[]; note?: string },
  ): Promise<RegressionRecommendation>;

  listReleases(projectId: string, query: Query, signal?: AbortSignal): Page<ReleaseCandidate>;
  createRelease(projectId: string, input: ReleaseCandidateInput): Promise<ReleaseCandidate>;
  getRelease(projectId: string, rcId: string, signal?: AbortSignal): Promise<ReleaseCandidateDetail>;
  updateRelease(projectId: string, rcId: string, patch: ReleaseCandidateInput): Promise<ReleaseCandidate>;
  assessRelease(projectId: string, rcId: string): Promise<ReadinessAssessment>;
  listAssessments(projectId: string, rcId: string, signal?: AbortSignal): Promise<ReadinessAssessment[]>;
  decideRelease(
    projectId: string,
    rcId: string,
    input: { decision: 'approve' | 'reject'; notes?: string },
  ): Promise<QaApproval>;
}

const enc = encodeURIComponent;
const p = (projectId: string) => `/v1/qa/projects/${enc(projectId)}`;

export function createQaApi(client: ApiClient): QaApi {
  const get = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<T>(path, { signal, query })).data;
  const send = async <T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
    (await client.request<T>(path, { method, body })).data;
  const items = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<{ items: T[] }>(path, { signal, query })).data.items;

  return {
    getOverview: (query, signal) => get('/v1/qa/overview', signal, query),
    getProjectSummary: (projectId, signal) => get(`${p(projectId)}/summary`, signal),
    getAgentSummary: (agentId, signal) => get(`/v1/qa/agents/${enc(agentId)}`, signal),

    getSettings: (projectId, signal) => get(`${p(projectId)}/settings`, signal),
    updateSettings: (projectId, patch) => send('PUT', `${p(projectId)}/settings`, patch),

    listPlans: (projectId, query, signal) => client.request(`${p(projectId)}/plans`, { query, signal }),
    createPlan: (projectId, input) => send('POST', `${p(projectId)}/plans`, input),
    getPlan: (projectId, planId, signal) => get(`${p(projectId)}/plans/${enc(planId)}`, signal),
    updatePlan: (projectId, planId, patch) => send('PATCH', `${p(projectId)}/plans/${enc(planId)}`, patch),
    archivePlan: (projectId, planId) => send('POST', `${p(projectId)}/plans/${enc(planId)}/archive`),
    duplicatePlan: (projectId, planId, name) =>
      send('POST', `${p(projectId)}/plans/${enc(planId)}/duplicate`, name ? { name } : {}),
    setPlanCases: (projectId, planId, input) =>
      send('PUT', `${p(projectId)}/plans/${enc(planId)}/cases`, input),

    listCases: (projectId, query, signal) => client.request(`${p(projectId)}/cases`, { query, signal }),
    createCase: (projectId, input) => send('POST', `${p(projectId)}/cases`, input),
    getCase: (projectId, caseId, signal) => get(`${p(projectId)}/cases/${enc(caseId)}`, signal),
    updateCase: (projectId, caseId, patch) => send('PATCH', `${p(projectId)}/cases/${enc(caseId)}`, patch),
    archiveCase: (projectId, caseId) => send('POST', `${p(projectId)}/cases/${enc(caseId)}/archive`),
    listCaseVersions: (projectId, caseId, signal) =>
      items(`${p(projectId)}/cases/${enc(caseId)}/versions`, signal),
    getCaseVersion: (projectId, caseId, version, signal) =>
      get(`${p(projectId)}/cases/${enc(caseId)}/versions/${version}`, signal),
    importCases: (projectId, input) => send('POST', `${p(projectId)}/cases/import`, input),
    exportCases: (projectId, format, signal) => get(`${p(projectId)}/cases/export`, signal, { format }),

    listRuns: (projectId, query, signal) => client.request(`${p(projectId)}/runs`, { query, signal }),
    createRun: (projectId, input) => send('POST', `${p(projectId)}/runs`, input),
    getRun: (projectId, runId, signal) => get(`${p(projectId)}/runs/${enc(runId)}`, signal),
    updateRun: (projectId, runId, patch) => send('PATCH', `${p(projectId)}/runs/${enc(runId)}`, patch),
    completeRun: (projectId, runId) => send('POST', `${p(projectId)}/runs/${enc(runId)}/complete`),
    getExecution: (projectId, runId, caseId, signal) =>
      get(`${p(projectId)}/runs/${enc(runId)}/executions/${enc(caseId)}`, signal),
    saveExecution: (projectId, runId, caseId, input) =>
      send('PUT', `${p(projectId)}/runs/${enc(runId)}/executions/${enc(caseId)}`, input),
    finalizeExecution: (projectId, runId, caseId, input) =>
      send('POST', `${p(projectId)}/runs/${enc(runId)}/executions/${enc(caseId)}/finalize`, input),
    correctExecution: (projectId, runId, caseId, input) =>
      send('POST', `${p(projectId)}/runs/${enc(runId)}/executions/${enc(caseId)}/correct`, input),

    listDefects: (projectId, query, signal) => client.request(`${p(projectId)}/defects`, { query, signal }),
    createDefect: (projectId, input) => send('POST', `${p(projectId)}/defects`, input),
    getDefect: (projectId, defectId, signal) => get(`${p(projectId)}/defects/${enc(defectId)}`, signal),
    updateDefect: (projectId, defectId, patch) =>
      send('PATCH', `${p(projectId)}/defects/${enc(defectId)}`, patch),
    recordRetest: (projectId, defectId, input) =>
      send('POST', `${p(projectId)}/defects/${enc(defectId)}/retest`, input),
    getDefectGitHub: (projectId, defectId, signal) =>
      get(`${p(projectId)}/defects/${enc(defectId)}/github`, signal),
    getIssueDraft: (projectId, defectId, signal) =>
      get(`${p(projectId)}/defects/${enc(defectId)}/issue-draft`, signal),

    listEvidence: (projectId, query, signal) => client.request(`${p(projectId)}/evidence`, { query, signal }),
    requestEvidenceUpload: (projectId, input) => send('POST', `${p(projectId)}/evidence/uploads`, input),
    completeEvidenceUpload: (projectId, evidenceId) =>
      send('POST', `${p(projectId)}/evidence/${enc(evidenceId)}/complete`),
    getEvidenceDownload: (projectId, evidenceId) =>
      send('POST', `${p(projectId)}/evidence/${enc(evidenceId)}/download`),
    deleteEvidence: (projectId, evidenceId) => send('DELETE', `${p(projectId)}/evidence/${enc(evidenceId)}`),

    listAutomatedReports: (projectId, query, signal) =>
      client.request(`${p(projectId)}/automated/reports`, { query, signal }),
    getAutomatedReport: (projectId, reportId, signal) =>
      get(`${p(projectId)}/automated/reports/${enc(reportId)}`, signal),
    listAutomatedResults: (projectId, reportId, query, signal) =>
      client.request(`${p(projectId)}/automated/reports/${enc(reportId)}/results`, { query, signal }),
    getAutomatedSummary: async (projectId, query, signal) =>
      (
        await client.request<{ items: AutomatedSummaryEntry[] }>(`${p(projectId)}/automated/summary`, {
          query,
          signal,
        })
      ).data.items,

    listRegressionRules: (projectId, signal) => items(`${p(projectId)}/regression/rules`, signal),
    createRegressionRule: (projectId, input) => send('POST', `${p(projectId)}/regression/rules`, input),
    updateRegressionRule: (projectId, ruleId, patch) =>
      send('PATCH', `${p(projectId)}/regression/rules/${enc(ruleId)}`, patch),
    deleteRegressionRule: (projectId, ruleId) =>
      send('DELETE', `${p(projectId)}/regression/rules/${enc(ruleId)}`),
    listRecommendations: (projectId, query, signal) =>
      client.request(`${p(projectId)}/regression/recommendations`, { query, signal }),
    createRecommendation: (projectId, input) =>
      send('POST', `${p(projectId)}/regression/recommendations`, input),
    getRecommendation: (projectId, recId, signal) =>
      get(`${p(projectId)}/regression/recommendations/${enc(recId)}`, signal),
    decideRecommendation: (projectId, recId, input) =>
      send('POST', `${p(projectId)}/regression/recommendations/${enc(recId)}/decision`, input),

    listReleases: (projectId, query, signal) => client.request(`${p(projectId)}/releases`, { query, signal }),
    createRelease: (projectId, input) => send('POST', `${p(projectId)}/releases`, input),
    getRelease: (projectId, rcId, signal) => get(`${p(projectId)}/releases/${enc(rcId)}`, signal),
    updateRelease: (projectId, rcId, patch) => send('PATCH', `${p(projectId)}/releases/${enc(rcId)}`, patch),
    assessRelease: (projectId, rcId) => send('POST', `${p(projectId)}/releases/${enc(rcId)}/assess`),
    listAssessments: (projectId, rcId, signal) =>
      items(`${p(projectId)}/releases/${enc(rcId)}/assessments`, signal),
    decideRelease: (projectId, rcId, input) =>
      send('POST', `${p(projectId)}/releases/${enc(rcId)}/decision`, input),
  };
}
