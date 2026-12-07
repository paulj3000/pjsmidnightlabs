import { vi } from 'vitest';
import type { AiApi } from '../services/aiApi';
import type { AiPmApi } from '../services/aiPmApi';
import type { AiQaApi } from '../services/aiQaApi';
import type { AiStatus } from '../types/ai';
import type {
  AiQaDashboard,
  AiQaSettings,
  AiTestCase,
  CoverageOutput,
  DefectAnalysisOutput,
  FailureAnalysisOutput,
  ManagerReportOutput,
  ManualAssistantOutput,
  RegressionOutput,
  TestCasesOutput,
  TestPlanOutput,
  VisualReviewOutput,
} from '../types/aiQa';
import { INJECTED, fakeAiApi as fakePmAiApi } from './aiPmFixtures';
import { PROJECT_ID } from './platformFixtures';

export { INJECTED, runList, sampleRun } from './aiPmFixtures';

export const sampleQaSettings = (overrides: Partial<AiQaSettings> = {}): AiQaSettings => ({
  visual_qa_enabled: false,
  visual_qa_project_ids: [],
  visual_qa_allow_external_providers: false,
  visual_qa_include_notes: false,
  visual_qa_max_evidence: 5,
  visual_qa_max_bytes: 5 * 1024 * 1024,
  version: 0,
  note: 'Image bytes are never sent to a provider in this version: only evidence metadata.',
  ...overrides,
});

export function fakeQaApi(overrides: Partial<AiQaApi> = {}): AiQaApi {
  return {
    getSettings: vi.fn().mockResolvedValue(sampleQaSettings()),
    putSettings: vi
      .fn()
      .mockImplementation(async (u: Partial<AiQaSettings>) => sampleQaSettings({ ...u, version: 1 })),
    getDashboard: vi.fn().mockResolvedValue(sampleQaDashboard()),
    ...overrides,
  };
}

/** An AI API with the PM run endpoints (used to start `qa.*` runs) and the QA endpoints. */
export function fakeQaAiApi(
  qa: Partial<AiQaApi> = {},
  pm: Partial<AiPmApi> = {},
  status: Partial<AiStatus> = {},
): AiApi {
  return { ...fakePmAiApi(pm, status), qa: fakeQaApi(qa) } as AiApi;
}

export const aiCase = (overrides: Partial<AiTestCase> = {}): AiTestCase => ({
  key: 'TC-AI-1',
  title: 'Checkout rejects an expired card',
  description: INJECTED,
  test_type: 'functional',
  priority: 'high',
  preconditions: 'A cart with one item.',
  steps: [{ instruction: 'Pay with an expired card', expected_result: 'A clear error is shown' }],
  expected_result: 'The payment is refused.',
  requirement_refs: ['requirement:req_1'],
  duplicate_of: null,
  evidence_refs: ['requirement:req_1'],
  ...overrides,
});

export const testPlanOutput = (): TestPlanOutput => ({
  summary: 'Plan for checkout.',
  plan: {
    name: 'Checkout plan',
    objectives: ['Verify card errors'],
    scope: 'Checkout',
    out_of_scope: ['Refunds'],
    preconditions: [],
    environments: ['staging'],
    test_data: [],
    expected_outcomes: [],
    acceptance_criteria: ['Every high-priority case is executed'],
    priority: 'high',
  },
  test_cases: [aiCase(), aiCase({ key: 'TC-AI-2', title: 'Duplicate', duplicate_of: 'qa_case:tc_1' })],
  automated_test_recommendations: [
    { title: 'Card validator unit tests', level: 'unit', reason: 'Fast feedback' },
  ],
  regression_cases: [
    { case_ref: 'qa_case:tc_1', reason: 'Touches payment', evidence_refs: ['qa_case:tc_1'] },
  ],
  missing_information: ['Supported card brands'],
  limitations: null,
});

export const testCasesOutput = (): TestCasesOutput => ({
  summary: 'Two cases.',
  test_cases: [aiCase()],
  missing_information: [],
  limitations: 'Generated from the requirement text only.',
});

export const managerOutput = (): ManagerReportOutput => ({
  summary: INJECTED,
  quality_assessment: 'concerns',
  assessment_reasoning: 'Two requirements have no cases.',
  coverage_gaps: [{ title: 'Login untested', detail: 'No cases', evidence_refs: ['metric:qa_facts'] }],
  recommended_tests: [],
  retest_priorities: [
    {
      target_ref: 'defect:def_1',
      priority: 'high',
      reason: 'Ready for retest',
      evidence_refs: ['defect:def_1'],
    },
  ],
  release_risks: [],
  missing_information: [],
});

export const manualOutput = (): ManualAssistantOutput => ({
  summary: 'Prepare the run.',
  prerequisites: ['Test account'],
  steps: [{ instruction: 'Open checkout', expected_behavior: 'The cart is shown' }],
  clarifications: [],
  additional_observations: [],
  error_interpretation: null,
  suggested_screenshots: ['The error banner'],
  related_cases: [],
  related_refs: [],
  defect_report: [
    {
      title: 'Error banner missing',
      description: INJECTED,
      severity: 'medium',
      severity_reasoning: 'Workaround exists',
      reproduction_steps: ['Pay with an expired card'],
      expected_behavior: 'An error',
      actual_behavior: 'Nothing',
      environment: 'staging',
      evidence_refs: ['qa_case:tc_1'],
    },
  ],
  recommended_agent: [],
  corrective_prompt: null,
  regression_suggestions: [],
  retest_instructions: [],
  missing_information: [],
});

export const visualOutput = (): VisualReviewOutput => ({
  summary: 'Metadata-only review.',
  observations: [
    {
      kind: 'observation',
      category: 'layout',
      title: 'Tester noted overlap',
      detail: INJECTED,
      evidence_refs: ['evidence:evd_1'],
    },
    {
      kind: 'inferred_cause',
      category: 'responsive',
      title: 'Possibly a breakpoint issue',
      detail: 'Inferred from the file name.',
      evidence_refs: ['evidence:evd_1'],
    },
  ],
  comparisons: [],
  requires_interactive_verification: ['Resize the window'],
  limitations: ['Image content was not analysed.'],
});

export const regressionOutput = (): RegressionOutput => ({
  summary: 'Payment changes.',
  affected_areas: [{ name: 'Checkout', impact: 'direct', reason: 'Changed file', evidence_refs: [] }],
  recommended_cases: [
    { case_ref: 'qa_case:tc_1', impact: 'direct', reason: 'Covers payment', evidence_refs: ['qa_case:tc_1'] },
  ],
  new_tests: [aiCase()],
  information_limitations: ['No dependency graph'],
  coverage_statement: 'AI-recommended regression coverage is never exhaustive.',
});

export const coverageOutput = (): CoverageOutput => ({
  summary: 'Coverage gaps.',
  measured_coverage_note: 'Line coverage 62.5% (measured from the report).',
  gaps: [
    {
      category: 'untested_code_path',
      basis: 'measured',
      title: 'pay.py',
      detail: '0 of 8 lines',
      evidence_refs: [],
    },
    {
      category: 'missing_security_test',
      basis: 'inferred',
      title: 'No auth tests',
      detail: INJECTED,
      evidence_refs: [],
    },
  ],
  proposed_tasks: [],
  missing_information: [],
});

export const defectOutput = (): DefectAnalysisOutput => ({
  summary: 'Likely a validation issue.',
  suspected_components: [{ name: 'Card validator', evidence_refs: ['defect:def_1'] }],
  hypotheses: [
    {
      cause: INJECTED,
      status: 'hypothesis',
      confidence: 'medium',
      supporting_evidence_refs: ['defect:def_1'],
      how_to_verify: 'Run the validator with an expired date',
    },
  ],
  alternative_explanations: ['Gateway timeout'],
  diagnostic_steps: ['Check logs'],
  corrective_tasks: [
    {
      title: 'Fix validator',
      description: 'Reject expired',
      priority: 'high',
      evidence_refs: ['defect:def_1'],
    },
  ],
  recommended_agent: [],
  regression_tests: [],
  retest_procedure: ['Repeat the reproduction steps'],
  similar_defect_refs: ['defect:def_2'],
  missing_information: [],
});

export const failureOutput = (): FailureAnalysisOutput => ({
  summary: 'One failure.',
  failures: [
    {
      test_name: 'test_checkout',
      category: 'timing_or_concurrency',
      confidence: 'low',
      reasoning: INJECTED,
      related_changes: [],
      historical_note: 'Failed twice in the last 5 reports.',
      evidence_refs: ['qa_result:aqr_1:0'],
    },
  ],
  investigation_steps: ['Rerun locally'],
  proposed_tasks: [],
  proposed_defects: [],
  missing_information: [],
});

export const sampleQaDashboard = (overrides: Partial<AiQaDashboard> = {}): AiQaDashboard => ({
  project_id: PROJECT_ID,
  measured: {
    label: 'Measured: from stored QA records and CI reports. Not produced by AI.',
    facts: {
      definition: 'Measured counts.',
      active_cases: 4,
      cases_by_latest_result: { passed: 1, not_run: 3 },
      cases_never_executed: 3,
      requirements_considered: 3,
      requirements_without_linked_cases: 1,
    },
    untested_requirements: [{ requirement_id: 'req_2', key: 'REQ-2', title: 'Login works' }],
    failed_automated_tests: [
      {
        report_id: 'aqr_1',
        suite: 'backend',
        framework: 'pytest',
        outcome: 'failed',
        branch: 'main',
        commit_sha: 'abc1234',
        received_at: '2026-12-07T10:00:00Z',
        failed_tests: [{ index: 0, name: INJECTED, status: 'failed' }],
      },
    ],
    defects_requiring_analysis: [
      { defect_id: 'def_1', key: 'DEF-1', severity: 'high', status: 'open', title: 'Checkout broken' },
    ],
    defects_awaiting_retest: [],
  },
  ai: {
    label: 'AI findings: advisory proposals and analyses. Not verified defects or test results.',
    recommended_tests: [
      {
        recommendation_id: 'airec_t1',
        kind: 'qa_plan',
        title: 'Add case: expired card',
        status: 'proposed',
        feature: 'qa.test_cases',
        impact: 'low',
        simulated: true,
        created_at: '2026-12-07T10:00:00Z',
        action_type: 'create_test_cases',
        label: 'Simulated',
      },
    ],
    qa_plans: [],
    regression_tests: [],
    proposed_defects: [],
    proposed_tasks: [],
    recent_analyses: [
      {
        run_id: 'airun_q1',
        feature: 'qa.coverage',
        status: 'succeeded',
        simulated: true,
        label: 'Simulated',
        created_at: '2026-12-07T10:00:00Z',
      },
    ],
  },
  visual_qa: { enabled: false, external_providers_allowed: false },
  related: {
    code_review: 'Code review and security findings are shown on the Code Review dashboard.',
    release_readiness: 'Release readiness is decided by the QA Manager deterministic gates.',
  },
  ...overrides,
});
