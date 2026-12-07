import type {
  ActivityEvent,
  AgentCorrelation,
  GitHubStatus,
  NotificationList,
  PlatformAgent,
  PlatformOverview,
  Project,
  ProjectOverview,
  PullRequest,
  Repository,
  RepositorySummary,
} from '../types/platform';

const iso = (minutesAgo: number) => new Date(Date.now() - minutesAgo * 60_000).toISOString();

export const AGENT_ID = 'agt_0123456789abcdef0123456789abcdef';
export const PROJECT_ID = 'prj_0123456789abcdef0123456789abcdef';
export const REPO_ID = '900001';

export const sampleProject = (overrides: Partial<Project> = {}): Project => ({
  project_id: PROJECT_ID,
  name: 'Learning Adventure Island',
  description: 'Educational platformer',
  status: 'active_development',
  owner: 'owner@example.com',
  default_development_branch: 'develop',
  default_production_branch: 'main',
  website_url: 'https://example.com',
  development_url: null,
  production_url: null,
  metadata: { team: 'games' },
  settings: {
    heartbeat_warning_minutes: 5,
    heartbeat_offline_minutes: 15,
    branch_inactive_days: 14,
    review_waiting_hours: 24,
  },
  repository_ids: [REPO_ID],
  agent_ids: [AGENT_ID],
  created_at: iso(10_000),
  updated_at: iso(60),
  archived_at: null,
  created_by: 'owner@example.com',
  version: 3,
  ...overrides,
});

export const sampleRepository = (overrides: Partial<Repository> = {}): Repository => ({
  repo_id: REPO_ID,
  installation_id: 1001,
  full_name: 'demo-org/web',
  name: 'web',
  owner: 'demo-org',
  private: true,
  html_url: 'https://github.com/demo-org/web',
  description: 'The web app',
  default_branch: 'main',
  archived: false,
  language: 'TypeScript',
  pushed_at: iso(30),
  tracked: true,
  access: 'active',
  sync_status: 'ok',
  last_synced_at: iso(5),
  last_sync_error: null,
  sync_retry_at: null,
  last_event_at: iso(2),
  ...overrides,
});

export const sampleRepositorySummary = (overrides: Partial<RepositorySummary> = {}): RepositorySummary => ({
  ...sampleRepository(),
  counts: {
    branches: 3,
    open_pull_requests: 1,
    draft_pull_requests: 0,
    closed_pull_requests: 2,
    open_issues: 4,
    closed_issues: 1,
  },
  latest_run: {
    run_id: 77,
    name: 'CI',
    run_number: 12,
    status: 'completed',
    conclusion: 'success',
    head_branch: 'main',
    head_sha: 'a'.repeat(40),
    html_url: 'https://github.com/demo-org/web/actions/runs/77',
    updated_at: iso(20),
  },
  ...overrides,
});

export const samplePullRequest = (overrides: Partial<PullRequest> = {}): PullRequest => ({
  number: 42,
  title: 'Add jump physics',
  state: 'open',
  draft: false,
  merged: false,
  merged_at: null,
  closed_at: null,
  created_at: iso(600),
  updated_at: iso(30),
  author: 'octocat',
  head_ref: 'feature/jump',
  head_sha: 'b'.repeat(40),
  base_ref: 'main',
  html_url: 'https://github.com/demo-org/web/pull/42',
  mergeable: true,
  mergeable_state: 'clean',
  requested_reviewers: ['reviewer1'],
  labels: ['game'],
  merge_state: 'clean',
  checks: { state: 'failure', total: 3, failed: 1, pending: 0, passed: 2 },
  review: { decision: 'review_required', approvals: 0, changes_requested: 0, requested: 1, reviews: 0 },
  repo_name: 'demo-org/web',
  ...overrides,
});

export const samplePlatformAgent = (overrides: Partial<PlatformAgent> = {}): PlatformAgent => ({
  agent_id: AGENT_ID,
  agent_name: 'LAI-15',
  first_reported_at: iso(1440),
  last_reported_at: iso(1),
  latest_message: 'Implementing jump physics',
  latest_message_id: '01JF3Q9X8Z7Y6W5V4T3S2R1Q0P',
  latest_data: { status: 'working' },
  latest_status: 'working',
  latest_project: 'Learning Adventure Island',
  message_count: 12,
  freshness: 'recent',
  agent_status: 'working',
  connectivity: 'online',
  effective_status: 'working',
  last_heartbeat_at: iso(1),
  last_seen_at: iso(1),
  project_id: PROJECT_ID,
  assignment: 'LAI-JMP-06',
  session_id: 'sess-1',
  host: { hostname: 'builder-1' },
  ai: null,
  git: { repository: 'demo-org/web', branch: 'feature/jump', pull_request: 42 },
  execution: { started_at: iso(90) },
  metadata: null,
  ...overrides,
});

export const sampleActivity = (overrides: Partial<ActivityEvent> = {}): ActivityEvent => ({
  event_id: '01JF3QAAAAAAAAAAAAAAAAAAAA',
  occurred_at: iso(3),
  type: 'github.pull_request.opened',
  category: 'github',
  severity: 'info',
  title: 'Pull request #42 opened',
  summary: 'Add jump physics',
  project_ids: [PROJECT_ID],
  repo_id: REPO_ID,
  repo_name: 'demo-org/web',
  agent_id: null,
  agent_name: null,
  actor: 'octocat',
  url: 'https://github.com/demo-org/web/pull/42',
  details: { schema_version: 1, number: 42 },
  ...overrides,
});

export const sampleOverview = (overrides: Partial<PlatformOverview> = {}): PlatformOverview => ({
  generated_at: new Date().toISOString(),
  filters: { project_id: null, repo_id: null, agent_id: null },
  totals: {
    projects: 1,
    active_projects: 1,
    connected_repositories: 1,
    agents: 1,
    agents_online: 1,
    agents_working: 1,
    agents_idle: 0,
    agents_blocked: 0,
    agents_offline: 0,
    agents_failed: 0,
    open_pull_requests: 1,
    pull_requests_awaiting_review: 1,
    builds_passing: 1,
    builds_failing: 0,
    builds_other: 0,
  },
  attention: [
    {
      code: 'pr_checks_failing',
      severity: 'error',
      message: 'Pull request #42 in demo-org/web has failing checks.',
      repo_id: REPO_ID,
      pr_number: 42,
    },
  ],
  recent_activity: [sampleActivity()],
  builds: [],
  options: {
    projects: [{ project_id: PROJECT_ID, name: 'Learning Adventure Island', status: 'active_development' }],
    repositories: [{ repo_id: REPO_ID, full_name: 'demo-org/web' }],
    agents: [{ agent_id: AGENT_ID, agent_name: 'LAI-15' }],
  },
  ...overrides,
});

export const sampleProjectOverview = (overrides: Partial<ProjectOverview> = {}): ProjectOverview => {
  const project = sampleProject();
  const pr = samplePullRequest();
  return {
    project,
    settings: project.settings,
    repositories: [sampleRepository()],
    agents: [
      {
        ...samplePlatformAgent(),
        correlation: {
          match: {
            repository: 'explicit',
            branch: 'explicit',
            commit: 'not_reported',
            pull_request: 'explicit',
            issue: 'not_reported',
          },
          pull_request: pr,
          repository: sampleRepository(),
        },
        warnings: [],
        explicitly_linked: true,
      },
    ],
    branches: [
      {
        name: 'feature/jump',
        head_sha: 'b'.repeat(40),
        last_commit_at: iso(30),
        last_commit_message: 'Tune gravity',
        repo_id: REPO_ID,
        repo_name: 'demo-org/web',
      },
    ],
    pull_requests: [pr],
    issues: [
      {
        number: 7,
        title: 'Jump feels floaty',
        state: 'open',
        author: 'tester',
        labels: ['bug'],
        comments: 2,
        updated_at: iso(100),
        html_url: 'https://github.com/demo-org/web/issues/7',
        repo_id: REPO_ID,
        repo_name: 'demo-org/web',
      },
    ],
    builds: { passing: 1, failing: 0, other: 0, latest: [] },
    warnings: [
      {
        code: 'pr_checks_failing',
        severity: 'error',
        message: 'Pull request #42 in demo-org/web has failing checks.',
        repo_id: REPO_ID,
        pr_number: 42,
      },
    ],
    summary: {
      repositories: 1,
      agents: 1,
      agents_working: 1,
      agents_blocked: 0,
      agents_offline: 0,
      open_pull_requests: 1,
      draft_pull_requests: 0,
      open_issues: 1,
      builds_passing: 1,
      builds_failing: 0,
      warnings: 1,
    },
    ...overrides,
  };
};

export const sampleGitHubStatus = (overrides: Partial<GitHubStatus> = {}): GitHubStatus => ({
  configured: true,
  webhooks_enabled: true,
  app_slug: 'pjs-midnight-labs',
  installations: [
    {
      installation_id: 1001,
      account_login: 'demo-org',
      account_type: 'Organization',
      html_url: 'https://github.com/organizations/demo-org/settings/installations/1001',
      repository_selection: 'selected',
      status: 'active',
      permissions: { metadata: 'read', pull_requests: 'read' },
      connected_at: iso(5000),
      updated_at: iso(60),
    },
  ],
  install_url: 'https://github.com/apps/pjs-midnight-labs/installations/new?state=signed',
  authorize_url: null,
  ...overrides,
});

export const sampleAgentCorrelation = (overrides: Partial<AgentCorrelation> = {}): AgentCorrelation => ({
  agent: samplePlatformAgent(),
  correlation: {
    repository: sampleRepository(),
    branch: null,
    commit: null,
    pull_request: samplePullRequest(),
    issue: null,
    workflow_runs: [],
    match: {
      repository: 'explicit',
      branch: 'not_found',
      commit: 'not_reported',
      pull_request: 'explicit',
      issue: 'not_reported',
    },
    warnings: [
      {
        code: 'insufficient_information',
        severity: 'warning',
        message: 'Branch feature/jump was not found in demo-org/web.',
        agent_id: AGENT_ID,
        branch: 'feature/jump',
      },
    ],
    project_ids: [PROJECT_ID],
  },
  related_github_activity: [sampleActivity()],
  projects: [{ project_id: PROJECT_ID, name: 'Learning Adventure Island', status: 'active_development' }],
  ...overrides,
});

export const page = <T>(items: T[], next: string | null = null) => ({
  data: { items },
  pagination: { limit: 25, next_cursor: next },
});

export const sampleNotifications = (overrides: Partial<NotificationList> = {}): NotificationList => ({
  items: [
    {
      notification_id: 'ntf_000000000000000000000001',
      code: 'pr_checks_failing',
      severity: 'error',
      message: 'Pull request #42 in demo-org/web has failing checks.',
      repo_id: REPO_ID,
      pr_number: 42,
    },
    {
      notification_id: 'ntf_000000000000000000000002',
      code: 'agent_blocked',
      severity: 'warning',
      message: 'Builder reported that it is blocked.',
    },
  ],
  count: 2,
  dismissed_count: 0,
  ...overrides,
});
