/**
 * Remote Orchestrator (v0.5) types. Mirrors docs/orchestrator/api-contract.md and backend/execution/common.py.
 * Credentials (host keys, enrollment tokens) appear only in the one-time creation responses.
 */

import type { ProviderCapabilities } from './providerCapabilities';

export type HostStatus = 'online' | 'delayed' | 'offline' | 'busy' | 'maintenance' | 'disabled' | 'unknown';
export type OperationMode = 'monitoring' | 'managed' | 'hybrid';
/** Stored id of the coding agent runtime (``provider`` in the API, kept for backward compatibility). */
export type ProviderId = 'claude_code' | 'codex' | 'copilot_cli' | 'opencode' | 'custom' | 'simulated';
/** Public name of the coding agent runtime (v0.6); ``copilot_cli`` is reported as ``copilot``. */
export type RuntimeId = 'claude_code' | 'codex' | 'copilot' | 'opencode' | 'custom' | 'simulated';
/** The AI model provider, separate from the runtime and from the model (v0.6). */
export const MODEL_PROVIDERS = [
  'anthropic',
  'openai',
  'google',
  'bedrock',
  'openrouter',
  'ollama',
  'other',
] as const;
export type ModelProvider = (typeof MODEL_PROVIDERS)[number];

export const AGENT_ROLES = [
  'software_developer',
  'backend_developer',
  'frontend_developer',
  'full_stack_developer',
  'game_developer',
  'infrastructure_engineer',
  'database_engineer',
  'qa_engineer',
  'security_engineer',
  'code_reviewer',
  'integration_engineer',
  'documentation_engineer',
  'release_engineer',
  'project_coordinator',
  'general_purpose',
] as const;
export type AgentRole = (typeof AGENT_ROLES)[number];

export const COMMAND_TEMPLATES: Record<ProviderId, string[]> = {
  claude_code: ['claude_code_print'],
  codex: ['codex_exec'],
  copilot_cli: ['copilot_prompt'],
  opencode: ['opencode_run'],
  custom: ['custom_local'],
  simulated: ['simulated_success', 'simulated_failure', 'simulated_slow', 'simulated_crash'],
};

export const JOB_STATUSES = [
  'draft',
  'awaiting_approval',
  'queued',
  'scheduled',
  'claimed',
  'starting',
  'running',
  'cancelling',
  'cancelled',
  'completed',
  'failed',
  'timed_out',
  'interrupted',
  'recovery_required',
  'expired',
] as const;
export type JobStatus = (typeof JOB_STATUSES)[number];

export interface ExecutionSettings {
  remote_execution_enabled: boolean;
  automatic_dispatch_enabled: boolean;
  emergency_stop: boolean;
  emergency_stop_reason?: string | null;
  require_approval: boolean;
  reapprove_on_prompt_change: boolean;
  heartbeat_interval_seconds: number;
  delayed_after_seconds: number;
  offline_after_seconds: number;
  lease_seconds: number;
  max_attempts: number;
  cpu_warning_percent: number;
  memory_warning_percent: number;
  disk_warning_percent: number;
  log_retention_days: number;
  version: number;
  updated_at?: string | null;
  updated_by?: string | null;
}

export interface ProjectExecutionPolicy {
  project_id: string;
  execution_enabled: boolean;
  kill_switch: boolean;
  automatic_dispatch_enabled: boolean;
  allowed_repositories: string[];
  allowed_providers: ProviderId[];
  require_approval: boolean;
  version: number;
}

export interface ProviderStatus {
  provider: ProviderId;
  available: boolean;
  version?: string | null;
  authenticated?: boolean | null;
  /** v0.5.1 hosts: capability facts (absent for older hosts). */
  capabilities?: ProviderCapabilities | null;
}

export interface Host {
  host_id: string;
  display_name: string;
  hostname: string;
  os: string;
  os_version?: string | null;
  architecture?: string | null;
  cpu_count?: number | null;
  memory_mb?: number | null;
  disk_total_mb?: number | null;
  disk_free_mb?: number | null;
  orchestrator_version?: string | null;
  version_compatible: boolean;
  registered_at: string;
  last_heartbeat_at?: string | null;
  status: HostStatus;
  enabled: boolean;
  execution_enabled: boolean;
  local_execution_enabled: boolean;
  maintenance: boolean;
  operation_mode: OperationMode;
  max_concurrent: number;
  running_jobs: number;
  available_slots: number;
  queued_jobs: number;
  providers: ProviderStatus[];
  supported_project_ids: string[];
  tags: string[];
  utilization?: {
    cpu_percent?: number | null;
    memory_percent?: number | null;
    disk_percent?: number | null;
  } | null;
  warnings: string[];
  recent_errors: Array<{ at: string; message: string }>;
  conflicts: Array<{ kind: string; description: string }>;
  /** v0.5.1: how each local resource limit is enforced on the host (absent/empty for older hosts). */
  resource_enforcement?: Partial<Record<ResourceLimit, LimitEnforcement>> | null;
  isolation?: HostIsolation | null;
  version: number;
}

export type ResourceLimit =
  | 'max_concurrent_jobs'
  | 'cpu'
  | 'memory'
  | 'process_count'
  | 'min_disk_free'
  | 'max_duration'
  | 'max_log_bytes'
  | 'max_artifact_bytes';
export type LimitEnforcement = 'enforced' | 'unsupported' | 'unavailable' | 'not_configured';
export type HostIsolation = 'systemd_scope' | 'rlimit' | 'none';

export interface EnrollmentToken {
  token_id: string;
  name?: string | null;
  expires_at: string;
  used_at?: string | null;
  project_ids: string[];
  created_at: string;
  created_by?: string | null;
}

export interface EnrollmentTokenCreated extends EnrollmentToken {
  /** Shown once. */
  token: string;
  install_command: string;
}

export interface HeartbeatSample {
  at: string;
  cpu_percent?: number | null;
  memory_percent?: number | null;
  disk_percent?: number | null;
  running_jobs: number;
}

export interface HostAuditEntry {
  at: string;
  action: string;
  actor: string;
  details?: Record<string, unknown> | null;
}

export interface WorktreeReport {
  worktree_id: string;
  repository_ref: string;
  branch?: string | null;
  head_sha?: string | null;
  dirty: boolean;
  stale: boolean;
  job_id?: string | null;
  owner: 'orchestrator' | 'owner';
  reported_at: string;
}

export interface InfrastructureOverview {
  hosts: {
    total: number;
    online: number;
    delayed: number;
    offline: number;
    maintenance: number;
    disabled: number;
  };
  slots: { total: number; available: number };
  running_agents: number;
  jobs: { queued: number; running: number; failed_recent: number; recovery_required: number };
  utilization: Array<{
    host_id: string;
    display_name: string;
    cpu_percent?: number | null;
    memory_percent?: number | null;
    disk_percent?: number | null;
  }>;
  versions: Array<{ version: string; hosts: number; compatible: boolean }>;
  warnings: Array<{ host_id?: string | null; message: string }>;
  remote_execution_enabled: boolean;
  emergency_stop: boolean;
}

export interface AgentProfile {
  agent_profile_id: string;
  name: string;
  description?: string | null;
  project_ids: string[];
  host_id?: string | null;
  provider: ProviderId;
  /** v0.6: derived from ``provider``; also accepted as input. */
  runtime?: RuntimeId;
  execution_profile_id?: string | null;
  model?: string | null;
  /** v0.6: the AI model provider; derived from the runtime/model when not configured. */
  model_provider?: ModelProvider | null;
  model_provider_source?: 'configured' | 'derived';
  role: AgentRole;
  capabilities: string[];
  languages: string[];
  repositories: string[];
  max_duration_seconds: number;
  max_concurrent: number;
  max_cost_usd?: number | null;
  branch_strategy: 'task_branch' | 'existing_branch' | 'no_branch';
  env_refs: string[];
  approval_policy: 'always' | 'policy';
  reporting_agent_id?: string | null;
  enabled: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export type AgentProfileInput = Partial<
  Omit<
    AgentProfile,
    'agent_profile_id' | 'version' | 'created_at' | 'updated_at' | 'runtime' | 'model_provider_source'
  >
> & { expected_version?: number };

export interface ExecutionProfile {
  execution_profile_id: string;
  name: string;
  provider: ProviderId;
  runtime?: RuntimeId;
  command_template: string;
  parameters: {
    model?: string;
    max_turns?: number;
    sandbox?: 'read-only' | 'workspace-write';
    allowed_tools?: string[];
    /** opencode_run (v0.6). */
    agent?: 'build' | 'plan';
    shell_commands?: string[];
    web_fetch?: boolean;
    web_search?: boolean;
    edit?: boolean;
  };
  env_allowlist: string[];
  max_duration_seconds: number;
  max_output_bytes: number;
  acknowledge_unverified?: boolean;
  /** v0.5.1 budgets (docs/orchestrator/budgets.md). */
  max_cost_usd?: number | null;
  max_tokens?: number | null;
  cost_kind?: 'provider_reported' | 'estimated' | 'subscription' | 'unknown' | null;
  version: number;
}

export type ExecutionProfileInput = Partial<
  Omit<ExecutionProfile, 'execution_profile_id' | 'version' | 'runtime'>
> & {
  expected_version?: number;
};

export interface PromptTemplate {
  template_id: string;
  name: string;
  kind: string;
  body: string;
  builtin: boolean;
  version: number;
  updated_at: string;
}

export interface RenderedPrompt {
  prompt: string;
  variables: Record<string, string>;
  missing: string[];
}

export interface JobResult {
  outcome: string;
  exit_code?: number | null;
  summary?: string | null;
  commits: Array<{ repository: string; sha: string }>;
  pull_requests: Array<{ repository: string; number: number }>;
  branch?: string | null;
  usage?: {
    provider_reported?: Record<string, number> | null;
    estimated?: Record<string, number> | null;
  } | null;
}

export interface ExecutionJob {
  job_id: string;
  project_id: string;
  task_id: string;
  task_key?: string | null;
  agent_profile_id: string;
  host_id?: string | null;
  provider: ProviderId;
  /** v0.6 additive fields. */
  runtime?: RuntimeId;
  model?: string | null;
  model_provider?: ModelProvider | null;
  execution_profile_id?: string | null;
  repository: string;
  base_branch?: string | null;
  target_branch?: string | null;
  working_directory_ref?: string | null;
  prompt: string;
  prompt_hash: string;
  acceptance_criteria: string[];
  limits: { max_duration_seconds: number; max_output_bytes: number; max_cost_usd?: number | null };
  priority: string;
  scheduled_at?: string | null;
  status: JobStatus;
  attempt: number;
  lease_expires_at?: string | null;
  created_at: string;
  submitted_at?: string | null;
  approved_at?: string | null;
  approved_by?: string | null;
  claimed_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  result?: JobResult | null;
  error?: { code: string; message: string } | null;
  cancel_requested: boolean;
  version: number;
}

export interface JobsOverview {
  counts: Partial<Record<JobStatus, number>>;
  recent: ExecutionJob[];
}

export interface DispatchCandidate {
  host_id: string;
  display_name: string;
  eligible: boolean;
  reasons: string[];
}

export interface JobHistory {
  history: Array<{ at: string; from?: string | null; to: string; actor: string; reason?: string | null }>;
  approvals: Array<{ at: string; by: string; decision: 'approved' | 'rejected'; prompt_hash: string }>;
  attempts: Array<{
    attempt: number;
    host_id?: string | null;
    claimed_at?: string | null;
    started_at?: string | null;
    finished_at?: string | null;
    outcome?: string | null;
  }>;
}

export interface JobEvent {
  attempt: number;
  seq: number;
  at: string;
  stream: 'stdout' | 'stderr' | 'event';
  level: 'debug' | 'info' | 'warning' | 'error';
  message: string;
  stage?: string | null;
  data?: Record<string, unknown> | null;
}

export interface JobEventPage {
  items: JobEvent[];
  after?: string | null;
  complete: boolean;
}

export interface WorkflowRule {
  rule_id: string;
  name: string;
  project_id?: string | null;
  trigger: string;
  action: string;
  parameters: Record<string, unknown>;
  mode: 'recommend' | 'automatic';
  enabled: boolean;
  version: number;
  created_at: string;
  description?: string | null;
  conditions?: Record<string, string>;
  execution_count?: number;
  last_triggered_at?: string | null;
}

/** GET /v1/rules/catalogue (backend/rules/catalogue.py ``describe``). */
export interface RuleCatalogueParameter {
  type: 'choice' | 'text';
  values?: string[];
  max?: number;
  required?: boolean;
  default?: string;
}

export interface RuleCatalogue {
  triggers: Array<{ trigger: string; label: string; conditions: string[] }>;
  actions: Array<{
    action: string;
    label: string;
    automatic_allowed: boolean;
    triggers: string[];
    parameters: Record<string, RuleCatalogueParameter>;
  }>;
  modes: Array<'recommend' | 'automatic'>;
}

export type RuleExecutionState = 'pending' | 'processing' | 'completed' | 'failed' | 'dead_letter';

export interface RuleExecution {
  execution_id: string;
  rule_id: string;
  event_id: string;
  at: string;
  /** Set once an attempt finished; absent while pending/processing. */
  outcome?: 'recommended' | 'applied' | 'skipped' | 'failed' | null;
  /** v0.5.1 durable execution state (records from before v0.5.1 read as ``completed``). */
  state?: RuleExecutionState;
  attempts?: number;
  max_attempts?: number;
  retry_count?: number;
  retryable?: boolean;
  next_attempt_at?: string | null;
  last_error?: string | null;
  dead_letter_reason?: 'max_attempts' | 'permanent_error' | null;
  rule_name?: string | null;
  event_title?: string | null;
  details?: string | null;
  event_type?: string | null;
  trigger?: string | null;
  action?: string | null;
  recommendation_id?: string | null;
  result?: Record<string, unknown> | null;
}

export interface Recommendation {
  recommendation_id: string;
  rule_id?: string | null;
  project_id?: string | null;
  kind: string;
  title: string;
  description?: string | null;
  target?: { type: string; id: string; project_id?: string | null } | null;
  status: 'pending' | 'applied' | 'dismissed';
  created_at: string;
  rule_name?: string | null;
  trigger?: string | null;
  event_id?: string | null;
  parameters?: Record<string, unknown>;
  /** In-app path to act on the recommendation (e.g. the integration actions page). */
  link?: string | null;
  applying?: boolean;
  resolved_at?: string | null;
  resolved_by?: string | null;
  result?: Record<string, unknown> | null;
  version?: number;
}

export interface NotificationPreferences {
  muted_types: string[];
  min_severity: 'info' | 'warning' | 'critical';
  email: boolean;
}

export interface CommandCenter {
  project_id: string;
  requirements: { total: number; verified: number; in_progress: number };
  tasks: {
    backlog: number;
    active: number;
    blocked: number;
    ready_for_qa: number;
    items: Array<Record<string, unknown>>;
  };
  agents: AgentProfile[];
  hosts: Array<Pick<Host, 'host_id' | 'display_name' | 'status'>>;
  jobs: ExecutionJob[];
  repositories: Array<{
    repository: string;
    branches: number;
    open_pull_requests: number;
    latest_build?: string | null;
  }>;
  qa: { pass_rate?: number | null; open_defects: number; regression_recommendations: number };
  milestones: Array<Record<string, unknown>>;
  readiness?: { status: string; release_candidate_id: string } | null;
  activity: Array<Record<string, unknown>>;
  attention: Array<{ severity: string; message: string; link?: string | null }>;
}
