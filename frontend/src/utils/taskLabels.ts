/**
 * Human-readable labels, badge tones, the default workflow and filter presets for the Task Manager.
 * The workflow mirrors backend/work/common.py (TRANSITIONS); the server stays authoritative and every
 * transition the UI offers from here is re-checked by the API.
 */
import type {
  DependencyType,
  MilestoneStatus,
  TaskPriority,
  TaskSeverity,
  TaskStatus,
  TaskType,
  WorkSettings,
} from '../types/work';

export type TaskTone = 'good' | 'info' | 'warn' | 'bad' | 'neutral';

export const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  backlog: 'Backlog',
  planning: 'Planning',
  ready_for_development: 'Ready for development',
  assigned: 'Assigned',
  in_development: 'In development',
  blocked: 'Blocked',
  code_review: 'Code review',
  integration: 'Integration',
  ready_for_qa: 'Ready for QA',
  qa_in_progress: 'QA in progress',
  qa_failed: 'QA failed',
  verified: 'Verified',
  completed: 'Completed',
  cancelled: 'Cancelled',
  archived: 'Archived',
};

export const TASK_STATUS_TONES: Record<TaskStatus, TaskTone> = {
  backlog: 'neutral',
  planning: 'neutral',
  ready_for_development: 'info',
  assigned: 'info',
  in_development: 'info',
  blocked: 'warn',
  code_review: 'info',
  integration: 'info',
  ready_for_qa: 'info',
  qa_in_progress: 'info',
  qa_failed: 'bad',
  verified: 'good',
  completed: 'good',
  cancelled: 'neutral',
  archived: 'neutral',
};

export const TASK_TYPE_LABELS: Record<TaskType, string> = {
  feature: 'Feature',
  bug: 'Bug',
  defect: 'Defect',
  enhancement: 'Enhancement',
  refactoring: 'Refactoring',
  technical_debt: 'Technical debt',
  documentation: 'Documentation',
  infrastructure: 'Infrastructure',
  security: 'Security',
  testing: 'Testing',
  research: 'Research',
  integration: 'Integration',
  release: 'Release',
  maintenance: 'Maintenance',
};

export const TASK_PRIORITY_LABELS: Record<TaskPriority, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
  backlog: 'Backlog',
};

export const TASK_PRIORITY_TONES: Record<TaskPriority, TaskTone> = {
  critical: 'bad',
  high: 'warn',
  medium: 'info',
  low: 'neutral',
  backlog: 'neutral',
};

export const TASK_SEVERITY_LABELS: Record<TaskSeverity, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
  informational: 'Informational',
};

export const DEPENDENCY_TYPE_LABELS: Record<DependencyType, string> = {
  prerequisite: 'Prerequisite',
  blocks: 'Blocks',
  related: 'Related',
};

/** How an edge (from → to) reads in a sentence. Gating edges mean "from waits for to". */
export const DEPENDENCY_EDGE_VERBS: Record<DependencyType, string> = {
  prerequisite: 'requires',
  blocks: 'is blocked by',
  related: 'is related to',
};

export const MILESTONE_STATUS_LABELS: Record<MilestoneStatus, string> = {
  planned: 'Planned',
  active: 'Active',
  completed: 'Completed',
  cancelled: 'Cancelled',
};

export const MILESTONE_STATUS_TONES: Record<MilestoneStatus, TaskTone> = {
  planned: 'neutral',
  active: 'info',
  completed: 'good',
  cancelled: 'neutral',
};

/** Statuses that represent active development work (entering one requires prerequisites done). */
export const WORK_STATUSES: TaskStatus[] = ['assigned', 'in_development', 'code_review', 'integration'];
export const CLOSED_STATUSES: TaskStatus[] = ['completed', 'cancelled', 'archived'];
export const OPEN_STATUSES: TaskStatus[] = (Object.keys(TASK_STATUS_LABELS) as TaskStatus[]).filter(
  (s) => !CLOSED_STATUSES.includes(s),
);

/** Default workflow (mirror of backend TRANSITIONS). */
export const DEFAULT_TRANSITIONS: Record<TaskStatus, TaskStatus[]> = {
  backlog: ['planning', 'ready_for_development', 'cancelled', 'archived'],
  planning: ['backlog', 'ready_for_development', 'blocked', 'cancelled'],
  ready_for_development: ['planning', 'assigned', 'in_development', 'blocked', 'cancelled'],
  assigned: ['ready_for_development', 'in_development', 'blocked', 'cancelled'],
  in_development: ['assigned', 'blocked', 'code_review', 'integration', 'ready_for_qa', 'cancelled'],
  blocked: [
    'planning',
    'ready_for_development',
    'assigned',
    'in_development',
    'code_review',
    'integration',
    'cancelled',
  ],
  code_review: ['in_development', 'integration', 'ready_for_qa', 'blocked', 'cancelled'],
  integration: ['in_development', 'code_review', 'ready_for_qa', 'blocked', 'cancelled'],
  ready_for_qa: ['qa_in_progress', 'in_development', 'blocked', 'cancelled'],
  qa_in_progress: ['qa_failed', 'verified', 'ready_for_qa', 'blocked'],
  qa_failed: ['in_development', 'assigned', 'ready_for_development', 'cancelled'],
  verified: ['completed', 'qa_failed', 'in_development'],
  completed: ['in_development', 'ready_for_development', 'archived'],
  cancelled: ['backlog', 'archived'],
  archived: ['backlog'],
};

/**
 * Transitions the project's policy leaves available from `from`. Policy may only remove edges, or let
 * `completed` be reached from `ready_for_qa` when verification before completion is not required.
 */
export function policyTransitions(
  from: TaskStatus,
  settings?: Pick<WorkSettings, 'disabled_transitions' | 'require_verification_before_completion'> | null,
): TaskStatus[] {
  const base = [...(DEFAULT_TRANSITIONS[from] ?? [])];
  if (settings && !settings.require_verification_before_completion && from === 'ready_for_qa') {
    base.push('completed');
  }
  const disabled = new Set((settings?.disabled_transitions ?? []).map(([a, b]) => `${a}>${b}`));
  return base.filter((to) => !disabled.has(`${from}>${to}`));
}

export function statusLabel(status: string): string {
  return TASK_STATUS_LABELS[status as TaskStatus] ?? status;
}

/** Filter keys accepted by the task list endpoint, in display order. */
export const TASK_FILTER_KEYS = [
  'status',
  'type',
  'priority',
  'assigned_agent_id',
  'assigned_developer',
  'subsystem',
  'milestone_id',
  'repository',
  'label',
  'blocked',
  'include_archived',
  'q',
] as const;
export type TaskFilterKey = (typeof TASK_FILTER_KEYS)[number];

export interface TaskPreset {
  id: string;
  label: string;
  description: string;
  filters: Partial<Record<TaskFilterKey | 'sort', string>>;
}

/** Built-in views selectable with `?view=<id>` (explicit filters in the URL take precedence). */
export const TASK_PRESETS: TaskPreset[] = [
  { id: 'backlog', label: 'Backlog', description: 'Tasks not yet planned.', filters: { status: 'backlog' } },
  {
    id: 'assigned',
    label: 'Assigned',
    description: 'Tasks assigned and waiting to start.',
    filters: { status: 'assigned' },
  },
  {
    id: 'agents',
    label: 'Agent assignments',
    description: 'Active development work; filter by agent to see one agent’s assignments.',
    filters: { status: WORK_STATUSES.join(',') },
  },
  {
    id: 'blocked',
    label: 'Blocked',
    description: 'Tasks that cannot progress.',
    filters: { blocked: 'true' },
  },
  {
    id: 'ready_for_qa',
    label: 'Ready for QA',
    description: 'Development finished; waiting for QA.',
    filters: { status: 'ready_for_qa' },
  },
  { id: 'completed', label: 'Completed', description: 'Finished tasks.', filters: { status: 'completed' } },
];

/** Appends `?project=` to an in-app Task Manager link. */
export function taskLink(path: string, projectId: string | null | undefined): string {
  if (!projectId) return path;
  const sep = path.includes('?') ? '&' : '?';
  return `${path}${sep}project=${encodeURIComponent(projectId)}`;
}

/** Link to the task list with the given filters for a project (or all projects when projectId is null). */
export function taskListLink(
  projectId: string | null,
  filters: Partial<Record<TaskFilterKey | 'view' | 'sort', string>>,
): string {
  const params = new URLSearchParams();
  if (projectId) params.set('project', projectId);
  else params.set('scope', 'all');
  for (const [k, v] of Object.entries(filters)) if (v) params.set(k, v);
  return `/tasks/list?${params.toString()}`;
}

/** Percentage for display; `null` means the API could not compute one, which is never shown as 0 %. */
export function percentText(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'Not enough data';
  return `${Math.round(value)}%`;
}
