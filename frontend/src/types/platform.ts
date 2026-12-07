/** v0.2 platform types: projects, GitHub, activity, agent context and correlation. Mirrors the dashboard API. */
import type { Agent, JsonObject, JsonValue } from './api';

// ---------------------------------------------------------------- agents

export type AgentStatus =
  | 'unknown'
  | 'online'
  | 'offline'
  | 'idle'
  | 'assigned'
  | 'working'
  | 'testing'
  | 'reviewing'
  | 'blocked'
  | 'completed'
  | 'failed';
export type Connectivity = 'online' | 'late' | 'offline' | 'unknown';

export interface AgentGit {
  repository?: string;
  branch?: string;
  commit_sha?: string;
  pull_request?: number;
  issue?: number;
}

/** Agent as returned by the v0.2 API: the legacy fields plus status, connectivity and context. */
export interface PlatformAgent extends Agent {
  agent_status: AgentStatus | null;
  connectivity: Connectivity;
  effective_status: AgentStatus;
  last_heartbeat_at: string | null;
  last_seen_at: string | null;
  project_id: string | null;
  assignment: string | null;
  session_id: string | null;
  host: { hostname?: string; os?: string } | null;
  ai: { provider?: string; model?: string } | null;
  git: AgentGit | null;
  execution: { started_at?: string; completed_at?: string } | null;
  metadata: JsonObject | null;
}

export interface Execution {
  execution_key: string;
  session_id: string | null;
  assignment: string | null;
  status: AgentStatus | null;
  reported_status: string | null;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string | null;
  last_message: string | null;
  hostname: string | null;
  project_ids: string[];
  git: AgentGit | null;
  ai: { provider?: string; model?: string } | null;
}

// ---------------------------------------------------------------- projects

export type ProjectStatus =
  'planning' | 'active_development' | 'testing' | 'ready_for_release' | 'production' | 'on_hold' | 'archived';

export const PROJECT_STATUSES: ProjectStatus[] = [
  'planning',
  'active_development',
  'testing',
  'ready_for_release',
  'production',
  'on_hold',
  'archived',
];

export const PROJECT_STATUS_LABELS: Record<ProjectStatus, string> = {
  planning: 'Planning',
  active_development: 'Active Development',
  testing: 'Testing',
  ready_for_release: 'Ready for Release',
  production: 'Production',
  on_hold: 'On Hold',
  archived: 'Archived',
};

export interface ProjectSettings {
  heartbeat_warning_minutes: number;
  heartbeat_offline_minutes: number;
  branch_inactive_days: number;
  review_waiting_hours: number;
}

export interface Project {
  project_id: string;
  name: string;
  description: string | null;
  status: ProjectStatus;
  owner: string | null;
  default_development_branch: string | null;
  default_production_branch: string | null;
  website_url: string | null;
  development_url: string | null;
  production_url: string | null;
  metadata: Record<string, string>;
  settings: ProjectSettings;
  repository_ids: string[];
  agent_ids: string[];
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  created_by: string | null;
  version: number;
}

export type ProjectInput = Partial<
  Pick<
    Project,
    | 'name'
    | 'description'
    | 'status'
    | 'owner'
    | 'default_development_branch'
    | 'default_production_branch'
    | 'website_url'
    | 'development_url'
    | 'production_url'
    | 'metadata'
  >
> & { settings?: Partial<ProjectSettings>; expected_version?: number };

// ---------------------------------------------------------------- GitHub

export interface GitHubInstallation {
  installation_id: number;
  account_login: string | null;
  account_type: string | null;
  html_url: string | null;
  repository_selection: string | null;
  status: 'active' | 'suspended' | 'disconnected' | 'revoked';
  permissions: Record<string, string>;
  connected_at: string | null;
  updated_at: string | null;
}

export interface GitHubStatus {
  configured: boolean;
  webhooks_enabled: boolean;
  app_slug: string | null;
  installations: GitHubInstallation[];
  install_url: string | null;
  authorize_url: string | null;
  setup_hint?: string;
}

export interface Repository {
  repo_id: string;
  installation_id: number;
  full_name: string;
  name: string;
  owner: string;
  private: boolean;
  html_url: string | null;
  description: string | null;
  default_branch: string | null;
  archived: boolean;
  language: string | null;
  pushed_at: string | null;
  tracked: boolean;
  access: 'active' | 'revoked';
  sync_status: 'never' | 'queued' | 'syncing' | 'ok' | 'error' | 'rate_limited' | 'revoked';
  last_synced_at: string | null;
  last_sync_error: string | null;
  sync_retry_at: string | null;
  last_event_at: string | null;
}

export interface WorkflowRun {
  run_id: number;
  name: string | null;
  workflow_id?: number;
  run_number: number | null;
  run_attempt?: number;
  event?: string | null;
  status: string | null;
  conclusion: string | null;
  head_branch: string | null;
  head_sha: string | null;
  html_url: string | null;
  created_at?: string | null;
  updated_at: string | null;
  actor?: string | null;
}

export interface RepositorySummary extends Repository {
  counts: {
    branches: number;
    open_pull_requests: number;
    draft_pull_requests: number;
    closed_pull_requests: number;
    open_issues: number;
    closed_issues: number;
  };
  latest_run: WorkflowRun | null;
}

export interface ChecksState {
  state: 'success' | 'failure' | 'pending' | 'unknown';
  total: number;
  failed: number;
  pending: number;
  passed: number;
}

export interface ReviewState {
  decision: 'approved' | 'changes_requested' | 'review_required' | 'unknown';
  approvals: number;
  changes_requested: number;
  requested: number;
  reviews: number;
}

export type MergeState = 'conflicts' | 'clean' | 'blocked' | 'behind' | 'draft' | 'unknown';

export interface PullRequest {
  number: number;
  title: string | null;
  state: 'open' | 'closed';
  draft: boolean;
  merged: boolean;
  merged_at: string | null;
  closed_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  author: string | null;
  head_ref: string | null;
  head_sha: string | null;
  base_ref: string | null;
  html_url: string | null;
  mergeable: boolean | null;
  mergeable_state: string | null;
  requested_reviewers: string[];
  labels: string[];
  merge_state: MergeState;
  checks: ChecksState | null;
  review: ReviewState | null;
  repo_name?: string;
}

export interface Branch {
  name: string;
  head_sha: string | null;
  deleted?: boolean;
  protected?: boolean;
  last_commit_at: string | null;
  last_commit_message: string | null;
  repo_id?: string;
  repo_name?: string;
  is_default?: boolean;
}

export interface Commit {
  sha: string;
  message: string | null;
  author_name: string | null;
  author_login: string | null;
  committed_at: string | null;
  html_url: string | null;
  branch: string | null;
}

export interface Issue {
  number: number;
  title: string | null;
  state: 'open' | 'closed';
  state_reason?: string | null;
  author: string | null;
  labels: string[];
  assignees?: string[];
  comments: number | null;
  created_at?: string | null;
  updated_at: string | null;
  closed_at?: string | null;
  html_url: string | null;
  repo_id?: string;
  repo_name?: string;
}

export interface CheckRun {
  check_id: number;
  name: string;
  status: string | null;
  conclusion: string | null;
  head_sha: string | null;
  started_at: string | null;
  completed_at: string | null;
  html_url: string | null;
  app: string | null;
}

export interface Release {
  release_id: number;
  tag_name: string;
  name: string | null;
  draft: boolean;
  prerelease: boolean;
  published_at: string | null;
  created_at: string | null;
  html_url: string | null;
  author: string | null;
}

export interface Tag {
  name: string;
  sha: string | null;
}

export interface Contributor {
  login: string;
  contributions: number;
  html_url: string | null;
  type: string | null;
}

export interface Workflow {
  workflow_id: number;
  name: string;
  path: string | null;
  state: string | null;
  html_url: string | null;
}

export interface RepositoryResources {
  branches: Branch;
  commits: Commit;
  pulls: PullRequest;
  issues: Issue;
  runs: WorkflowRun;
  checks: CheckRun;
  releases: Release;
  tags: Tag;
  contributors: Contributor;
  workflows: Workflow;
}

// ---------------------------------------------------------------- activity, warnings, correlation

export type Severity = 'debug' | 'info' | 'success' | 'warning' | 'error';

export interface ActivityEvent {
  event_id: string;
  occurred_at: string;
  type: string;
  category: string;
  severity: Severity;
  title: string;
  summary: string | null;
  project_ids: string[];
  repo_id: string | null;
  repo_name: string | null;
  agent_id: string | null;
  agent_name: string | null;
  actor: string | null;
  url: string | null;
  details: { [key: string]: JsonValue } | null;
}

export interface AuditEvent {
  event_id: string;
  occurred_at: string;
  actor: string | null;
  action: string;
  target_type: string;
  target_id: string;
  details: { [key: string]: JsonValue } | null;
}

export interface Warning {
  code: string;
  severity: Severity;
  message: string;
  agent_id?: string;
  repo_id?: string;
  pr_number?: number;
  branch?: string;
  url?: string;
}

/** A "needs attention" warning surfaced in the notifications inbox. */
export interface Notification extends Warning {
  notification_id: string;
  /** v0.5 (additive): `computed` = v0.3 attention warning, `stored` = Notification Manager v2 item. */
  source?: 'computed' | 'stored';
  type?: string | null;
  notification_severity?: 'info' | 'warning' | 'critical';
  title?: string | null;
  body?: string | null;
  project_id?: string | null;
  /** In-app path (`/…`) or https URL. Render as a link only after checking it is one of those. */
  link?: string | null;
  unread?: boolean;
  read_at?: string | null;
  created_at?: string | null;
}

export interface NotificationList {
  items: Notification[];
  /** Inbox badge: undismissed computed warnings + unread stored notifications. */
  count: number;
  dismissed_count: number;
  unread_count?: number;
  computed_count?: number;
  stored_count?: number;
  next_cursor?: string | null;
}

export type MatchLabel = 'explicit' | 'derived' | 'not_found' | 'not_connected' | 'not_reported';

export interface Correlation {
  repository: Repository | null;
  branch: Branch | null;
  commit: Commit | null;
  pull_request: PullRequest | null;
  issue: Pick<Issue, 'number' | 'title' | 'state' | 'html_url' | 'updated_at'> | null;
  workflow_runs: WorkflowRun[];
  match: Record<'repository' | 'branch' | 'commit' | 'pull_request' | 'issue', MatchLabel>;
  warnings: Warning[];
  project_ids: string[];
}

export interface AgentCorrelation {
  agent: PlatformAgent;
  correlation: Correlation;
  related_github_activity: ActivityEvent[];
  projects: { project_id: string; name: string; status: ProjectStatus }[];
}

export interface BuildSummary {
  passing: number;
  failing: number;
  other: number;
  latest: (WorkflowRun & { repo_id: string; repo_name: string | null })[];
}

export interface PlatformOverview {
  generated_at: string;
  filters: { project_id: string | null; repo_id: string | null; agent_id: string | null };
  totals: {
    projects: number;
    active_projects: number;
    connected_repositories: number;
    agents: number;
    agents_online: number;
    agents_working: number;
    agents_idle: number;
    agents_blocked: number;
    agents_offline: number;
    agents_failed: number;
    open_pull_requests: number;
    pull_requests_awaiting_review: number;
    builds_passing: number;
    builds_failing: number;
    builds_other: number;
  };
  attention: Warning[];
  recent_activity: ActivityEvent[];
  builds: (WorkflowRun & { repo_id: string; repo_name: string | null })[];
  options: {
    projects: { project_id: string; name: string; status: ProjectStatus }[];
    repositories: { repo_id: string; full_name: string }[];
    agents: { agent_id: string; agent_name: string }[];
  };
}

export interface ProjectAgent extends PlatformAgent {
  correlation: Pick<Correlation, 'match' | 'pull_request' | 'repository'>;
  warnings: Warning[];
  explicitly_linked: boolean;
}

export interface ProjectOverview {
  project: Project;
  settings: ProjectSettings;
  repositories: Repository[];
  agents: ProjectAgent[];
  branches: Branch[];
  pull_requests: PullRequest[];
  issues: Issue[];
  builds: BuildSummary;
  warnings: Warning[];
  summary: {
    repositories: number;
    agents: number;
    agents_working: number;
    agents_blocked: number;
    agents_offline: number;
    open_pull_requests: number;
    draft_pull_requests: number;
    open_issues: number;
    builds_passing: number;
    builds_failing: number;
    warnings: number;
  };
}
