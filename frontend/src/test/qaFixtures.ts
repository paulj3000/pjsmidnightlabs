/**
 * QA Manager test fixtures and a fake QaApi. Every method rejects with "not mocked" unless a test
 * (or a default below) provides a value, so a page cannot silently depend on an unmocked call.
 */
import { vi } from 'vitest';
import type { QaApi } from '../services/qaApi';
import type {
  AgentQaSummary,
  AutomatedReport,
  AutomatedReportDetail,
  AutomatedResult,
  AutomatedSummaryEntry,
  Defect,
  DefectDetail,
  EvidenceAttachment,
  ExecutionSummary,
  PlanCase,
  PlanProgress,
  ProjectQaSummary,
  QaOverview,
  QaSettings,
  QualityGate,
  QualityGateResult,
  ReadinessAssessment,
  RegressionRecommendation,
  RegressionRule,
  ReleaseCandidate,
  ReleaseCandidateDetail,
  ResultCounts,
  TestCase,
  TestCaseSummary,
  TestCaseVersion,
  TestExecution,
  TestPlan,
  TestPlanDetail,
  TestRun,
  TestRunDetail,
  TestStep,
} from '../types/qa';

export function fakeQaApi(overrides: Partial<QaApi> = {}): QaApi {
  const handler: ProxyHandler<Partial<QaApi>> = {
    get(target, prop: string) {
      if (prop in target) return target[prop as keyof QaApi];
      const fn = vi.fn().mockRejectedValue(new Error(`qa.${prop} not mocked`));
      (target as Record<string, unknown>)[prop] = fn;
      return fn;
    },
  };
  return new Proxy({ ...overrides }, handler) as QaApi;
}

// ------------------------------------------------------------------ sample QA data

export const QA_PROJECT_ID = 'prj_0123456789abcdef0123456789abcdef';
export const PLAN_ID = 'pln_0123456789abcdef0123456789abcdef';
export const CASE_ID = 'cas_0123456789abcdef0123456789abcdef';
export const RUN_ID = 'run_0123456789abcdef0123456789abcdef';
export const DEFECT_ID = 'def_0123456789abcdef0123456789abcdef';
export const REPORT_ID = 'rpt_0123456789abcdef0123456789abcdef';
export const RC_ID = 'rc_0123456789abcdef0123456789abcdef';
export const REC_ID = 'rec_0123456789abcdef0123456789abcdef';
export const EVIDENCE_ID = 'evd_0123456789abcdef0123456789abcdef';
export const QA_AGENT_ID = 'agt_0123456789abcdef0123456789abcdef';
export const COMMIT_SHA = '0123456789abcdef0123456789abcdef01234567';

const qaIso = (minutesAgo: number) => new Date(Date.now() - minutesAgo * 60_000).toISOString();

export const sampleCounts = (overrides: Partial<ResultCounts> = {}): ResultCounts => ({
  total: 4,
  not_run: 1,
  passed: 2,
  failed: 1,
  blocked: 0,
  skipped: 0,
  not_applicable: 0,
  pass_rate: 66.7,
  ...overrides,
});

/** Counts where nothing has been executed: pass_rate is null. */
export const emptyCounts = (total = 0): ResultCounts => ({
  total,
  not_run: total,
  passed: 0,
  failed: 0,
  blocked: 0,
  skipped: 0,
  not_applicable: 0,
  pass_rate: null,
});

export const sampleTestStep = (overrides: Partial<TestStep> = {}): TestStep => ({
  index: 1,
  instruction: 'Open the login page',
  expected_result: 'The login form is shown',
  ...overrides,
});

export const sampleTestCaseSummary = (overrides: Partial<TestCaseSummary> = {}): TestCaseSummary => ({
  case_id: CASE_ID,
  title: 'User can sign in',
  feature: 'Authentication',
  priority: 'high',
  test_type: 'manual',
  tags: ['auth', 'smoke'],
  current_version: 2,
  status: 'active',
  updated_at: qaIso(30),
  ...overrides,
});

export const sampleTestCase = (overrides: Partial<TestCase> = {}): TestCase => ({
  ...sampleTestCaseSummary(),
  project_id: QA_PROJECT_ID,
  description: 'Sign in with a valid account.',
  preconditions: 'An account exists.',
  steps: [
    sampleTestStep(),
    sampleTestStep({
      index: 2,
      instruction: 'Submit valid credentials',
      expected_result: 'The dashboard opens',
    }),
  ],
  expected_result: 'The user is signed in',
  estimated_minutes: 5,
  requirements: ['REQ-1'],
  github_issues: ['acme/app#12'],
  repositories: ['acme/app'],
  source_paths: ['frontend/src/auth/**'],
  automated_test_id: 'auth::login::signs_in',
  metadata: {},
  version: 2,
  created_at: qaIso(600),
  created_by: 'owner@example.com',
  ...overrides,
});

export const sampleTestCaseVersion = (overrides: Partial<TestCaseVersion> = {}): TestCaseVersion => {
  const c = sampleTestCase();
  return {
    case_id: c.case_id,
    version: c.current_version,
    title: c.title,
    description: c.description,
    preconditions: c.preconditions,
    steps: c.steps,
    expected_result: c.expected_result,
    priority: c.priority,
    test_type: c.test_type,
    feature: c.feature,
    tags: c.tags,
    change_note: 'Clarified step 2',
    created_at: qaIso(30),
    created_by: 'owner@example.com',
    ...overrides,
  };
};

export const samplePlanProgress = (overrides: Partial<PlanProgress> = {}): PlanProgress => ({
  ...sampleCounts(),
  run_count: 1,
  last_run_id: RUN_ID,
  last_run_at: qaIso(60),
  ...overrides,
});

export const sampleTestPlan = (overrides: Partial<TestPlan> = {}): TestPlan => ({
  plan_id: PLAN_ID,
  project_id: QA_PROJECT_ID,
  name: 'Release 1.4 smoke',
  description: 'Smoke tests for 1.4',
  subsystem: 'web',
  feature: 'Authentication',
  priority: 'high',
  owner: 'owner@example.com',
  assigned_testers: ['tester@example.com', QA_AGENT_ID],
  target_release: '1.4.0',
  repository: 'acme/app',
  target_branch: 'main',
  environment: 'staging',
  prerequisites: 'Staging deployed',
  acceptance_criteria: 'All critical cases pass',
  status: 'ready',
  case_count: 1,
  metadata: {},
  version: 3,
  created_at: qaIso(1000),
  updated_at: qaIso(60),
  created_by: 'owner@example.com',
  progress: samplePlanProgress(),
  ...overrides,
});

export const samplePlanCase = (overrides: Partial<PlanCase> = {}): PlanCase => ({
  case_id: CASE_ID,
  position: 1,
  case: sampleTestCaseSummary(),
  latest_result: 'passed',
  latest_run_id: RUN_ID,
  ...overrides,
});

export const sampleTestPlanDetail = (overrides: Partial<TestPlanDetail> = {}): TestPlanDetail => ({
  ...sampleTestPlan(),
  cases: [samplePlanCase()],
  ...overrides,
});

export const sampleRun = (overrides: Partial<TestRun> = {}): TestRun => ({
  run_id: RUN_ID,
  project_id: QA_PROJECT_ID,
  plan_id: PLAN_ID,
  plan_name: 'Release 1.4 smoke',
  name: 'Staging pass 1',
  repository: 'acme/app',
  branch: 'main',
  commit_sha: COMMIT_SHA,
  build_id: '512',
  environment: 'staging',
  tester: 'tester@example.com',
  status: 'in_progress',
  started_at: qaIso(120),
  notes: 'First pass',
  counts: sampleCounts(),
  version: 1,
  created_by: 'owner@example.com',
  ...overrides,
});

export const sampleExecutionSummary = (overrides: Partial<ExecutionSummary> = {}): ExecutionSummary => ({
  run_id: RUN_ID,
  case_id: CASE_ID,
  case_version: 2,
  title: 'User can sign in',
  position: 1,
  result: 'not_run',
  finalized: false,
  defect_ids: [],
  ...overrides,
});

export const sampleRunDetail = (overrides: Partial<TestRunDetail> = {}): TestRunDetail => ({
  ...sampleRun(),
  executions: [sampleExecutionSummary()],
  ...overrides,
});

export const sampleExecution = (overrides: Partial<TestExecution> = {}): TestExecution => ({
  ...sampleExecutionSummary(),
  case_snapshot: sampleTestCaseVersion(),
  steps: [
    { index: 1, result: 'not_run', evidence_ids: [] },
    { index: 2, result: 'not_run', evidence_ids: [] },
  ],
  evidence_ids: [],
  version: 1,
  corrections: [],
  ...overrides,
});

export const sampleDefect = (overrides: Partial<Defect> = {}): Defect => ({
  defect_id: DEFECT_ID,
  key: 'DEF-1',
  project_id: QA_PROJECT_ID,
  title: 'Login button does nothing',
  description: 'Clicking sign in has no effect.',
  severity: 'high',
  priority: 'high',
  status: 'open',
  environment: 'staging',
  reproduction_steps: '1. Open login\n2. Click sign in',
  expected_behavior: 'Signed in',
  actual_behavior: 'Nothing happens',
  repository: 'acme/app',
  case_id: CASE_ID,
  case_version: 2,
  run_id: RUN_ID,
  pull_requests: [],
  assignee: QA_AGENT_ID,
  assignee_type: 'agent',
  evidence_ids: [],
  tags: ['auth'],
  metadata: {},
  version: 1,
  created_at: qaIso(90),
  updated_at: qaIso(45),
  created_by: 'tester@example.com',
  ...overrides,
});

export const sampleDefectDetail = (overrides: Partial<DefectDetail> = {}): DefectDetail => ({
  ...sampleDefect(),
  history: [{ at: qaIso(90), actor: 'tester@example.com', action: 'created', to_status: 'open' }],
  allowed_transitions: ['triaged', 'assigned', 'deferred', 'duplicate'],
  ...overrides,
});

export const sampleEvidence = (overrides: Partial<EvidenceAttachment> = {}): EvidenceAttachment => ({
  evidence_id: EVIDENCE_ID,
  project_id: QA_PROJECT_ID,
  filename: 'screenshot.png',
  content_type: 'image/png',
  size: 2048,
  kind: 'screenshot',
  status: 'available',
  run_id: RUN_ID,
  case_id: CASE_ID,
  uploaded_by: 'tester@example.com',
  created_at: qaIso(50),
  ...overrides,
});

export const sampleReport = (overrides: Partial<AutomatedReport> = {}): AutomatedReport => ({
  report_id: REPORT_ID,
  project_id: QA_PROJECT_ID,
  repository: 'acme/app',
  branch: 'main',
  commit_sha: COMMIT_SHA,
  build_id: '512',
  environment: 'staging',
  framework: 'pytest',
  suite: 'backend-unit',
  source_format: 'json',
  totals: { total: 10, passed: 9, failed: 1, skipped: 0, errors: 0 },
  pass_rate: 90,
  outcome: 'failed',
  workflow_conclusion: 'failure',
  duration_ms: 12_000,
  received_at: qaIso(20),
  artifacts: [],
  metadata: {},
  results_truncated: false,
  totals_mismatch: false,
  ...overrides,
});

export const sampleReportDetail = (
  overrides: Partial<AutomatedReportDetail> = {},
): AutomatedReportDetail => ({
  ...sampleReport(),
  suites: [
    { index: 0, name: 'backend-unit', totals: { total: 10, passed: 9, failed: 1, skipped: 0, errors: 0 } },
  ],
  ...overrides,
});

export const sampleAutomatedResult = (overrides: Partial<AutomatedResult> = {}): AutomatedResult => ({
  index: 0,
  suite: 'backend-unit',
  name: 'test_login',
  classname: 'tests.test_auth',
  status: 'failed',
  duration_ms: 120,
  message: 'AssertionError: expected 200',
  ...overrides,
});

export const sampleAutomatedSummaryEntry = (
  overrides: Partial<AutomatedSummaryEntry> = {},
): AutomatedSummaryEntry => ({
  suite: 'backend-unit',
  branch: 'main',
  latest: sampleReport(),
  trend: [
    {
      report_id: REPORT_ID,
      outcome: 'failed',
      pass_rate: 90,
      received_at: qaIso(20),
      commit_sha: COMMIT_SHA,
    },
  ],
  ...overrides,
});

export const sampleRegressionRule = (overrides: Partial<RegressionRule> = {}): RegressionRule => ({
  rule_id: 'rul_0123456789abcdef0123456789abcdef',
  project_id: QA_PROJECT_ID,
  name: 'Auth changes',
  description: 'Run auth cases when auth code changes',
  file_patterns: ['frontend/src/auth/**'],
  repositories: ['acme/app'],
  subsystems: [],
  features: ['Authentication'],
  tags: [],
  case_ids: [CASE_ID],
  depends_on_rule_ids: [],
  enabled: true,
  version: 1,
  created_at: qaIso(2000),
  updated_at: qaIso(2000),
  ...overrides,
});

export const sampleRecommendation = (
  overrides: Partial<RegressionRecommendation> = {},
): RegressionRecommendation => ({
  recommendation_id: REC_ID,
  project_id: QA_PROJECT_ID,
  repository: 'acme/app',
  pull_number: 42,
  commit_sha: COMMIT_SHA,
  changed_files: ['frontend/src/auth/login.ts'],
  changed_files_source: 'github_pull_request',
  coverage_complete: true,
  explanation: ['Rule "Auth changes" matched frontend/src/auth/login.ts'],
  matched_rule_ids: ['rul_0123456789abcdef0123456789abcdef'],
  cases: [
    {
      case_id: CASE_ID,
      title: 'User can sign in',
      test_type: 'manual',
      priority: 'high',
      reasons: ['Rule "Auth changes" matched frontend/src/auth/login.ts'],
    },
  ],
  status: 'proposed',
  created_at: qaIso(15),
  created_by: 'owner@example.com',
  ...overrides,
});

export const sampleGate = (overrides: Partial<QualityGate> = {}): QualityGate => ({
  gate_id: 'gat_manual',
  type: 'manual_plans',
  label: 'Manual plans pass',
  required: true,
  config: { plan_ids: [PLAN_ID] },
  ...overrides,
});

export const sampleRelease = (overrides: Partial<ReleaseCandidate> = {}): ReleaseCandidate => ({
  rc_id: RC_ID,
  project_id: QA_PROJECT_ID,
  name: 'Release 1.4',
  version_label: '1.4.0',
  environment: 'prod',
  commits: [{ repository: 'acme/app', commit_sha: COMMIT_SHA, pull_number: 42 }],
  gates: [sampleGate()],
  status: 'not_assessed',
  version: 1,
  created_at: qaIso(300),
  updated_at: qaIso(30),
  created_by: 'owner@example.com',
  ...overrides,
});

export const sampleGateResult = (overrides: Partial<QualityGateResult> = {}): QualityGateResult => ({
  gate_id: 'gat_manual',
  type: 'manual_plans',
  label: 'Manual plans pass',
  required: true,
  result: 'incomplete',
  summary: '1 case not run',
  details: ['User can sign in: not run'],
  evidence: [],
  ...overrides,
});

export const sampleAssessment = (overrides: Partial<ReadinessAssessment> = {}): ReadinessAssessment => ({
  assessment_id: 'asm_0123456789abcdef0123456789abcdef',
  rc_id: RC_ID,
  status: 'in_progress',
  results: [sampleGateResult()],
  assessed_at: qaIso(10),
  assessed_by: 'owner@example.com',
  commits: [{ repository: 'acme/app', commit_sha: COMMIT_SHA, pull_number: 42 }],
  ...overrides,
});

export const sampleReleaseDetail = (
  overrides: Partial<ReleaseCandidateDetail> = {},
): ReleaseCandidateDetail => ({
  ...sampleRelease(),
  latest_assessment: sampleAssessment(),
  approvals: [],
  ...overrides,
});

export const sampleQaSettings = (overrides: Partial<QaSettings> = {}): QaSettings => ({
  project_id: QA_PROJECT_ID,
  require_verification_to_close: true,
  default_gates: [sampleGate()],
  evidence_retention_days: 90,
  version: 2,
  updated_at: qaIso(500),
  ...overrides,
});

export const sampleQaOverview = (overrides: Partial<QaOverview> = {}): QaOverview => ({
  project_id: QA_PROJECT_ID,
  generated_at: qaIso(0),
  plans: { total: 2, by_status: { ready: 1, in_progress: 1 } },
  cases: { total: 12, by_type: { manual: 8, unit: 4 } },
  runs: { active: 1, completed_recent: 3 },
  latest_results: sampleCounts({ total: 12, passed: 8, failed: 2, blocked: 1, not_run: 1, pass_rate: 72.7 }),
  historical_results: sampleCounts({
    total: 30,
    passed: 24,
    failed: 4,
    blocked: 2,
    not_run: 0,
    pass_rate: 80,
  }),
  awaiting_execution: 1,
  defects: {
    open: 3,
    critical_open: 1,
    high_open: 1,
    awaiting_retest: 1,
    by_severity: { critical: 1, high: 1, low: 1 },
  },
  automated: {
    reports_recent: 4,
    latest_outcomes: [
      {
        project_id: QA_PROJECT_ID,
        suite: 'backend-unit',
        branch: 'main',
        outcome: 'failed',
        pass_rate: 90,
        received_at: qaIso(20),
        report_id: REPORT_ID,
      },
    ],
    trend: [{ date: '2026-12-06', passed: 3, failed: 1, reports: 4 }],
  },
  manual_trend: [{ date: '2026-12-06', passed: 8, failed: 2, blocked: 1, executions: 11 }],
  regression: { proposed: 1, recent: [sampleRecommendation()] },
  readiness: [
    {
      project_id: QA_PROJECT_ID,
      rc_id: RC_ID,
      name: 'Release 1.4',
      status: 'in_progress',
      updated_at: qaIso(30),
    },
  ],
  projects_included: 1,
  partial: false,
  ...overrides,
});

/** Overview of an account where nothing has been executed yet. */
export const emptyQaOverview = (overrides: Partial<QaOverview> = {}): QaOverview => ({
  ...sampleQaOverview(),
  plans: { total: 0, by_status: {} },
  cases: { total: 0, by_type: {} },
  runs: { active: 0, completed_recent: 0 },
  latest_results: emptyCounts(),
  historical_results: emptyCounts(),
  awaiting_execution: 0,
  defects: { open: 0, critical_open: 0, high_open: 0, awaiting_retest: 0, by_severity: {} },
  automated: { reports_recent: 0, latest_outcomes: [], trend: [] },
  manual_trend: [],
  regression: { proposed: 0, recent: [] },
  readiness: [],
  ...overrides,
});

export const sampleProjectQaSummary = (overrides: Partial<ProjectQaSummary> = {}): ProjectQaSummary => ({
  project_id: QA_PROJECT_ID,
  plans: [sampleTestPlan()],
  coverage: { cases: 12, cases_in_plans: 9, automated_linked: 4, by_type: { manual: 8, unit: 4 } },
  recent_runs: [sampleRun()],
  open_defects: [sampleDefect()],
  latest_automated: [sampleReport()],
  readiness: [sampleRelease()],
  ...overrides,
});

export const sampleAgentQaSummary = (overrides: Partial<AgentQaSummary> = {}): AgentQaSummary => ({
  agent_id: QA_AGENT_ID,
  defects: [sampleDefect()],
  plans: [sampleTestPlan()],
  ...overrides,
});

/** `{ data: { items }, pagination }` page envelope for list endpoints. */
export const qaPage = <T>(items: T[], next: string | null = null) => ({
  data: { items },
  pagination: { limit: 25, next_cursor: next },
});
