/** Provider capability facts reported by the Orchestrator host (v0.5.1, additive; every field optional). */
export type ProviderAuthStatus = 'authenticated' | 'unauthenticated' | 'unknown';
export type CostEnforcement = 'provider_reported' | 'estimated' | 'subscription' | 'unknown';
export type UsageReporting = 'tokens_and_cost' | 'tokens' | 'none' | 'unknown';

export interface ProviderCapabilities {
  installed?: boolean;
  enabled?: boolean;
  verified?: boolean;
  version?: string;
  auth_status?: ProviderAuthStatus;
  execution_available?: boolean;
  cost_enforcement?: CostEnforcement;
  usage_reporting?: UsageReporting;
  live_usage?: boolean;
  cancellation?: 'process_group' | 'none';
  resource_isolation?: 'provider_sandbox' | 'none';
  /** v0.6 (OpenCode): version compatibility and lockdown facts. */
  compatible?: boolean;
  runtime_flavor?: string;
  lockdown?: string;
  budget_enforcement?: string;
  cost_source?: string;
  native_budget?: boolean;
  unsupported_controls?: string[];
}

export const COST_ENFORCEMENT_LABELS: Record<CostEnforcement, string> = {
  provider_reported: 'Cost reported by the provider (estimate)',
  estimated: 'Cost estimated',
  subscription: 'Subscription (no per-job cost)',
  unknown: 'Cost unknown',
};

export const USAGE_REPORTING_LABELS: Record<UsageReporting, string> = {
  tokens_and_cost: 'Reports tokens and cost',
  tokens: 'Reports tokens',
  none: 'No usage reporting',
  unknown: 'Usage reporting unknown',
};
