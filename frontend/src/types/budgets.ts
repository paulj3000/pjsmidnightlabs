/**
 * Budgets and cost enforcement (v0.5.1). See docs/orchestrator/budgets.md and api-contract.md §C.
 *
 * Money is USD. Provider-reported and estimated amounts are separate fields and must never be merged or
 * presented as exact when they are estimates.
 */

export type CostKind = 'provider_reported' | 'estimated' | 'subscription' | 'unknown';
export type BudgetScope = 'account' | 'project' | 'agent_profile';

interface Versioned {
  version: number;
  updated_at: string | null;
  updated_by: string | null;
}

export interface BudgetSettings extends Versioned {
  daily_limit_usd: number | null;
  monthly_limit_usd: number | null;
  warning_thresholds: number[];
  require_hard_cost_limit: boolean;
  default_job_estimate_usd: number;
  max_job_duration_seconds: number | null;
  max_offline_seconds: number;
}

export interface ProjectBudgetPolicy extends Versioned {
  project_id: string;
  daily_limit_usd: number | null;
  monthly_limit_usd: number | null;
  require_hard_cost_limit: boolean;
  cost_limit_exception: boolean;
  cost_limit_exception_reason: string | null;
  max_job_duration_seconds: number | null;
}

export interface AgentBudgetLimits extends Versioned {
  agent_profile_id: string;
  daily_limit_usd: number | null;
  monthly_limit_usd: number | null;
}

export type Patch<T> = Partial<Omit<T, 'version' | 'updated_at' | 'updated_by'>> & {
  expected_version?: number;
};

export interface BudgetBucket {
  period_kind: 'day' | 'month';
  period: string;
  limit_usd: number | null;
  /** Open reservations + settled spend (reported and estimated): what limits are checked against. */
  committed_usd: number;
  provider_reported_usd: number;
  estimated_usd: number;
  reserved_usd: number;
  remaining_usd: number | null;
  percent_used: number | null;
  exhausted: boolean;
  includes_estimates: boolean;
  jobs: { reserved: number; settled: number; released: number; subscription: number; unknown: number };
  tokens_reported: number;
}

export interface ScopeUsage {
  day: BudgetBucket;
  month: BudgetBucket;
}

export interface ProviderCostCapability {
  provider: string;
  cost_kind: CostKind;
  cost_kind_label: string;
  reports_cost: 'when_present' | 'never' | 'configured' | 'synthetic' | string;
  reports_tokens: boolean;
  hard_cost_limit: boolean;
  simulated: boolean;
  note: string;
}

export interface BudgetStatus {
  timezone: 'UTC';
  day: string;
  month: string;
  day_resets_at: string;
  month_resets_at: string;
  account: ScopeUsage & { settings: BudgetSettings };
  projects: Array<ScopeUsage & { project_id: string; policy: ProjectBudgetPolicy }>;
  agent_profiles: Array<ScopeUsage & { agent_profile_id: string; limits: AgentBudgetLimits }>;
  providers: ProviderCostCapability[];
  cost_kinds: Array<{ cost_kind: CostKind; label: string }>;
}

export interface BudgetEvent {
  event_id: string;
  type: string;
  at: string;
  job_id?: string;
  project_id?: string;
  scope?: BudgetScope;
  owner_id?: string;
  period?: string;
  threshold?: number;
  cost_kind?: string;
  provider_reported_usd?: number;
  estimated_usd?: number;
  committed_usd?: number;
  limit_usd?: number;
  reason?: string;
  message?: string;
}

export interface AssignmentLimits {
  max_duration_seconds: number;
  max_offline_seconds: number;
  max_output_bytes: number;
  max_tokens: number | null;
  max_cost_usd: number | null;
  cost_enforcement: CostKind;
  budget_reservation_id: string | null;
}

export interface BudgetReservation {
  reservation_id: string;
  attempt: number;
  status: 'active' | 'settled' | 'released';
  cost_kind: CostKind;
  reserved_estimate_usd: number | null;
  counted_usd: number | null;
  provider_reported_usd: number | null;
  estimated_usd: number | null;
  settled_kind: CostKind | 'released' | null;
  reserved_at: string | null;
  settled_at: string | null;
  running_usage: Record<string, unknown> | null;
  final_usage: Record<string, unknown> | null;
  policy_exception: boolean;
  policy_exception_reason: string | null;
  overshoot: boolean;
}

export interface JobBudget {
  job_id: string;
  provider: string;
  simulated: boolean;
  cost_kind: CostKind;
  cost_kind_label: string;
  hard_cost_enforcement: boolean;
  provider_note: string | null;
  limits: AssignmentLimits;
  policy: {
    hard_limit_required: boolean;
    satisfied: boolean;
    problems: string[];
    policy_exception: boolean;
    policy_exception_reason: string | null;
  };
  reservations: BudgetReservation[];
  status_reasons: string[];
}
