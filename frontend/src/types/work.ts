/**
 * Task Manager, Requirements and Milestones (v0.4). Mirrors docs/work/api-contract.md and
 * backend/work/*. All free text is plain text and must be rendered as text.
 */
import type { CapabilityGroup, TaskBranch, WipViolation } from './branches';

export const TASK_TYPES = [
  'feature',
  'bug',
  'defect',
  'enhancement',
  'refactoring',
  'technical_debt',
  'documentation',
  'infrastructure',
  'security',
  'testing',
  'research',
  'integration',
  'release',
  'maintenance',
] as const;
export type TaskType = (typeof TASK_TYPES)[number];

export const TASK_PRIORITIES = ['critical', 'high', 'medium', 'low', 'backlog'] as const;
export type TaskPriority = (typeof TASK_PRIORITIES)[number];

export const TASK_SEVERITIES = ['critical', 'high', 'medium', 'low', 'informational'] as const;
export type TaskSeverity = (typeof TASK_SEVERITIES)[number];

export const TASK_STATUSES = [
  'backlog',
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
  'verified',
  'completed',
  'cancelled',
  'archived',
] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];

/** Kanban columns, in order. `archived` is hidden unless requested. */
export const BOARD_COLUMNS: TaskStatus[] = TASK_STATUSES.filter((s) => s !== 'archived');

export interface AcceptanceEvidence {
  kind: 'qa_execution' | 'qa_run' | 'automated_report' | 'note';
  ref?: string | null;
  note?: string | null;
  by: string;
  at: string;
}

export interface AcceptanceCriterion {
  id: string;
  text: string;
  met: boolean;
  evidence: AcceptanceEvidence | null;
}

export interface RepoRef {
  repository: string;
  number: number;
}

export interface CommitRef {
  repository: string;
  sha: string;
}

export interface TaskExternalRef {
  provider: 'trello' | 'github_issues';
  connection_id: string;
  external_id: string;
  url?: string | null;
  sync_status: 'linked' | 'synced' | 'conflict' | 'error' | 'disconnected';
  last_synced_at?: string | null;
}

export interface Task {
  task_id: string;
  project_id: string;
  number: number;
  key: string;
  title: string;
  description?: string | null;
  acceptance_criteria: AcceptanceCriterion[];
  type: TaskType;
  subsystem?: string | null;
  component?: string | null;
  priority: TaskPriority;
  severity?: TaskSeverity | null;
  status: TaskStatus;
  status_changed_at?: string | null;
  assigned_developer?: string | null;
  assigned_agent_id?: string | null;
  assigned_agent_group?: string | null;
  repository?: string | null;
  target_branch?: string | null;
  pull_requests: RepoRef[];
  commits: CommitRef[];
  issues: RepoRef[];
  requirement_ids: string[];
  defect_ids: string[];
  test_case_ids: string[];
  test_plan_ids: string[];
  parent_task_id?: string | null;
  labels: string[];
  estimate_hours?: number | null;
  actual_duration_seconds?: number | null;
  milestone_id?: string | null;
  due_date?: string | null;
  external_refs: TaskExternalRef[];
  /** v0.5.1: associated Git branches (older API responses may omit it; treat as []). */
  branches?: TaskBranch[];
  metadata?: Record<string, string>;
  blocked_reason?: string | null;
  created_at: string;
  created_by?: string | null;
  updated_at: string;
  updated_by?: string | null;
  version: number;
}

export type TaskSummary = Pick<
  Task,
  | 'task_id'
  | 'project_id'
  | 'key'
  | 'number'
  | 'title'
  | 'type'
  | 'priority'
  | 'status'
  | 'assigned_developer'
  | 'assigned_agent_id'
  | 'milestone_id'
  | 'labels'
  | 'due_date'
  | 'updated_at'
> & { blocked?: boolean };

export type DependencyType = 'prerequisite' | 'blocks' | 'related';

export interface TaskDependency {
  task: TaskSummary;
  type: DependencyType;
  cross_project: boolean;
  satisfied: boolean;
}

export interface AllowedTransition {
  to: TaskStatus;
  allowed: boolean;
  reason?: string | null;
  override_possible?: boolean;
  /** v0.5.1: the move would exceed a WIP limit. */
  wip_limited?: boolean;
  wip?: WipViolation[];
}

export interface TaskDetail extends Task {
  subtasks: TaskSummary[];
  dependencies: { prerequisites: TaskDependency[]; dependents: TaskDependency[] };
  blocked_by: TaskSummary[];
  allowed_transitions: AllowedTransition[];
  requirements: RequirementSummary[];
  milestone?: MilestoneSummary | null;
}

export type TaskInput = Partial<
  Omit<
    Task,
    | 'task_id'
    | 'project_id'
    | 'number'
    | 'key'
    | 'status_changed_at'
    | 'created_at'
    | 'created_by'
    | 'updated_at'
    | 'updated_by'
    | 'version'
    | 'external_refs'
    | 'actual_duration_seconds'
    | 'acceptance_criteria'
  >
> & {
  acceptance_criteria?: Array<Pick<AcceptanceCriterion, 'text'> & Partial<AcceptanceCriterion>>;
  expected_version?: number;
  /** v0.5.1: override a WIP limit for an assignment change (needs `override_reason` and project policy). */
  wip_override?: boolean;
  override_reason?: string;
};

export interface TransitionInput {
  to: TaskStatus;
  reason?: string;
  override?: boolean;
  expected_version?: number;
}

export interface TaskHistoryEntry {
  history_id: string;
  type: 'created' | 'update' | 'transition' | 'override' | 'link' | 'sync' | 'comment';
  from?: string | null;
  to?: string | null;
  changes?: Record<string, { from: unknown; to: unknown }>;
  reason?: string | null;
  override?: boolean;
  actor: string;
  actor_type: 'user' | 'agent' | 'github' | 'sync' | 'system';
  at: string;
}

export interface TaskComment {
  comment_id: string;
  body: string;
  attachments: Array<{ name: string; url?: string | null; evidence_id?: string | null }>;
  author: string;
  created_at: string;
}

export type BulkAction =
  'transition' | 'assign' | 'set_priority' | 'set_milestone' | 'add_labels' | 'remove_labels' | 'archive';

export interface BulkRequest {
  task_ids: string[];
  action: BulkAction;
  to?: TaskStatus;
  assigned_developer?: string | null;
  assigned_agent_id?: string | null;
  assigned_agent_group?: string | null;
  priority?: TaskPriority;
  milestone_id?: string | null;
  labels?: string[];
}

export interface BulkResult {
  results: Array<{ task_id: string; ok: boolean; error?: { code: string; message: string } }>;
  succeeded: number;
  failed: number;
}

export interface TaskFilters {
  status?: string;
  type?: string;
  priority?: string;
  assigned_agent_id?: string;
  assigned_agent_group?: string;
  assigned_developer?: string;
  subsystem?: string;
  component?: string;
  milestone_id?: string;
  repository?: string;
  label?: string;
  requirement_id?: string;
  parent_task_id?: string;
  blocked?: string;
  include_archived?: string;
  q?: string;
  sort?: string;
}

export interface SavedView {
  view_id: string;
  name: string;
  filters: TaskFilters;
  sort?: string | null;
  layout: 'list' | 'board';
  created_at: string;
}

export interface WorkSettings {
  project_id: string;
  version: number;
  require_verification_before_completion: boolean;
  allow_dependency_override: boolean;
  disabled_transitions: Array<[TaskStatus, TaskStatus]>;
  require_acceptance_criteria_for_qa: boolean;
  wip_limits: Partial<Record<TaskStatus, number>>;
  /** v0.5.1 WIP policy (absent in older responses). */
  project_wip_limit?: number | null;
  allow_wip_override?: boolean;
  capability_groups?: CapabilityGroup[];
  subsystems: string[];
  components: string[];
  updated_at?: string | null;
  updated_by?: string | null;
}

export interface DependencyGraph {
  nodes: Array<TaskSummary & { cross_project: boolean }>;
  /** `from` is the prerequisite, `to` the dependent task that waits for it. */
  edges: Array<{ from: string; to: string; type: DependencyType; satisfied: boolean }>;
}

// ---------------------------------------------------------------- requirements

export const REQUIREMENT_TYPES = [
  'business',
  'functional',
  'nonfunctional',
  'technical',
  'security',
  'performance',
  'accessibility',
  'user_experience',
] as const;
export type RequirementType = (typeof REQUIREMENT_TYPES)[number];

export const REQUIREMENT_STATUSES = [
  'draft',
  'proposed',
  'approved',
  'in_development',
  'implemented',
  'awaiting_verification',
  'verified',
  'rejected',
  'deferred',
  'archived',
] as const;
export type RequirementStatus = (typeof REQUIREMENT_STATUSES)[number];

export interface Requirement {
  requirement_id: string;
  project_id: string;
  number: number;
  key: string;
  title: string;
  description?: string | null;
  business_justification?: string | null;
  acceptance_criteria: Array<{ id: string; text: string }>;
  type: RequirementType;
  priority: Exclude<TaskPriority, 'backlog'>;
  status: RequirementStatus;
  version: number;
  test_case_ids: string[];
  defect_ids: string[];
  repositories: string[];
  created_at: string;
  created_by?: string | null;
  updated_at: string;
  updated_by?: string | null;
}

export type RequirementSummary = Pick<
  Requirement,
  'requirement_id' | 'key' | 'title' | 'type' | 'priority' | 'status' | 'version'
>;

export interface RequirementDetail extends Requirement {
  tasks: TaskSummary[];
  allowed_transitions: Array<{ to: RequirementStatus; allowed: boolean; reason?: string | null }>;
}

export type RequirementInput = Partial<
  Pick<
    Requirement,
    | 'title'
    | 'description'
    | 'business_justification'
    | 'type'
    | 'priority'
    | 'test_case_ids'
    | 'defect_ids'
    | 'repositories'
  >
> & { acceptance_criteria?: Array<{ id?: string; text: string }>; expected_version?: number };

export interface RequirementVersion {
  requirement_id: string;
  version: number;
  title: string;
  description?: string | null;
  business_justification?: string | null;
  acceptance_criteria: Array<{ id: string; text: string }>;
  type: RequirementType;
  priority: string;
  created_at: string;
  created_by?: string | null;
}

export type TraceVerdict = 'verified' | 'in_progress' | 'not_started' | 'failing' | 'unknown';

export interface TraceTask {
  task: TaskSummary;
  pull_requests: Array<RepoRef & { state?: string | null; merged?: boolean | null; url?: string | null }>;
  automated: { passed: number; failed: number; reports: number };
  manual: { passed: number; failed: number; not_run: number };
  verified: boolean;
}

export interface RequirementTrace {
  requirement: RequirementSummary;
  tasks: TraceTask[];
  test_cases: Array<{ case_id: string; title: string; latest_result: string }>;
  defects: { open: number; closed: number };
  verdict: TraceVerdict;
  explanation: string[];
}

// ---------------------------------------------------------------- milestones

export const MILESTONE_STATUSES = ['planned', 'active', 'completed', 'cancelled'] as const;
export type MilestoneStatus = (typeof MILESTONE_STATUSES)[number];

export interface MilestoneProgress {
  counts: Record<
    'total' | 'open' | 'in_development' | 'blocked' | 'ready_for_qa' | 'verified' | 'completed' | 'cancelled',
    number
  >;
  development_percent: number | null;
  verification_percent: number | null;
  outstanding_defects: number;
  qa_progress: Array<{
    plan_id: string;
    name: string;
    pass_rate: number | null;
    total: number;
    not_run: number;
  }>;
  pull_requests: { open: number; merged: number; unknown: number };
  readiness?: { release_candidate_id: string; status: string; assessed_at?: string | null } | null;
  explanation: string[];
}

export interface Milestone {
  milestone_id: string;
  project_id: string;
  key: string;
  name: string;
  description?: string | null;
  target_date?: string | null;
  status: MilestoneStatus;
  requirement_ids: string[];
  test_plan_ids: string[];
  depends_on: string[];
  completion_criteria: Array<{ id: string; text: string; met: boolean }>;
  release_candidate_id?: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export type MilestoneSummary = Pick<Milestone, 'milestone_id' | 'key' | 'name' | 'status' | 'target_date'>;

export interface MilestoneWithProgress extends Milestone {
  progress: MilestoneProgress;
}

export interface MilestoneDetail extends MilestoneWithProgress {
  tasks: TaskSummary[];
  requirements: RequirementSummary[];
}

export type MilestoneInput = Partial<
  Pick<
    Milestone,
    | 'name'
    | 'description'
    | 'target_date'
    | 'status'
    | 'requirement_ids'
    | 'test_plan_ids'
    | 'depends_on'
    | 'release_candidate_id'
  >
> & { completion_criteria?: Array<{ id?: string; text: string; met?: boolean }>; expected_version?: number };

// ---------------------------------------------------------------- overview / dashboard

export interface WorkOverview {
  open: number;
  ready_for_development: number;
  assigned: number;
  in_development: number;
  blocked: number;
  code_review: number;
  ready_for_qa: number;
  qa_failed: number;
  verified: number;
  sync_failures: number;
  requirements: { total: number; verified: number; with_tasks: number; coverage_percent: number | null };
  milestones: Array<MilestoneSummary & { progress: MilestoneProgress }>;
  links: Record<string, string>;
}

// ---------------------------------------------------------------- defect-to-task / GitHub

export interface CorrectiveTaskInput {
  assigned_agent_id?: string;
  assigned_developer?: string;
  priority?: TaskPriority;
  milestone_id?: string;
  acceptance_criteria?: string[];
}

export interface CorrectiveTaskResult {
  task: Task;
  created: boolean;
}

export interface RetestRecommendation {
  recommend: boolean;
  reasons: string[];
  defects: Array<{ defect_id: string; key: string; status: string }>;
}

export interface TaskGitHubActivity {
  linked: {
    pull_requests: Array<RepoRef & { title?: string; state?: string; merged?: boolean; url?: string }>;
    commits: Array<CommitRef & { message?: string; url?: string }>;
    issues: Array<RepoRef & { title?: string; state?: string; url?: string }>;
  };
  detected: {
    pull_requests: Array<RepoRef & { title?: string; state?: string; merged?: boolean; url?: string }>;
    commits: Array<CommitRef & { message?: string; url?: string }>;
    branches: Array<{ repository: string; name: string }>;
  };
  repositories_synced: boolean;
}

export interface GitHubIssueDraft {
  title: string;
  body: string;
  labels: string[];
  repository?: string | null;
  new_issue_url?: string | null;
}
