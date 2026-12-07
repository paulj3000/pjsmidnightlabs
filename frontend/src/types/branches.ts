/**
 * v0.5.1: task ↔ Git branch associations and WIP limits. Mirrors backend/work/branches.py and
 * backend/work/wip.py (docs/work/branches.md, docs/work/wip-limits.md). Every field is plain text.
 */

export const BRANCH_SOURCES = ['user', 'job', 'github'] as const;
export type BranchSource = (typeof BRANCH_SOURCES)[number];

/** One branch associated with a task (stored on the task as `branches`). */
export interface TaskBranch {
  repository: string;
  branch: string;
  base_branch?: string | null;
  worktree_id?: string | null;
  job_ids: string[];
  source: BranchSource;
  added_at?: string | null;
}

export type BranchWarningCode =
  | 'branch_multiple_agents'
  | 'worktree_multiple_active_jobs'
  | 'development_task_without_branch'
  | 'job_uncommitted_changes'
  | 'branch_conflicts_with_execution';

export interface BranchWarning {
  code: BranchWarningCode;
  severity: 'warning' | 'info';
  message: string;
  repository?: string | null;
  branch?: string | null;
  worktree?: string | null;
  task_ids: string[];
  job_ids: string[];
}

export interface BranchJobSummary {
  job_id: string;
  status: string;
  agent_profile_id?: string | null;
  host_id?: string | null;
  repository?: string | null;
  base_branch?: string | null;
  target_branch?: string | null;
  active: boolean;
  approved: boolean;
  uncommitted_files?: number | null;
  commits?: Array<{ repository?: string | null; sha?: string | null }>;
  pull_requests?: Array<{ repository?: string | null; number?: number | null }>;
}

export interface TaskBranchEntry extends TaskBranch {
  jobs: BranchJobSummary[];
  commits: Array<{ repository?: string | null; sha?: string | null }>;
  pull_requests: Array<{ repository?: string | null; number?: number | null }>;
  task_commits: Array<{ repository: string; sha: string }>;
}

export interface TaskBranchesView {
  task_id: string;
  key: string;
  repository?: string | null;
  target_branch?: string | null;
  version: number;
  items: TaskBranchEntry[];
  jobs: BranchJobSummary[];
  warnings: BranchWarning[];
  added?: number;
  detected?: number;
}

export interface ProjectBranchRow {
  repository: string;
  branch: string;
  base_branches: string[];
  worktree_ids: string[];
  tasks: Array<{
    task_id: string;
    key: string;
    title: string;
    status: string;
    assigned_agent_id?: string | null;
    source: BranchSource;
  }>;
  jobs: Array<Omit<BranchJobSummary, 'commits' | 'pull_requests'>>;
  warnings: BranchWarning[];
}

export interface ProjectBranchesView {
  project_id: string;
  items: ProjectBranchRow[];
  warnings: BranchWarning[];
  warning_counts: Partial<Record<BranchWarningCode, number>>;
  tasks_with_branches: number;
}

export interface BranchInput {
  repository: string;
  branch: string;
  base_branch?: string;
  worktree_id?: string;
  expected_version?: number;
}

// ---------------------------------------------------------------- WIP limits

export type WipScope = 'project' | 'stage' | 'agent' | 'group' | 'host' | 'agent_profile' | 'group_jobs';

/** A capability group of the project's work settings (agent profiles by tag + listed v0.4 agents). */
export interface CapabilityGroup {
  name: string;
  capability?: string | null;
  agent_ids: string[];
  wip_limit?: number | null;
}

/** One limit with its current count (`GET /v1/projects/{id}/work/wip`, `GET /v1/wip`). */
export interface WipLimitRow {
  scope: WipScope;
  ref: string;
  name?: string | null;
  project_id?: string | null;
  limit: number;
  current: number;
  at_limit: boolean;
  unit: string;
  counted_from: 'count_item' | 'computed';
  members: string[];
}

export interface ProjectWipStatus {
  project_id: string;
  allow_wip_override: boolean;
  wip_statuses: string[];
  limits: WipLimitRow[];
  account_limits: { hosts: number; agents: number; agent_profiles: number };
}

/** Account-wide limits (`GET|PUT /v1/wip/settings`): id → maximum. */
export interface AccountWipSettings {
  hosts: Record<string, number>;
  agents: Record<string, number>;
  agent_profiles: Record<string, number>;
  version: number;
  updated_at?: string | null;
  updated_by?: string | null;
}

export interface AccountWipStatus {
  settings: AccountWipSettings;
  limits: WipLimitRow[];
}

/** `details` of a 409 `wip_limit_reached`, and `wip` of an allowed transition. */
export interface WipViolation {
  scope: WipScope;
  ref: string;
  project_id?: string | null;
  limit: number;
  current: number;
  message: string;
}
