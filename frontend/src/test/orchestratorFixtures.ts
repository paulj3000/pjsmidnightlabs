/** v0.5 fake: every method rejects with "not mocked" unless a test provides it. */
import { vi } from 'vitest';
import type { OrchestratorApi } from '../services/orchestratorApi';

export function fakeOrchestratorApi(overrides: Partial<OrchestratorApi> = {}): OrchestratorApi {
  const handler: ProxyHandler<Partial<OrchestratorApi>> = {
    get(target, prop: string) {
      if (prop in target) return target[prop as keyof OrchestratorApi];
      const fn = vi.fn().mockRejectedValue(new Error(`orchestrator.${prop} not mocked`));
      (target as Record<string, unknown>)[prop] = fn;
      return fn;
    },
  };
  return new Proxy({ ...overrides }, handler) as OrchestratorApi;
}

// ---- BEGIN infrastructure & profiles fixtures (v0.5 infrastructure worker) ----
import type {
  AgentProfile,
  EnrollmentToken,
  EnrollmentTokenCreated,
  ExecutionProfile,
  ExecutionSettings,
  Host,
  InfrastructureOverview,
  ProjectExecutionPolicy,
} from '../types/orchestrator';
import { PROJECT_ID } from './platformFixtures';

export const HOST_ID = 'host_0123456789abcdef0123456789abcdef';
export const AGENT_PROFILE_ID = 'agp_0123456789abcdef0123456789abcdef';
export const EXEC_PROFILE_ID = 'exp_0123456789abcdef0123456789abcdef';
export const ENROLL_TOKEN_ID = 'enr_0123456789abcdef0123456789abcdef';

export const sampleExecutionSettings = (overrides: Partial<ExecutionSettings> = {}): ExecutionSettings => ({
  remote_execution_enabled: false,
  automatic_dispatch_enabled: false,
  emergency_stop: false,
  emergency_stop_reason: null,
  require_approval: true,
  reapprove_on_prompt_change: true,
  heartbeat_interval_seconds: 30,
  delayed_after_seconds: 120,
  offline_after_seconds: 600,
  lease_seconds: 300,
  max_attempts: 3,
  cpu_warning_percent: 90,
  memory_warning_percent: 90,
  disk_warning_percent: 90,
  log_retention_days: 30,
  version: 1,
  updated_at: null,
  updated_by: null,
  ...overrides,
});

export const sampleProjectPolicy = (
  overrides: Partial<ProjectExecutionPolicy> = {},
): ProjectExecutionPolicy => ({
  project_id: PROJECT_ID,
  execution_enabled: false,
  kill_switch: false,
  automatic_dispatch_enabled: false,
  allowed_repositories: [],
  allowed_providers: ['simulated'],
  require_approval: true,
  version: 1,
  ...overrides,
});

export const sampleHost = (overrides: Partial<Host> = {}): Host => ({
  host_id: HOST_ID,
  display_name: 'Studio workstation',
  hostname: 'studio',
  os: 'Linux',
  os_version: '6.8',
  architecture: 'x86_64',
  cpu_count: 16,
  memory_mb: 65536,
  disk_total_mb: 1024000,
  disk_free_mb: 512000,
  orchestrator_version: '0.5.0',
  version_compatible: true,
  registered_at: '2026-12-01T10:00:00.000Z',
  last_heartbeat_at: new Date(Date.now() - 30_000).toISOString(),
  status: 'online',
  enabled: true,
  execution_enabled: false,
  local_execution_enabled: false,
  maintenance: false,
  operation_mode: 'managed',
  max_concurrent: 2,
  running_jobs: 0,
  available_slots: 2,
  queued_jobs: 0,
  providers: [{ provider: 'simulated', available: true, version: '1.0', authenticated: null }],
  supported_project_ids: [],
  tags: ['linux'],
  utilization: { cpu_percent: 12, memory_percent: 40, disk_percent: 50 },
  warnings: [],
  recent_errors: [],
  conflicts: [],
  version: 3,
  ...overrides,
});

export const sampleInfraOverview = (
  overrides: Partial<InfrastructureOverview> = {},
): InfrastructureOverview => ({
  hosts: { total: 1, online: 1, delayed: 0, offline: 0, maintenance: 0, disabled: 0 },
  slots: { total: 2, available: 2 },
  running_agents: 0,
  jobs: { queued: 0, running: 0, failed_recent: 0, recovery_required: 0 },
  utilization: [
    {
      host_id: HOST_ID,
      display_name: 'Studio workstation',
      cpu_percent: 12,
      memory_percent: 40,
      disk_percent: 50,
    },
  ],
  versions: [{ version: '0.5.0', hosts: 1, compatible: true }],
  warnings: [],
  remote_execution_enabled: false,
  emergency_stop: false,
  ...overrides,
});

export const sampleEnrollmentToken = (overrides: Partial<EnrollmentToken> = {}): EnrollmentToken => ({
  token_id: ENROLL_TOKEN_ID,
  name: 'Studio',
  expires_at: new Date(Date.now() + 3_600_000).toISOString(),
  used_at: null,
  project_ids: [],
  created_at: new Date().toISOString(),
  created_by: 'owner@example.com',
  ...overrides,
});

export const sampleEnrollmentTokenCreated = (
  overrides: Partial<EnrollmentTokenCreated> = {},
): EnrollmentTokenCreated => ({
  ...sampleEnrollmentToken(),
  token: 'pmle_enr0123_SECRETVALUEforTESTSonly',
  install_command: 'pml-orchestrator register --token-stdin',
  ...overrides,
});

export const sampleAgentProfile = (overrides: Partial<AgentProfile> = {}): AgentProfile => ({
  agent_profile_id: AGENT_PROFILE_ID,
  name: 'Backend builder',
  description: 'Builds backend tasks',
  project_ids: [PROJECT_ID],
  host_id: HOST_ID,
  provider: 'simulated',
  execution_profile_id: EXEC_PROFILE_ID,
  model: null,
  role: 'backend_developer',
  capabilities: ['python'],
  languages: ['Python'],
  repositories: ['acme/app'],
  max_duration_seconds: 3600,
  max_concurrent: 1,
  max_cost_usd: null,
  branch_strategy: 'task_branch',
  env_refs: ['GITHUB_TOKEN'],
  approval_policy: 'always',
  reporting_agent_id: null,
  enabled: true,
  version: 2,
  created_at: '2026-12-01T10:00:00.000Z',
  updated_at: '2026-12-02T10:00:00.000Z',
  ...overrides,
});

export const sampleExecutionProfile = (overrides: Partial<ExecutionProfile> = {}): ExecutionProfile => ({
  execution_profile_id: EXEC_PROFILE_ID,
  name: 'Simulated success',
  provider: 'simulated',
  command_template: 'simulated_success',
  parameters: {},
  env_allowlist: [],
  max_duration_seconds: 3600,
  max_output_bytes: 5_000_000,
  acknowledge_unverified: false,
  version: 1,
  ...overrides,
});
// ---- END infrastructure & profiles fixtures ----

// ---- BEGIN jobs, prompts, rules fixtures (v0.5 orchestrator frontend worker) ----
import type {
  CommandCenter,
  ExecutionJob,
  JobEvent,
  JobHistory,
  PromptTemplate,
  Recommendation,
  RuleCatalogue,
  WorkflowRule,
} from '../types/orchestrator';

export const JOB_ID = 'job_0123456789abcdefghijklmnop';
export const TASK_ID = 'tsk_0123456789abcdefghijklmnop';
export const TEMPLATE_ID = 'ptm_0123456789abcdefghijklmnop';
export const RULE_ID = 'rul_0123456789abcdefghijklmnop';
export const RECOMMENDATION_ID = 'rec_0123456789abcdefghijklmnop';

export const sampleJob = (overrides: Partial<ExecutionJob> = {}): ExecutionJob => ({
  job_id: JOB_ID,
  project_id: PROJECT_ID,
  task_id: TASK_ID,
  task_key: 'TASK-7',
  agent_profile_id: AGENT_PROFILE_ID,
  host_id: null,
  provider: 'simulated',
  execution_profile_id: EXEC_PROFILE_ID,
  repository: 'acme/app',
  base_branch: 'main',
  target_branch: 'task/TASK-7',
  working_directory_ref: 'app',
  prompt: 'Implement TASK-7.\n\n  Keep indentation.',
  prompt_hash: 'sha256:abc123',
  acceptance_criteria: ['Tests pass'],
  limits: { max_duration_seconds: 3600, max_output_bytes: 5_000_000 },
  priority: 'medium',
  scheduled_at: null,
  status: 'awaiting_approval',
  attempt: 1,
  lease_expires_at: null,
  created_at: '2026-12-05T10:00:00.000Z',
  submitted_at: '2026-12-05T10:01:00.000Z',
  cancel_requested: false,
  result: null,
  error: null,
  version: 3,
  ...overrides,
});

export const sampleJobHistory = (overrides: Partial<JobHistory> = {}): JobHistory => ({
  history: [
    { at: '2026-12-05T10:01:00.000Z', from: 'draft', to: 'awaiting_approval', actor: 'owner@example.com' },
  ],
  approvals: [],
  attempts: [],
  ...overrides,
});

export const sampleJobEvent = (overrides: Partial<JobEvent> = {}): JobEvent => ({
  attempt: 1,
  seq: 1,
  at: '2026-12-05T10:05:00.000Z',
  stream: 'stdout',
  level: 'info',
  message: 'Starting work',
  stage: null,
  data: null,
  ...overrides,
});

export const samplePromptTemplate = (overrides: Partial<PromptTemplate> = {}): PromptTemplate => ({
  template_id: TEMPLATE_ID,
  name: 'Feature',
  kind: 'feature',
  body: 'Work on {{task_key}}: {{task_title}}',
  builtin: false,
  version: 2,
  updated_at: '2026-12-01T10:00:00.000Z',
  ...overrides,
});

export const sampleRule = (overrides: Partial<WorkflowRule> = {}): WorkflowRule => ({
  rule_id: RULE_ID,
  name: 'Notify on failed jobs',
  project_id: null,
  trigger: 'job.failed',
  action: 'notify',
  parameters: { severity: 'warning' },
  mode: 'recommend',
  enabled: true,
  version: 1,
  created_at: '2026-12-01T10:00:00.000Z',
  ...overrides,
});

export const sampleRecommendation = (overrides: Partial<Recommendation> = {}): Recommendation => ({
  recommendation_id: RECOMMENDATION_ID,
  rule_id: RULE_ID,
  project_id: PROJECT_ID,
  kind: 'recommend_transition',
  title: 'Move TASK-7 to code review',
  description: 'A pull request was opened.',
  target: { type: 'task', id: TASK_ID, project_id: PROJECT_ID },
  status: 'pending',
  created_at: '2026-12-05T10:00:00.000Z',
  ...overrides,
});

export const sampleCommandCenter = (overrides: Partial<CommandCenter> = {}): CommandCenter => ({
  project_id: PROJECT_ID,
  requirements: { total: 10, verified: 4, in_progress: 3 },
  tasks: { backlog: 5, active: 3, blocked: 1, ready_for_qa: 2, items: [] },
  agents: [sampleAgentProfile()],
  hosts: [{ host_id: HOST_ID, display_name: 'Studio workstation', status: 'online' }],
  jobs: [sampleJob({ status: 'running' })],
  repositories: [{ repository: 'acme/app', branches: 4, open_pull_requests: 2, latest_build: 'success' }],
  qa: { pass_rate: 0.9, open_defects: 2, regression_recommendations: 1 },
  milestones: [{ name: 'Beta', status: 'at_risk' }],
  readiness: null,
  activity: [{ at: '2026-12-05T10:00:00.000Z', message: 'Job started' }],
  attention: [{ severity: 'warning', message: 'One task is blocked', link: null }],
  ...overrides,
});
// ---- END jobs, prompts, rules fixtures ----

/** GET /v1/rules/catalogue as backend/rules/catalogue.py `describe()` returns it. */
export const sampleRuleCatalogue = (): RuleCatalogue => ({
  triggers: [
    {
      trigger: 'agent.available',
      label: 'An agent becomes available',
      conditions: ['agent_id'],
    },
    {
      trigger: 'github.pr_opened',
      label: 'A pull request is opened',
      conditions: ['branch', 'repository'],
    },
    {
      trigger: 'github.checks_passed',
      label: 'Required checks pass',
      conditions: ['branch', 'repository'],
    },
    {
      trigger: 'qa.execution_failed',
      label: 'A QA execution fails',
      conditions: [],
    },
    {
      trigger: 'task.dependency_completed',
      label: 'A prerequisite task completes',
      conditions: [],
    },
    {
      trigger: 'host.offline',
      label: 'A host goes offline',
      conditions: ['host_id'],
    },
    {
      trigger: 'job.failed',
      label: 'A job fails',
      conditions: ['agent_profile_id', 'host_id'],
    },
    {
      trigger: 'qa.test_passed',
      label: 'A QA test passes',
      conditions: ['case_id'],
    },
    {
      trigger: 'defect.verified',
      label: 'A defect is verified',
      conditions: [],
    },
    {
      trigger: 'task.ready_for_qa',
      label: 'A task becomes ready for QA',
      conditions: [],
    },
  ],
  actions: [
    {
      action: 'notify',
      label: 'Send an in-app notification',
      automatic_allowed: true,
      triggers: [
        'agent.available',
        'github.pr_opened',
        'github.checks_passed',
        'qa.execution_failed',
        'task.dependency_completed',
        'host.offline',
        'job.failed',
        'qa.test_passed',
        'defect.verified',
        'task.ready_for_qa',
      ],
      parameters: {
        severity: {
          type: 'choice',
          values: ['info', 'warning', 'critical'],
          default: 'warning',
        },
        message: {
          type: 'text',
          max: 300,
        },
        notification_type: {
          type: 'choice',
          values: [
            'job.started',
            'job.completed',
            'job.failed',
            'agent.heartbeat_lost',
            'host.offline',
            'job.awaiting_approval',
            'job.recovery_required',
            'task.blocked',
            'task.ready_for_qa',
            'qa.failed',
            'defect.critical',
            'github.check_failed',
            'github.merge_conflict',
            'sync.failed',
            'milestone.at_risk',
            'rule.notify',
          ],
        },
      },
    },
    {
      action: 'recommend_transition',
      label: 'Recommend a task status change',
      automatic_allowed: false,
      triggers: ['github.pr_opened', 'github.checks_passed', 'task.ready_for_qa', 'job.failed'],
      parameters: {
        to_status: {
          type: 'choice',
          values: [
            'planning',
            'ready_for_development',
            'assigned',
            'in_development',
            'blocked',
            'code_review',
            'integration',
            'ready_for_qa',
            'qa_in_progress',
            'qa_failed',
          ],
          required: true,
        },
      },
    },
    {
      action: 'recommend_corrective_task',
      label: 'Recommend a corrective task',
      automatic_allowed: false,
      triggers: ['qa.execution_failed'],
      parameters: {},
    },
    {
      action: 'reevaluate_blocked',
      label: 'Re-evaluate blocked tasks',
      automatic_allowed: true,
      triggers: ['task.dependency_completed', 'qa.test_passed', 'defect.verified'],
      parameters: {},
    },
    {
      action: 'flag_jobs',
      label: 'Flag active jobs for investigation',
      automatic_allowed: true,
      triggers: ['host.offline'],
      parameters: {},
    },
    {
      action: 'recommend_external_update',
      label: 'Recommend updating the linked external card',
      automatic_allowed: false,
      triggers: ['defect.verified', 'task.ready_for_qa', 'github.pr_opened'],
      parameters: {},
    },
  ],
  modes: ['recommend', 'automatic'],
});
