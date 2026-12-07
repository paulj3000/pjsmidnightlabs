import { vi } from 'vitest';
import type { AiApi } from '../services/aiApi';
import { createAiPmApi } from '../services/aiPmApi';
import { createAiReviewApi } from '../services/aiReviewApi';
import { createAiQaApi } from '../services/aiQaApi';
import type { AiStatus } from '../types/ai';
import type {
  AiPolicy,
  AiProvider,
  AiRun,
  AiSettings,
  AiUsage,
  Conversation,
  Recommendation,
  RecommendationDetail,
} from '../types/aiCenter';
import { PROJECT_ID } from './platformFixtures';

export const REC_ID = 'airec_01m99574qvq0j0y46r547b6312';
export const RUN_ID = 'airun_01m99574f2g2xraz9mg1zd1xy2';
export const CONV_ID = 'aiconv_01m99574e8w94bfpk2ayd8331y';
export const HASH = 'a'.repeat(64);

export const sampleAiStatus = (overrides: Partial<AiStatus> = {}): AiStatus => ({
  service: 'ai',
  api_version: 'v1',
  release: '0.6.0',
  ai_enabled: true,
  account_enabled: true,
  processing_available: false,
  providers: ['simulated'],
  provider_status: 'configured',
  simulated_only: true,
  supported_providers: ['bedrock', 'openai'],
  bedrock_enabled: false,
  queue_configured: false,
  limits: { paid_calls: 'disabled', budget_boundary: 'Reserve first.' },
  usage: { refused_requests: 0, cost_usd: 0, cost_kind: 'estimated' },
  mode: 'assisted',
  ...overrides,
});

export const sampleRecommendation = (overrides: Partial<Recommendation> = {}): Recommendation => ({
  recommendation_id: REC_ID,
  kind: 'task',
  title: 'Define acceptance tests before execution starts',
  summary: 'No execution job has run for this work yet.',
  action: { type: 'create_task', params: { title: 'Define acceptance tests (TASK-1)', type: 'testing' } },
  targets: [{ type: 'task', id: 'tsk_1', version: 1, label: 'TASK-1 Implement login' }],
  evidence: [{ ref: 'task:tsk_1' }],
  risks: ['Creates a draft task in Backlog; nothing is assigned or dispatched.'],
  costs: null,
  expected_outcome: 'A draft testing task appears in the project backlog.',
  impact: 'low',
  requires_confirmation: false,
  project_id: PROJECT_ID,
  source_run_id: RUN_ID,
  feature: 'coord.execution_monitor',
  status: 'proposed',
  expires_at: '2026-12-21T21:05:38.555Z',
  approval_hash: HASH,
  approval: null,
  history: [
    { at: '2026-12-07T21:05:38.555Z', actor: 'ai:coord.execution_monitor', to: 'proposed', event: 'created' },
  ],
  simulated: true,
  label: 'Simulated',
  created_at: '2026-12-07T21:05:38.555Z',
  operation: 'draft_recommendation',
  capabilities: { mode: 'assisted', can_approve: true, can_apply: true, reason: null },
  ...overrides,
});

export const sampleRecommendationDetail = (
  overrides: Partial<RecommendationDetail> = {},
  preview: Partial<RecommendationDetail['preview']> = {},
): RecommendationDetail => {
  const base = sampleRecommendation(overrides);
  return {
    ...base,
    preview: {
      what_changes: ["A new task 'Define acceptance tests (TASK-1)' is created in Backlog (draft)."],
      affected_resources: [
        {
          type: 'task',
          id: 'tsk_1',
          label: 'TASK-1 Implement login',
          version_at_proposal: 1,
          current_version: 1,
          changed_since_proposal: false,
        },
      ],
      evidence: base.evidence,
      required_permissions: ['Account member (owner)', 'Task create'],
      potential_cost: { estimate: null, note: 'Applying calls no AI provider.' },
      risks: base.risks,
      expected_outcome: base.expected_outcome,
      executor: { supported: true, label: 'Create draft task', reason: null },
      requires_confirmation: base.requires_confirmation,
      confirmation_phrase: base.requires_confirmation ? 'APPROVE HIGH-IMPACT ACTION' : null,
      capabilities: base.capabilities!,
      operation: base.operation!,
      ...preview,
    },
  };
};

export const sampleRun = (overrides: Partial<AiRun> = {}): AiRun => ({
  run_id: RUN_ID,
  feature: 'coord.execution_monitor',
  project_id: PROJECT_ID,
  status: 'succeeded',
  simulated: true,
  label: 'Simulated',
  provider: 'simulated',
  model: 'simulated-structured-v1',
  usage: { input_tokens: 1784, output_tokens: 142, total_tokens: 1926, reported: true },
  cost: { amount_usd: 0, kind: 'simulated', label: 'Simulated (no cost)' },
  links: { recommendation_ids: [REC_ID] },
  output: {
    summary: 'Simulated execution monitoring over 0 job(s).',
    actions: [{ type: 'request_tests', title: 'Define acceptance tests', evidence_refs: ['task:tsk_1'] }],
  },
  created_at: '2026-12-07T21:05:38.274Z',
  ...overrides,
});

export const sampleConversation = (overrides: Partial<Conversation> = {}): Conversation => ({
  conversation_id: CONV_ID,
  title: 'Which jobs are stuck?',
  scope: 'project',
  project_id: PROJECT_ID,
  message_count: 2,
  created_at: '2026-12-07T21:05:38.200Z',
  updated_at: '2026-12-07T21:05:38.600Z',
  messages: [
    {
      message_id: 'aimsg_1',
      role: 'user',
      text: 'Which jobs are stuck?',
      project_id: PROJECT_ID,
      created_at: '2026-12-07T21:05:38.200Z',
    },
    {
      message_id: 'aimsg_2',
      role: 'assistant',
      text: 'Started execution monitoring (coord.execution_monitor).',
      intent: 'execution',
      intent_label: 'Execution monitoring',
      feature: 'coord.execution_monitor',
      run_id: RUN_ID,
      project_id: PROJECT_ID,
      created_at: '2026-12-07T21:05:38.600Z',
    },
  ],
  ...overrides,
});

export const sampleAiSettings = (overrides: Partial<AiSettings> = {}): AiSettings => ({
  enabled: false,
  mode: 'advisory',
  allowed_providers: [],
  default_provider: null,
  fallback_providers: [],
  data_handling: {},
  prompt_retention_days: 30,
  run_retention_days: 90,
  max_concurrent_runs: 3,
  scheduled_enabled: false,
  version: 0,
  platform_enabled: true,
  effective_enabled: false,
  ...overrides,
});

export const samplePolicy = (overrides: Partial<AiPolicy> = {}): AiPolicy => ({
  auto_apply: [],
  available_rules: [
    { rule: 'draft_task', description: 'Create a draft (backlog) task proposed by AI.' },
    { rule: 'internal_report', description: 'File an informational AI report (no platform change).' },
    { rule: 'owner_notification', description: 'Send an in-app notification to the owner.' },
  ],
  version: 0,
  updated_at: null,
  updated_by: null,
  note: 'Auto-apply happens only in policy mode.',
  mode: 'advisory',
  ...overrides,
});

export const sampleProvider = (overrides: Partial<AiProvider> = {}): AiProvider => ({
  provider: 'openai',
  label: 'OpenAI',
  support: 'supported',
  verified_against_service: true,
  simulated: false,
  allowed: false,
  data_handling: 'Requests go to OpenAI.',
  data_handling_acknowledged: false,
  credential: { provider: 'openai', configured: false, auth: 'api_key', masked: null },
  default_models: {},
  ...overrides,
});

export const sampleUsage = (overrides: Partial<AiUsage> = {}): AiUsage => ({
  items: [
    {
      run_id: RUN_ID,
      feature: 'coord.execution_monitor',
      project_id: PROJECT_ID,
      provider: 'simulated',
      model: 'simulated-structured-v1',
      simulated: true,
      cost_usd: 0,
      cost_kind: 'simulated',
      cost_label: 'Simulated (no cost)',
      latency_ms: 3,
      recorded_at: '2026-12-07T21:06:19.013Z',
    },
  ],
  totals: {
    provider: { simulated: { calls: 1, cost_usd: 0, input_tokens: 1235, output_tokens: 67, simulated: 1 } },
    model: {
      'simulated-structured-v1': {
        calls: 1,
        cost_usd: 0,
        input_tokens: 1235,
        output_tokens: 67,
        simulated: 1,
      },
    },
    feature: {
      'coord.execution_monitor': {
        calls: 1,
        cost_usd: 0,
        input_tokens: 1235,
        output_tokens: 67,
        simulated: 1,
      },
    },
    project: { [PROJECT_ID]: { calls: 1, cost_usd: 0, input_tokens: 1235, output_tokens: 67, simulated: 1 } },
  },
  days: 30,
  complete: true,
  unavailable_metrics: [
    'provider-reported money (no provider reports per-request cost; amounts are estimates)',
  ],
  ...overrides,
});

const period = (p: string) => ({
  period: p,
  limit_usd: 10,
  committed_usd: 2,
  reserved_usd: 0,
  spent_calculated_usd: 0,
  spent_estimated_usd: 2,
  remaining_usd: 8,
});

export function fakeAiApi(overrides: Partial<AiApi> = {}): AiApi {
  const notImplemented = () => vi.fn().mockRejectedValue(new Error('not mocked'));
  return {
    configured: true,
    getAiStatus: vi.fn().mockResolvedValue(sampleAiStatus()),
    listRecommendations: vi.fn().mockResolvedValue({
      data: { items: [sampleRecommendation()], mode: 'assisted' },
      pagination: { limit: 25, next_cursor: null },
    }),
    getRecommendation: vi.fn().mockResolvedValue(sampleRecommendationDetail()),
    approveRecommendation: vi.fn().mockResolvedValue(sampleRecommendation({ status: 'approved' })),
    rejectRecommendation: vi.fn().mockResolvedValue(sampleRecommendation({ status: 'rejected' })),
    dismissRecommendation: vi.fn().mockResolvedValue(sampleRecommendation({ status: 'rejected' })),
    applyRecommendation: vi.fn().mockResolvedValue(sampleRecommendation({ status: 'executed' })),
    getPolicy: vi.fn().mockResolvedValue(samplePolicy()),
    updatePolicy: vi
      .fn()
      .mockImplementation(async (body: { auto_apply: string[] }) =>
        samplePolicy({ auto_apply: body.auto_apply, version: 1 }),
      ),
    sendCommand: notImplemented(),
    listConversations: vi
      .fn()
      .mockResolvedValue({ data: { items: [] }, pagination: { limit: 25, next_cursor: null } }),
    getConversation: vi.fn().mockResolvedValue(sampleConversation()),
    deleteConversation: vi.fn().mockResolvedValue({ deleted: true }),
    getRun: vi.fn().mockResolvedValue(sampleRun()),
    listRuns: vi
      .fn()
      .mockResolvedValue({ data: { items: [] }, pagination: { limit: 50, next_cursor: null } }),
    getSettings: vi.fn().mockResolvedValue(sampleAiSettings()),
    updateSettings: vi
      .fn()
      .mockImplementation(async (patch: Partial<AiSettings>) =>
        sampleAiSettings({ ...patch, version: 1, effective_enabled: !!patch.enabled }),
      ),
    listProviders: vi.fn().mockResolvedValue({
      items: [
        sampleProvider(),
        sampleProvider({
          provider: 'simulated',
          label: 'Simulated',
          support: 'simulated',
          simulated: true,
          allowed: true,
          credential: {
            provider: 'simulated',
            configured: true,
            auth: 'none',
            detail: 'No credential needed.',
          },
        }),
      ],
    }),
    putCredential: vi
      .fn()
      .mockResolvedValue({ provider: 'openai', configured: true, auth: 'api_key', masked: '********' }),
    deleteCredential: vi.fn().mockResolvedValue({ deleted: true }),
    testProvider: notImplemented(),
    getRoutes: vi.fn().mockResolvedValue({
      classes: {},
      features: {},
      version: 0,
      route_classes: { fast: 'Fast, economical model for short summaries.' },
      catalog_defaults: { fast: { simulated: 'simulated-structured-v1' } },
      default_provider: 'simulated',
      fallback_policy: 'Only the configured chain is tried.',
    }),
    updateRoutes: notImplemented(),
    getBudgets: vi.fn().mockResolvedValue({
      limits: {
        daily_limit_usd: 10,
        monthly_limit_usd: 100,
        per_request_max_usd: 1,
        per_request_max_tokens: 200000,
        warning_thresholds: [50, 80, 100],
        version: 1,
      },
      account: { day: period('2026-12-07'), month: period('2026-12') },
      cost_note: 'All AI amounts are estimates.',
    }),
    updateBudgets: vi.fn().mockResolvedValue({}),
    getUsage: vi.fn().mockResolvedValue(sampleUsage()),
    listKnowledge: vi
      .fn()
      .mockResolvedValue({ data: { items: [] }, pagination: { limit: 50, next_cursor: null } }),
    createKnowledge: vi.fn().mockResolvedValue({}),
    deleteKnowledge: vi.fn().mockResolvedValue({}),
    // Sub-APIs default to the not-configured clients (every call rejects); tests override what they use.
    pm: createAiPmApi(null),
    qa: createAiQaApi(null),
    review: createAiReviewApi(null),
    ...overrides,
  };
}
