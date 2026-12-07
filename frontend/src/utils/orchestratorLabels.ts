/**
 * Human-readable labels and badge tones for Remote Orchestrator (v0.5) enums. Shared by the
 * infrastructure, agent-profile and orchestrator/job pages; kept free of components so any module can import it.
 */
import type {
  AgentRole,
  HostStatus,
  JobStatus,
  ModelProvider,
  OperationMode,
  ProviderId,
} from '../types/orchestrator';

export type OrchestratorTone = 'good' | 'info' | 'warn' | 'bad' | 'neutral';

export const JOB_STATUS_LABELS: Record<JobStatus, string> = {
  draft: 'Draft',
  awaiting_approval: 'Awaiting approval',
  queued: 'Queued',
  scheduled: 'Scheduled',
  claimed: 'Claimed',
  starting: 'Starting',
  running: 'Running',
  cancelling: 'Cancelling',
  cancelled: 'Cancelled',
  completed: 'Completed',
  failed: 'Failed',
  timed_out: 'Timed out',
  interrupted: 'Interrupted',
  recovery_required: 'Recovery required',
  expired: 'Expired',
};

export const JOB_STATUS_TONES: Record<JobStatus, OrchestratorTone> = {
  draft: 'neutral',
  awaiting_approval: 'warn',
  queued: 'neutral',
  scheduled: 'neutral',
  claimed: 'info',
  starting: 'info',
  running: 'info',
  cancelling: 'warn',
  cancelled: 'neutral',
  completed: 'good',
  failed: 'bad',
  timed_out: 'bad',
  interrupted: 'warn',
  recovery_required: 'bad',
  expired: 'neutral',
};

export const HOST_STATUS_LABELS: Record<HostStatus, string> = {
  online: 'Online',
  delayed: 'Delayed',
  offline: 'Offline',
  busy: 'Busy',
  maintenance: 'Maintenance',
  disabled: 'Disabled',
  unknown: 'Unknown',
};

export const HOST_STATUS_TONES: Record<HostStatus, OrchestratorTone> = {
  online: 'good',
  delayed: 'warn',
  offline: 'bad',
  busy: 'info',
  maintenance: 'warn',
  disabled: 'neutral',
  unknown: 'neutral',
};

export const PROVIDER_LABELS: Record<ProviderId, string> = {
  claude_code: 'Claude Code',
  codex: 'Codex CLI',
  copilot_cli: 'GitHub Copilot CLI (unverified)',
  opencode: 'OpenCode',
  custom: 'Custom local',
  simulated: 'Simulated (testing only)',
};
export const PROVIDERS = Object.keys(PROVIDER_LABELS) as ProviderId[];

export const COMMAND_TEMPLATE_LABELS: Record<string, string> = {
  claude_code_print: 'Claude Code — non-interactive print',
  codex_exec: 'Codex — exec',
  copilot_prompt: 'Copilot CLI — prompt',
  opencode_run: 'OpenCode — run (locked down)',
  custom_local: 'Custom local (configured on the host)',
  simulated_success: 'Simulated — success',
  simulated_failure: 'Simulated — failure',
  simulated_slow: 'Simulated — slow',
  simulated_crash: 'Simulated — crash',
};

export const ROLE_LABELS: Record<AgentRole, string> = {
  software_developer: 'Software developer',
  backend_developer: 'Backend developer',
  frontend_developer: 'Frontend developer',
  full_stack_developer: 'Full-stack developer',
  game_developer: 'Game developer',
  infrastructure_engineer: 'Infrastructure engineer',
  database_engineer: 'Database engineer',
  qa_engineer: 'QA engineer',
  security_engineer: 'Security engineer',
  code_reviewer: 'Code reviewer',
  integration_engineer: 'Integration engineer',
  documentation_engineer: 'Documentation engineer',
  release_engineer: 'Release engineer',
  project_coordinator: 'Project coordinator',
  general_purpose: 'General purpose',
};

export const OPERATION_MODE_LABELS: Record<OperationMode, string> = {
  monitoring: 'Monitoring only',
  managed: 'Managed',
  hybrid: 'Hybrid',
};

export const BRANCH_STRATEGY_LABELS: Record<'task_branch' | 'existing_branch' | 'no_branch', string> = {
  task_branch: 'New branch per task',
  existing_branch: 'Existing branch',
  no_branch: 'No branch (read-only work)',
};

export const APPROVAL_POLICY_LABELS: Record<'always' | 'policy', string> = {
  always: 'Always require approval',
  policy: 'Follow project policy',
};

/** Phrase the user must type to enable remote execution anywhere (account, project, host). */
export const ENABLE_EXECUTION_PHRASE = 'ENABLE REMOTE EXECUTION';

const label = <K extends string>(map: Record<K, string>, value: string | null | undefined): string =>
  value ? (map[value as K] ?? value) : '—';

export const jobStatusLabel = (status: string | null | undefined) => label(JOB_STATUS_LABELS, status);
export const hostStatusLabel = (status: string | null | undefined) => label(HOST_STATUS_LABELS, status);
export const MODEL_PROVIDER_LABELS: Record<ModelProvider, string> = {
  anthropic: 'Anthropic',
  openai: 'OpenAI',
  google: 'Google',
  bedrock: 'Amazon Bedrock',
  openrouter: 'OpenRouter',
  ollama: 'Ollama (local)',
  other: 'Other',
};

/** Runtime ids as reported by the API (``copilot`` is the public name of ``copilot_cli``). */
const RUNTIME_LABELS: Record<string, string> = { ...PROVIDER_LABELS, copilot: PROVIDER_LABELS.copilot_cli };

export const runtimeLabel = (runtime: string | null | undefined) => label(RUNTIME_LABELS, runtime);
export const modelProviderLabel = (value: string | null | undefined) => label(MODEL_PROVIDER_LABELS, value);
export const providerLabel = (provider: string | null | undefined) => label(PROVIDER_LABELS, provider);
export const roleLabel = (role: string | null | undefined) => label(ROLE_LABELS, role);

export const jobStatusTone = (status: string | null | undefined): OrchestratorTone =>
  JOB_STATUS_TONES[status as JobStatus] ?? 'neutral';
export const hostStatusTone = (status: string | null | undefined): OrchestratorTone =>
  HOST_STATUS_TONES[status as HostStatus] ?? 'neutral';

/** Tone for a utilisation percentage against a warning threshold (default 85 %). */
export function utilizationTone(percent: number | null | undefined, warnAt = 85): OrchestratorTone {
  if (percent == null) return 'neutral';
  if (percent >= Math.min(100, warnAt + 10)) return 'bad';
  if (percent >= warnAt) return 'warn';
  return 'good';
}

/** CSS class for a `.badge` with the given tone. */
export const badgeClass = (tone: OrchestratorTone) => `badge badge-${tone}`;
