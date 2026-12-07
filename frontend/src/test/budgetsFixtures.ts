import type { BudgetsApi } from '../services/budgetsApi';
import type {
  AgentBudgetLimits,
  BudgetBucket,
  BudgetSettings,
  BudgetStatus,
  JobBudget,
  ProjectBudgetPolicy,
} from '../types/budgets';

/** Every method rejects unless overridden; the job page's budget panel gets an empty default. */
export function fakeBudgetsApi(overrides: Partial<BudgetsApi> = {}): BudgetsApi {
  const handler: ProxyHandler<Partial<BudgetsApi>> = {
    get(target, prop: string) {
      if (prop in target) return target[prop as keyof BudgetsApi];
      const fn = vi.fn().mockRejectedValue(new Error(`budgets.${prop} not mocked`));
      (target as Record<string, unknown>)[prop] = fn;
      return fn;
    },
  };
  return new Proxy({ ...overrides }, handler) as BudgetsApi;
}

export const sampleBudgetSettings = (overrides: Partial<BudgetSettings> = {}): BudgetSettings => ({
  daily_limit_usd: 10,
  monthly_limit_usd: 100,
  warning_thresholds: [50, 80, 100],
  require_hard_cost_limit: false,
  default_job_estimate_usd: 1,
  max_job_duration_seconds: null,
  max_offline_seconds: 300,
  version: 1,
  updated_at: null,
  updated_by: null,
  ...overrides,
});

export const sampleBucket = (overrides: Partial<BudgetBucket> = {}): BudgetBucket => ({
  period_kind: 'day',
  period: '2026-12-07',
  limit_usd: 10,
  committed_usd: 8.5,
  provider_reported_usd: 4.25,
  estimated_usd: 2.25,
  reserved_usd: 2,
  remaining_usd: 1.5,
  percent_used: 85,
  exhausted: false,
  includes_estimates: true,
  jobs: { reserved: 3, settled: 2, released: 0, subscription: 0, unknown: 0 },
  tokens_reported: 1200,
  ...overrides,
});

export const sampleProjectBudgetPolicy = (
  overrides: Partial<ProjectBudgetPolicy> = {},
): ProjectBudgetPolicy => ({
  project_id: 'prj_01',
  daily_limit_usd: null,
  monthly_limit_usd: null,
  require_hard_cost_limit: false,
  cost_limit_exception: false,
  cost_limit_exception_reason: null,
  max_job_duration_seconds: null,
  version: 1,
  updated_at: null,
  updated_by: null,
  ...overrides,
});

export const sampleAgentBudgetLimits = (overrides: Partial<AgentBudgetLimits> = {}): AgentBudgetLimits => ({
  agent_profile_id: 'agp_01',
  daily_limit_usd: null,
  monthly_limit_usd: null,
  version: 1,
  updated_at: null,
  updated_by: null,
  ...overrides,
});

export const sampleBudgetStatus = (overrides: Partial<BudgetStatus> = {}): BudgetStatus => ({
  timezone: 'UTC',
  day: '2026-12-07',
  month: '2026-12',
  day_resets_at: '2026-12-08T00:00:00.000Z',
  month_resets_at: '2027-01-01T00:00:00.000Z',
  account: {
    settings: sampleBudgetSettings(),
    day: sampleBucket(),
    month: sampleBucket({ period_kind: 'month', period: '2026-12', limit_usd: 100, percent_used: 8.5 }),
  },
  projects: [],
  agent_profiles: [],
  providers: [
    {
      provider: 'claude_code',
      cost_kind: 'provider_reported',
      cost_kind_label: 'Provider reported',
      reports_cost: 'when_present',
      reports_tokens: true,
      hard_cost_limit: true,
      simulated: false,
      note: 'Cost is reported in the final result when present.',
    },
    {
      provider: 'copilot_cli',
      cost_kind: 'subscription',
      cost_kind_label: 'Subscription (no per-job cost)',
      reports_cost: 'never',
      reports_tokens: false,
      hard_cost_limit: false,
      simulated: false,
      note: 'Billed through a subscription.',
    },
  ],
  cost_kinds: [
    { cost_kind: 'provider_reported', label: 'Provider reported' },
    { cost_kind: 'estimated', label: 'Estimated' },
    { cost_kind: 'subscription', label: 'Subscription (no per-job cost)' },
    { cost_kind: 'unknown', label: 'Unknown' },
  ],
  ...overrides,
});

export const sampleJobBudget = (overrides: Partial<JobBudget> = {}): JobBudget => ({
  job_id: 'job_01',
  provider: 'simulated',
  simulated: true,
  cost_kind: 'provider_reported',
  cost_kind_label: 'Provider reported',
  hard_cost_enforcement: true,
  provider_note: 'Synthetic numbers reported by the simulated provider.',
  limits: {
    max_duration_seconds: 3600,
    max_offline_seconds: 300,
    max_output_bytes: 1048576,
    max_tokens: null,
    max_cost_usd: 2.5,
    cost_enforcement: 'provider_reported',
    budget_reservation_id: 'bres_01_0001',
  },
  policy: {
    hard_limit_required: false,
    satisfied: true,
    problems: [],
    policy_exception: false,
    policy_exception_reason: null,
  },
  reservations: [],
  status_reasons: [],
  ...overrides,
});
