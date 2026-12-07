/**
 * Orchestrator constants mirrored from backend/execution/common.py and backend/rules/catalogue.py
 * (backend/tests/test_frontend_constants_sync.py checks that they stay in sync). The rule pages load the
 * catalogue from GET /v1/rules/catalogue (useRuleCatalogue); RULE_TRIGGERS / RULE_ACTIONS are only the
 * fallback when that request fails.
 * The website never builds commands or rule code from these: they only drive form choices, and the
 * backend re-validates everything.
 */
import type { JobStatus } from '../../types/orchestrator';

/** Statuses from which a job can be retried (common.RETRYABLE_STATUSES). */
export const RETRYABLE_STATUSES: readonly JobStatus[] = ['failed', 'timed_out', 'interrupted', 'expired'];
/** A host holds a lease on the job (common.LEASED_STATUSES). */
export const LEASED_STATUSES: readonly JobStatus[] = ['claimed', 'starting', 'running', 'cancelling'];
/** The job may still produce log events. */
export const ACTIVE_STATUSES: readonly JobStatus[] = ['claimed', 'starting', 'running', 'cancelling'];
/** jobs.cancel_job: leased → cancelling; draft/waiting/interrupted → cancelled (common.JOB_TRANSITIONS). */
export const CANCELLABLE_STATUSES: readonly JobStatus[] = [
  'draft',
  'awaiting_approval',
  'queued',
  'scheduled',
  'claimed',
  'starting',
  'running',
  'interrupted',
];
/** jobs.EDITABLE_STATUSES (reschedule_job). */
export const RESCHEDULABLE_STATUSES: readonly JobStatus[] = [
  'draft',
  'awaiting_approval',
  'queued',
  'scheduled',
];
export const DISPATCHABLE_STATUSES: readonly JobStatus[] = ['queued', 'scheduled'];

export const RECONCILE_RESOLUTIONS = {
  mark_failed: 'Mark as failed',
  retry: 'Queue a new attempt',
  mark_completed_manually: 'Mark as completed (checked manually)',
  cancel: 'Cancel the job',
} as const;
export type ReconcileResolution = keyof typeof RECONCILE_RESOLUTIONS;

/** Status groups on the orchestrator dashboard; each links to the jobs table filtered by its statuses. */
export const STATUS_GROUPS: Array<{
  id: string;
  label: string;
  statuses: JobStatus[];
  tone?: 'bad' | 'warn';
}> = [
  { id: 'queued', label: 'Queued', statuses: ['queued'] },
  { id: 'awaiting_approval', label: 'Awaiting approval', statuses: ['awaiting_approval'], tone: 'warn' },
  { id: 'running', label: 'Running', statuses: ['claimed', 'starting', 'running', 'cancelling'] },
  { id: 'scheduled', label: 'Scheduled', statuses: ['scheduled'] },
  { id: 'completed', label: 'Completed', statuses: ['completed'] },
  { id: 'failed', label: 'Failed', statuses: ['failed', 'timed_out'], tone: 'bad' },
  { id: 'interrupted', label: 'Interrupted', statuses: ['interrupted'], tone: 'warn' },
  { id: 'recovery_required', label: 'Recovery required', statuses: ['recovery_required'], tone: 'bad' },
  { id: 'cancelled', label: 'Cancelled', statuses: ['cancelled'] },
];

export const PROMPT_KINDS = {
  feature: 'Feature',
  bug_fix: 'Bug fix',
  defect_correction: 'Defect correction',
  code_review: 'Code review',
  test_development: 'Test development',
  security_audit: 'Security audit',
  infrastructure: 'Infrastructure',
  documentation: 'Documentation',
  integration: 'Integration',
  release_preparation: 'Release preparation',
} as const;

/** The only variables a prompt template can use (common.PROMPT_VARIABLES). */
export const PROMPT_VARIABLES = [
  'project_name',
  'task_key',
  'task_title',
  'task_description',
  'acceptance_criteria',
  'repository',
  'base_branch',
  'target_branch',
  'defects',
  'test_cases',
  'agent_role',
  'constraints',
] as const;

export const NOTIFICATION_TYPES = [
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
  'agent.failed',
  'budget.warning',
  'budget.exhausted',
  'rule.failed',
  'ai.report_ready',
  'ai.recommendation',
] as const;

export const NOTIFICATION_SEVERITIES = { info: 'Info', warning: 'Warning', critical: 'Critical' } as const;

// ---------------------------------------------------------------- rule catalogue (rules/catalogue.py)

export interface CatalogueParameter {
  type: 'choice' | 'text';
  values?: readonly string[];
  max?: number;
  required?: boolean;
  default?: string;
}

export const RULE_TRIGGERS: Record<string, { label: string; conditions: string[] }> = {
  'agent.available': { label: 'An agent becomes available', conditions: ['agent_id'] },
  'github.pr_opened': { label: 'A pull request is opened', conditions: ['repository', 'branch'] },
  'github.checks_passed': { label: 'Required checks pass', conditions: ['repository', 'branch'] },
  'qa.execution_failed': { label: 'A QA execution fails', conditions: [] },
  'task.dependency_completed': { label: 'A prerequisite task completes', conditions: [] },
  'host.offline': { label: 'A host goes offline', conditions: ['host_id'] },
  'job.failed': { label: 'A job fails', conditions: ['agent_profile_id', 'host_id'] },
  'qa.test_passed': { label: 'A QA test passes', conditions: ['case_id'] },
  'defect.verified': { label: 'A defect is verified', conditions: [] },
  'task.ready_for_qa': { label: 'A task becomes ready for QA', conditions: [] },
};

const RECOMMENDABLE_STATUSES = [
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
] as const;

export const RULE_ACTIONS: Record<
  string,
  {
    label: string;
    automatic: boolean;
    triggers: readonly string[];
    parameters: Record<string, CatalogueParameter>;
  }
> = {
  notify: {
    label: 'Send an in-app notification',
    automatic: true,
    triggers: Object.keys(RULE_TRIGGERS),
    parameters: {
      severity: { type: 'choice', values: ['info', 'warning', 'critical'], default: 'warning' },
      message: { type: 'text', max: 300 },
      notification_type: { type: 'choice', values: NOTIFICATION_TYPES },
    },
  },
  recommend_transition: {
    label: 'Recommend a task status change',
    automatic: false,
    triggers: ['github.pr_opened', 'github.checks_passed', 'task.ready_for_qa', 'job.failed'],
    parameters: { to_status: { type: 'choice', values: RECOMMENDABLE_STATUSES, required: true } },
  },
  recommend_corrective_task: {
    label: 'Recommend a corrective task',
    automatic: false,
    triggers: ['qa.execution_failed'],
    parameters: {},
  },
  reevaluate_blocked: {
    label: 'Re-evaluate blocked tasks',
    automatic: true,
    triggers: ['task.dependency_completed', 'qa.test_passed', 'defect.verified'],
    parameters: {},
  },
  flag_jobs: {
    label: 'Flag active jobs for investigation',
    automatic: true,
    triggers: ['host.offline'],
    parameters: {},
  },
  recommend_external_update: {
    label: 'Recommend updating the linked external card',
    automatic: false,
    triggers: ['defect.verified', 'task.ready_for_qa', 'github.pr_opened'],
    parameters: {},
  },
};

export const AUTOMATIC_ACTIONS = Object.keys(RULE_ACTIONS).filter((a) => RULE_ACTIONS[a].automatic);

export const AUTOMATIC_MODE_EXPLANATION =
  'Automatic mode is only available for low-risk actions (send a notification, re-evaluate blocked tasks, ' +
  'flag active jobs). Every other action only creates a recommendation that a person applies.';

/** Appends `?project=` (or `&project=`) to an in-app link. */
export function withProject(path: string, projectId: string | null | undefined): string {
  if (!projectId) return path;
  return `${path}${path.includes('?') ? '&' : '?'}project=${encodeURIComponent(projectId)}`;
}

/** Plain-text rendering of a small structured value (never HTML). */
export function plainJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2) ?? '';
  } catch {
    return String(value);
  }
}

/** Durable workflow-rule execution states (backend/rules/runner.py). */
export const EXECUTION_STATE_LABELS = {
  pending: 'Pending',
  processing: 'Processing',
  completed: 'Completed',
  failed: 'Failed (will retry)',
  dead_letter: 'Dead-lettered',
} as const;
