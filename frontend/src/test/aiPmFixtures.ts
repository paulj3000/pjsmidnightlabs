import { vi } from 'vitest';
import type { AiApi } from '../services/aiApi';
import type { AiPmApi } from '../services/aiPmApi';
import type { AiStatus } from '../types/ai';
import type {
  AiRun,
  PlanOutput,
  PortfolioOutput,
  PrioritizationOutput,
  ReportOutput,
  ReportSchedule,
  RequirementsOutput,
  RisksOutput,
  StatusOutput,
} from '../types/aiPm';
import { fakeAiApi as fakeCenterApi } from './aiFixtures';
import { PROJECT_ID } from './platformFixtures';

/** An AI-controlled string that must render as text, never as markup. */
export const INJECTED = '<img src=x onerror="alert(1)"> **bold** [link](https://evil.example)';

export const sampleAiStatus = (overrides: Partial<AiStatus> = {}): AiStatus => ({
  service: 'ai',
  api_version: '1',
  release: '0.6.0',
  ai_enabled: true,
  processing_available: true,
  providers: ['simulated'],
  provider_status: 'configured',
  supported_providers: ['simulated'],
  bedrock_enabled: false,
  queue_configured: true,
  limits: { paid_calls: 'disabled', budget_boundary: 'account' },
  usage: { refused_requests: 0, cost_usd: 1.25, cost_kind: 'estimated' },
  account_enabled: true,
  simulated_only: true,
  mode: 'advisory',
  ...overrides,
});

const finding = (title: string, severity: 'critical' | 'high' | 'medium' | 'low' | 'info' = 'high') => ({
  title,
  detail: `${title} detail`,
  severity,
  evidence_refs: ['task:tsk_1'],
});

export const statusOutput = (o: Partial<StatusOutput> = {}): StatusOutput => ({
  executive_summary: INJECTED,
  health: 'at_risk',
  current_status: '2 of 3 tasks open.',
  development_progress: '33% of tasks done (1/3).',
  qa_progress: 'No QA runs.',
  accomplishments: [finding('Login shipped', 'info')],
  outstanding_work: [],
  critical_blockers: [finding('Card payments blocked', 'critical')],
  integration_risks: [],
  security_concerns: [],
  agent_utilization: 'No agents active.',
  recommended_next_actions: [
    {
      action: 'Fix the card defect',
      rationale: 'Blocks release.',
      priority: 'high',
      evidence_refs: ['defect:def_1'],
    },
  ],
  missing_evidence: ['No test results.'],
  release_readiness: {
    verdict: 'not_ready',
    rationale: 'Critical defect open.',
    evidence_refs: ['defect:def_1'],
  },
  limitations: 'Simulated output.',
  ...o,
});

export const portfolioOutput = (): PortfolioOutput => ({
  summary: 'Two projects.',
  projects: [
    {
      headline: 'Checkout needs attention',
      attention: 'needs_attention',
      suggested_focus: 'Fix defects',
      evidence_refs: [],
    },
    { headline: 'Docs are fine', attention: 'none', suggested_focus: 'Nothing', evidence_refs: [] },
  ],
  recommendations: [
    {
      kind: 'focus',
      title: 'Move an agent to Checkout',
      detail: 'More capacity',
      respects_owner_priorities: false,
      evidence_refs: [],
    },
  ],
  conflicts: [],
  capacity: 'One agent.',
  missing_information: [],
  limitations: null,
});

export const prioritizationOutput = (): PrioritizationOutput => ({
  summary: 'Ranked 2 tasks.',
  ranked: [
    {
      rank: 1,
      task_id: 'tsk_1',
      classification: 'critical_path',
      recommended_priority: 'high',
      reasoning: 'Blocks tests.',
      factors: ['blocks_other_work'],
      evidence_refs: ['task:tsk_1'],
    },
  ],
  owner_decisions: ['Decide whether to defer reporting.'],
  missing_information: [],
  limitations: null,
});

export const requirementsOutput = (): RequirementsOutput => ({
  summary: 'Two requirements.',
  requirements: [
    {
      key: 'R1',
      type: 'functional',
      title: 'Save a card',
      description: INJECTED,
      priority: 'high',
      acceptance_criteria: ['A saved card is listed'],
      rationale: 'Faster checkout',
      evidence_refs: [],
    },
  ],
  dependencies: [],
  risks: ['PCI scope'],
  assumptions: [],
  open_questions: ['Which providers?'],
  limitations: null,
});

export const planOutput = (): PlanOutput => ({
  summary: 'Plan with 2 tasks.',
  objectives: ['Ship card saving'],
  scope: 'Card saving',
  exclusions: [],
  architecture_considerations: [],
  workstreams: [{ name: 'backend', description: 'API', suggested_agent: null }],
  tasks: [
    {
      key: 'T1',
      title: 'Implement card vault',
      description: 'Store tokens',
      type: 'feature',
      priority: 'high',
      workstream: 'backend',
      milestone: 'M1',
      depends_on: [],
      suggested_agent: null,
      estimate_hours: { low: 4, high: 12 },
      acceptance_criteria: [],
      evidence_refs: ['requirement:req_1'],
    },
    {
      key: 'T2',
      title: 'Test card vault',
      description: 'Tests',
      type: 'testing',
      priority: 'medium',
      workstream: 'backend',
      milestone: 'M1',
      depends_on: ['T1'],
      suggested_agent: null,
      estimate_hours: { low: 2, high: 6 },
      acceptance_criteria: [],
      evidence_refs: [],
    },
  ],
  milestones: [{ name: 'M1', description: 'Vault', task_keys: ['T1', 'T2'] }],
  integration_strategy: 'Feature flag',
  test_strategy: 'Unit and e2e',
  qa_requirements: [],
  security_considerations: ['Tokenise'],
  risks: [],
  owner_decisions: [],
  confirmed_requirements: { evidence_refs: ['requirement:req_1'] },
  assumptions: [],
  limitations: null,
});

export const risksOutput = (): RisksOutput => ({
  summary: 'Two risks.',
  risks: [
    {
      title: 'Dependency cycle',
      description: 'T1 and T2 depend on each other.',
      category: 'dependency',
      severity: 'critical',
      affected_task_ids: ['tsk_1'],
      mitigation: 'Break the cycle',
      owner_decision: 'Which task goes first?',
      evidence_refs: ['metric:dependencies'],
    },
    {
      title: 'Docs lag',
      description: 'Docs are behind.',
      category: 'documentation',
      severity: 'low',
      affected_task_ids: [],
      mitigation: 'Write docs',
      owner_decision: null,
      evidence_refs: [],
    },
  ],
  critical_path: { summary: 'T1 then T2', evidence_refs: ['metric:dependencies'] },
  missing_information: [],
  limitations: null,
});

export const reportOutput = (): ReportOutput => ({
  title: 'Daily development summary',
  summary: INJECTED,
  facts: [{ statement: '3 tasks open', evidence_refs: ['metric:task_status'] }],
  history: [],
  recommendations: [{ statement: 'Fix the defect first', evidence_refs: ['defect:def_1'] }],
  metrics: [{ label: 'Open tasks', value: '3', evidence_refs: ['metric:task_status'] }],
  missing_information: [],
  limitations: null,
});

export function sampleRun<O>(feature: string, output: O, overrides: Partial<AiRun<O>> = {}): AiRun<O> {
  return {
    run_id: 'airun_01',
    feature,
    project_id: PROJECT_ID,
    status: 'succeeded',
    trigger: 'user',
    simulated: true,
    label: 'Simulated',
    provider: 'simulated',
    model: 'simulated-structured-v1',
    output,
    cost: { amount_usd: 0, kind: 'simulated', label: null },
    links: { recommendation_ids: ['airec_1'] },
    error: null,
    created_at: new Date(Date.now() - 60_000).toISOString(),
    finished_at: new Date().toISOString(),
    ...overrides,
  };
}

export const sampleSchedule = (overrides: Partial<ReportSchedule> = {}): ReportSchedule => ({
  enabled: false,
  timezone: 'UTC',
  hour: 7,
  weekday: 0,
  notify: true,
  entries: [],
  version: 0,
  platform_enabled: true,
  scheduled_ai_enabled: true,
  ai_enabled: true,
  report_types: [
    { report_type: 'daily_summary', label: 'Daily development summary', scope: 'project' },
    { report_type: 'cross_project_executive', label: 'Cross-project executive report', scope: 'account' },
  ],
  history: [],
  notes: [],
  ...overrides,
});

export function fakePmApi(overrides: Partial<AiPmApi> = {}): AiPmApi {
  return {
    startRun: vi.fn().mockRejectedValue(new Error('not mocked')),
    getRun: vi.fn().mockRejectedValue(new Error('not mocked')),
    listRuns: vi
      .fn()
      .mockResolvedValue({ data: { items: [] }, pagination: { limit: 10, next_cursor: null } }),
    getReportSchedule: vi.fn().mockResolvedValue(sampleSchedule()),
    putReportSchedule: vi.fn().mockRejectedValue(new Error('not mocked')),
    ...overrides,
  };
}

export function fakeAiApi(
  pm: Partial<AiPmApi> = {},
  status: Partial<AiStatus> = {},
  configured = true,
): AiApi {
  // Only the members the AI Project Manager pages use; the cast keeps this fixture independent of other AI APIs.
  return {
    ...fakeCenterApi(),
    configured,
    getAiStatus: vi.fn().mockResolvedValue(sampleAiStatus(status)),
    pm: fakePmApi(pm),
  } as unknown as AiApi;
}

export const runList = (items: AiRun[]) => ({
  data: { items },
  pagination: { limit: 10, next_cursor: null },
});
