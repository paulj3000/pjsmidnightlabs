/**
 * v0.6 AI API shapes used by the AI pages: Recommendation Center, operating-mode policy, Command Center and
 * conversations (PML03), plus the engine's settings, providers, credentials, routing, budgets, usage, runs and
 * knowledge documents. All text fields are untrusted: the UI renders them as plain text only.
 */

export type AiMode = 'advisory' | 'assisted' | 'policy';

export type RecommendationStatus =
  | 'draft'
  | 'proposed'
  | 'awaiting_approval'
  | 'approved'
  | 'rejected'
  | 'executing'
  | 'executed'
  | 'failed'
  | 'expired'
  | 'superseded';

export type RecommendationKind =
  | 'task'
  | 'requirement'
  | 'priority_change'
  | 'agent_assignment'
  | 'execution_job'
  | 'qa_plan'
  | 'defect'
  | 'regression_tests'
  | 'external_sync'
  | 'project_status'
  | 'cancellation'
  | 'report';

export type Impact = 'low' | 'medium' | 'high' | 'irreversible';

/** How the UI labels an item (spec section 49). Never implies that something ran when it did not. */
export type AiOperation =
  | 'read_only_analysis'
  | 'draft_recommendation'
  | 'awaiting_approval'
  | 'authorized_platform_change'
  | 'authorized_execution_job'
  | string;

export interface RecommendationTarget {
  type: string;
  id: string;
  version?: number | null;
  label?: string | null;
}

export interface RecommendationHistoryEntry {
  at: string;
  actor: string;
  to: string;
  event: string;
  note?: string | null;
}

export interface RecommendationCapabilities {
  mode: AiMode;
  can_approve: boolean;
  can_apply: boolean;
  reason?: string | null;
  auto_apply_rule?: string | null;
}

export interface Recommendation {
  recommendation_id: string;
  kind: RecommendationKind;
  title: string;
  summary: string;
  action: { type: string; params?: Record<string, unknown> };
  targets: RecommendationTarget[];
  evidence: { ref: string; note?: string | null }[];
  risks: string[];
  costs: Record<string, unknown> | null;
  expected_outcome: string | null;
  impact: Impact;
  declared_impact?: Impact | null;
  requires_confirmation: boolean;
  informational?: boolean;
  project_id: string | null;
  source_run_id: string | null;
  feature: string | null;
  status: RecommendationStatus;
  expires_at: string | null;
  approval_hash: string;
  approval?: {
    approved_by: string;
    approved_at: string;
    note?: string | null;
    policy_rule?: string | null;
    invalidated?: boolean;
  } | null;
  result?: { created?: { type: string; id: string; key?: string | null; status?: string | null }[] } & Record<
    string,
    unknown
  >;
  error?: { code: string; message: string } | null;
  superseded_by?: string | null;
  history: RecommendationHistoryEntry[];
  simulated: boolean;
  label?: 'Simulated' | null;
  created_at: string;
  updated_at?: string;
  version?: number;
  operation?: AiOperation;
  capabilities?: RecommendationCapabilities;
}

export interface RecommendationPreview {
  what_changes: string[];
  affected_resources: {
    type: string;
    id: string;
    label?: string | null;
    version_at_proposal?: number | null;
    current_version?: number | null;
    changed_since_proposal: boolean;
  }[];
  evidence: { ref: string; note?: string | null }[];
  required_permissions: string[];
  potential_cost: { estimate: Record<string, unknown> | null; note: string };
  risks: string[];
  expected_outcome: string | null;
  executor: { supported: boolean; reason?: string | null; label?: string | null };
  requires_confirmation: boolean;
  confirmation_phrase: string | null;
  capabilities: RecommendationCapabilities;
  operation: AiOperation;
}

export type RecommendationDetail = Recommendation & { preview: RecommendationPreview };

export interface RecommendationList {
  items: Recommendation[];
  mode: AiMode;
}

export interface AiPolicy {
  auto_apply: string[];
  available_rules: { rule: string; description: string }[];
  version: number;
  updated_at: string | null;
  updated_by: string | null;
  note: string;
  mode: AiMode;
}

// ---------------------------------------------------------------- engine (runs, settings, providers, usage)

export interface AiUsageTokens {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  reported?: boolean;
}

export interface AiRun {
  run_id: string;
  feature: string;
  project_id: string | null;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'refused' | 'cancelled' | string;
  trigger?: string;
  simulated: boolean;
  label?: 'Simulated';
  provider: string | null;
  model: string | null;
  usage?: AiUsageTokens | null;
  cost?: { amount_usd: number | null; kind: string; label?: string } | null;
  links?: { recommendation_ids?: string[] } | null;
  output?: unknown;
  error?: { code: string; message: string } | null;
  created_at: string;
  finished_at?: string | null;
}

export interface CommandResponse {
  conversation_id: string;
  classification: { intent: string; label: string; feature: string | null; operation: AiOperation };
  run: AiRun | null;
  error: { code: string; message: string } | null;
  reply: ConversationMessage;
  executes_actions: false;
}

export interface ConversationMessage {
  message_id: string;
  role: 'user' | 'assistant';
  text: string;
  intent?: string | null;
  intent_label?: string | null;
  feature?: string | null;
  run_id?: string | null;
  refusal?: string | null;
  suggestions?: string[] | null;
  project_id?: string | null;
  created_at: string;
}

export interface Conversation {
  conversation_id: string;
  title: string;
  scope: string;
  project_id: string | null;
  message_count: number;
  created_at: string;
  updated_at: string;
  messages?: ConversationMessage[];
}

export interface AiSettings {
  enabled: boolean;
  mode: AiMode;
  allowed_providers: string[];
  default_provider: string | null;
  fallback_providers: string[];
  data_handling: Record<string, { acknowledged_at: string; acknowledged_by: string }>;
  prompt_retention_days: number;
  run_retention_days: number;
  max_concurrent_runs: number;
  scheduled_enabled: boolean;
  version: number;
  platform_enabled?: boolean;
  effective_enabled?: boolean;
  mode_note?: string;
}

export interface AiCredentialStatus {
  provider: string;
  configured: boolean;
  auth: string;
  masked?: string | null;
  detail?: string;
  updated_at?: string | null;
}

export interface AiProvider {
  provider: string;
  label: string;
  support: string;
  verified_against_service: boolean;
  simulated: boolean;
  allowed: boolean;
  data_handling: string;
  data_handling_acknowledged: boolean;
  credential: AiCredentialStatus;
  default_models: Record<string, string>;
}

export interface AiRouteEntry {
  provider: string;
  model: string;
}

export interface AiRoutes {
  classes: Record<string, AiRouteEntry[]>;
  features: Record<string, string>;
  version: number;
  route_classes: Record<string, string>;
  catalog_defaults: Record<string, Record<string, string>>;
  default_provider: string | null;
  fallback_policy: string;
}

export interface AiBudgetPeriod {
  period: string;
  limit_usd: number | null;
  committed_usd: number;
  reserved_usd: number;
  spent_estimated_usd: number;
  remaining_usd: number | null;
}

export interface AiBudgets {
  limits: {
    daily_limit_usd: number | null;
    monthly_limit_usd: number | null;
    per_request_max_usd: number | null;
    per_request_max_tokens: number;
    warning_thresholds: number[];
    version: number;
  };
  account: { day: AiBudgetPeriod; month: AiBudgetPeriod };
  cost_note?: string;
}

export interface AiUsageTotal {
  calls: number;
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  simulated?: number;
}

export interface AiUsageRecord {
  run_id: string;
  feature: string;
  project_id: string | null;
  provider: string;
  model: string;
  simulated: boolean;
  cost_usd: number;
  cost_kind: string;
  cost_label?: string;
  latency_ms?: number | null;
  recorded_at: string;
}

export interface AiUsage {
  items: AiUsageRecord[];
  totals: Record<'provider' | 'model' | 'feature' | 'project', Record<string, AiUsageTotal>>;
  days: number;
  complete: boolean;
  unavailable_metrics: string[];
}

export interface KnowledgeDoc {
  doc_id: string;
  title: string;
  kind: string;
  status: string;
  version: number;
  size: number;
  updated_at: string;
  untrusted?: boolean;
  content?: string;
}
