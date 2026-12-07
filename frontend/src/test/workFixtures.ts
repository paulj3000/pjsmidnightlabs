/**
 * v0.4 fakes. Every method rejects with "not mocked" unless a test provides it, so a page cannot
 * silently depend on an unmocked call. Sample data for Task Manager tests lives here too.
 */
import { vi } from 'vitest';
import type { IntegrationsApi } from '../services/integrationsApi';
import type { WorkApi } from '../services/workApi';
import type {
  Binding,
  Connection,
  ContainerDetail,
  GitHubIssueRow,
  SyncConflict,
} from '../types/integrations';
import type {
  Requirement,
  RequirementDetail,
  RequirementTrace,
  RequirementVersion,
  TaskSummary,
} from '../types/work';

function strictFake<T extends object>(name: string, overrides: Partial<T>): T {
  const handler: ProxyHandler<Partial<T>> = {
    get(target, prop: string) {
      if (prop in target) return target[prop as keyof T];
      const fn = vi.fn().mockRejectedValue(new Error(`${name}.${prop} not mocked`));
      (target as Record<string, unknown>)[prop] = fn;
      return fn;
    },
  };
  return new Proxy({ ...overrides }, handler) as T;
}

export const fakeWorkApi = (overrides: Partial<WorkApi> = {}): WorkApi => strictFake('work', overrides);
export const fakeIntegrationsApi = (overrides: Partial<IntegrationsApi> = {}): IntegrationsApi =>
  strictFake('integrations', overrides);

// ============================================================================================
// BEGIN requirements + integrations fixtures (v0.4 requirements/integrations frontend workstream)
// Namespaced as `reqFx` / `intFx` so they never collide with other workstreams' fixtures.
// ============================================================================================

const FX_AT = '2026-11-01T10:00:00.000Z';
const FX_PROJECT = 'prj_0123456789abcdef0123456789abcdef';

export const reqFx = {
  REQ_ID: 'req_01jf3q9x8z7y6w5v4t3s2r1q0p',
  TASK_ID: 'tsk_01jf3q9x8z7y6w5v4t3s2r1q0a',
  page: <T>(items: T[], next: string | null = null) => ({
    data: { items },
    pagination: { limit: 25, next_cursor: next },
  }),
  requirement: (overrides: Partial<Requirement> = {}): Requirement => ({
    requirement_id: reqFx.REQ_ID,
    project_id: FX_PROJECT,
    number: 3,
    key: 'REQ-3',
    title: 'Players can save progress',
    description: 'Progress is saved at each checkpoint.',
    business_justification: 'Players drop off when progress is lost.',
    acceptance_criteria: [{ id: 'ac1', text: 'Progress survives a reload' }],
    type: 'functional',
    priority: 'high',
    status: 'approved',
    version: 2,
    test_case_ids: [],
    defect_ids: [],
    repositories: ['acme/game'],
    created_at: FX_AT,
    created_by: 'owner@example.com',
    updated_at: FX_AT,
    updated_by: 'owner@example.com',
    ...overrides,
  }),
  taskSummary: (overrides: Partial<TaskSummary> = {}): TaskSummary => ({
    task_id: reqFx.TASK_ID,
    project_id: FX_PROJECT,
    key: 'TASK-12',
    number: 12,
    title: 'Implement checkpoint saves',
    type: 'feature',
    priority: 'high',
    status: 'in_development',
    assigned_developer: null,
    assigned_agent_id: null,
    milestone_id: null,
    labels: [],
    due_date: null,
    updated_at: FX_AT,
    ...overrides,
  }),
  detail: (overrides: Partial<RequirementDetail> = {}): RequirementDetail => ({
    ...reqFx.requirement(),
    tasks: [reqFx.taskSummary()],
    allowed_transitions: [
      { to: 'in_development', allowed: true },
      { to: 'rejected', allowed: true },
      { to: 'verified', allowed: false, reason: 'Linked tasks are not verified yet' },
    ],
    ...overrides,
  }),
  version: (overrides: Partial<RequirementVersion> = {}): RequirementVersion => ({
    requirement_id: reqFx.REQ_ID,
    version: 1,
    title: 'Players can save progress',
    description: 'Progress is saved.',
    business_justification: null,
    acceptance_criteria: [{ id: 'ac1', text: 'Progress survives a reload' }],
    type: 'functional',
    priority: 'medium',
    created_at: FX_AT,
    created_by: 'owner@example.com',
    ...overrides,
  }),
  trace: (overrides: Partial<RequirementTrace> = {}): RequirementTrace => ({
    requirement: {
      requirement_id: reqFx.REQ_ID,
      key: 'REQ-3',
      title: 'Players can save progress',
      type: 'functional',
      priority: 'high',
      status: 'approved',
      version: 2,
    },
    tasks: [
      {
        task: reqFx.taskSummary(),
        pull_requests: [{ repository: 'acme/game', number: 4, state: 'closed', merged: true }],
        automated: { passed: 10, failed: 0, reports: 1 },
        manual: { passed: 0, failed: 0, not_run: 2 },
        verified: false,
      },
    ],
    test_cases: [],
    defects: { open: 0, closed: 0 },
    verdict: 'in_progress',
    explanation: ['1 linked task is not verified yet; a merged pull request alone does not verify.'],
    ...overrides,
  }),
};

export const intFx = {
  CONNECTION_ID: 'int_01jf3q9x8z7y6w5v4t3s2r1q0p',
  BINDING_ID: 'bnd_01jf3q9x8z7y6w5v4t3s2r1q0p',
  CONFLICT_ID: 'cfl_01jf3q9x8z7y6w5v4t3s2r1q0p',
  connection: (overrides: Partial<Connection> = {}): Connection => ({
    connection_id: intFx.CONNECTION_ID,
    provider: 'trello',
    name: 'Team Trello',
    status: 'active',
    external_account: { id: 'mbr1', username: 'paul' },
    capabilities: ['read', 'webhooks', 'create_item', 'update_item', 'move_item', 'comment'],
    write_enabled: false,
    write_permissions: [],
    auto_sync: false,
    webhooks_enabled: true,
    token_expires_at: null,
    last_sync_at: null,
    last_error: null,
    created_at: FX_AT,
    created_by: 'owner@example.com',
    version: 1,
    ...overrides,
  }),
  binding: (overrides: Partial<Binding> = {}): Binding => ({
    binding_id: intFx.BINDING_ID,
    connection_id: intFx.CONNECTION_ID,
    container_id: 'board1',
    container_name: 'Game board',
    project_id: FX_PROJECT,
    list_status_map: {},
    label_priority_map: {},
    label_type_map: {},
    field_ownership: {
      title: 'external',
      description: 'external',
      status: 'none',
      due_date: 'external',
      labels: 'external',
      assignees: 'none',
    },
    status_sync_policy: 'none',
    allowed_move_lists: [],
    completion_lists: [],
    import_comments: true,
    import_members: true,
    webhook_id: null,
    last_sync: null,
    version: 3,
    ...overrides,
  }),
  container: (overrides: Partial<ContainerDetail> = {}): ContainerDetail => ({
    external_id: 'board1',
    name: 'Game board',
    url: 'https://trello.com/b/board1',
    closed: false,
    bound_project_id: FX_PROJECT,
    lists: [
      { id: 'list-todo', name: 'To do', closed: false },
      { id: 'list-done', name: 'Done', closed: false },
    ],
    labels: [{ id: 'lbl-red', name: 'Urgent', color: 'red' }],
    members: [],
    custom_fields: [],
    ...overrides,
  }),
  conflict: (overrides: Partial<SyncConflict> = {}): SyncConflict => ({
    conflict_id: intFx.CONFLICT_ID,
    connection_id: intFx.CONNECTION_ID,
    provider: 'trello',
    project_id: FX_PROJECT,
    task_id: reqFx.TASK_ID,
    task_key: 'TASK-12',
    external_id: 'card1',
    external_url: 'https://trello.com/c/card1',
    field: 'title',
    midnight_labs_value: 'Implement checkpoint saves',
    external_value: 'Checkpoint saves (v2)',
    status: 'open',
    resolution: null,
    detected_at: FX_AT,
    resolved_at: null,
    resolved_by: null,
    ...overrides,
  }),
  issue: (overrides: Partial<GitHubIssueRow> = {}): GitHubIssueRow => ({
    repo_id: 900001,
    repository: 'acme/game',
    number: 7,
    title: 'Jump is floaty',
    state: 'open',
    labels: ['bug'],
    url: 'https://github.com/acme/game/issues/7',
    updated_at: FX_AT,
    linked_task: null,
    ...overrides,
  }),
};
// END requirements + integrations fixtures

// ============================================================================================
// BEGIN task manager fixtures (v0.4 Task Manager UI workstream). Namespaced as `taskFx`.
// ============================================================================================
import type * as WorkTypes from '../types/work';

const TFX_AT = '2026-11-02T09:00:00.000Z';
const TFX_PROJECT = 'prj_0123456789abcdef0123456789abcdef';

export const taskFx = {
  TASK_ID: 'tsk_01jf3q9x8z7y6w5v4t3s2r1t01',
  TASK_ID_2: 'tsk_01jf3q9x8z7y6w5v4t3s2r1t02',
  MILESTONE_ID: 'ms_01jf3q9x8z7y6w5v4t3s2r1m01',
  page: <T>(items: T[], next: string | null = null) => ({
    data: { items },
    pagination: { limit: 25, next_cursor: next },
  }),
  task: (overrides: Partial<WorkTypes.Task> = {}): WorkTypes.Task => ({
    task_id: taskFx.TASK_ID,
    project_id: TFX_PROJECT,
    number: 1,
    key: 'TASK-1',
    title: 'Build the save system',
    description: 'Save at checkpoints.',
    acceptance_criteria: [{ id: 'ac1', text: 'Progress survives a reload', met: false, evidence: null }],
    type: 'feature',
    subsystem: null,
    component: null,
    priority: 'high',
    severity: null,
    status: 'ready_for_development',
    status_changed_at: TFX_AT,
    assigned_developer: null,
    assigned_agent_id: null,
    assigned_agent_group: null,
    repository: 'acme/game',
    target_branch: null,
    pull_requests: [],
    commits: [],
    issues: [],
    requirement_ids: [],
    defect_ids: [],
    test_case_ids: [],
    test_plan_ids: [],
    parent_task_id: null,
    labels: [],
    estimate_hours: null,
    actual_duration_seconds: null,
    milestone_id: null,
    due_date: null,
    external_refs: [],
    metadata: {},
    blocked_reason: null,
    created_at: TFX_AT,
    created_by: 'owner@example.com',
    updated_at: TFX_AT,
    updated_by: 'owner@example.com',
    version: 3,
    ...overrides,
  }),
  detail: (overrides: Partial<WorkTypes.TaskDetail> = {}): WorkTypes.TaskDetail => ({
    ...taskFx.task(),
    subtasks: [],
    dependencies: { prerequisites: [], dependents: [] },
    blocked_by: [],
    allowed_transitions: [
      { to: 'assigned', allowed: true },
      { to: 'in_development', allowed: true },
      { to: 'blocked', allowed: true },
      { to: 'cancelled', allowed: true },
    ],
    requirements: [],
    milestone: null,
    ...overrides,
  }),
  progress: (overrides: Partial<WorkTypes.MilestoneProgress> = {}): WorkTypes.MilestoneProgress => ({
    counts: {
      total: 0,
      open: 0,
      in_development: 0,
      blocked: 0,
      ready_for_qa: 0,
      verified: 0,
      completed: 0,
      cancelled: 0,
    },
    development_percent: null,
    verification_percent: null,
    outstanding_defects: 0,
    qa_progress: [],
    pull_requests: { open: 0, merged: 0, unknown: 0 },
    readiness: null,
    explanation: ['No tasks are assigned to this milestone yet, so no percentage can be computed.'],
    ...overrides,
  }),
  milestone: (overrides: Partial<WorkTypes.MilestoneWithProgress> = {}): WorkTypes.MilestoneWithProgress => ({
    milestone_id: taskFx.MILESTONE_ID,
    project_id: TFX_PROJECT,
    key: 'MS-1',
    name: 'Beta release',
    description: null,
    target_date: '2027-01-15',
    status: 'active',
    requirement_ids: [],
    test_plan_ids: [],
    depends_on: [],
    completion_criteria: [],
    release_candidate_id: null,
    version: 1,
    created_at: TFX_AT,
    updated_at: TFX_AT,
    progress: taskFx.progress(),
    ...overrides,
  }),
  milestoneDetail: (overrides: Partial<WorkTypes.MilestoneDetail> = {}): WorkTypes.MilestoneDetail => ({
    ...taskFx.milestone(),
    tasks: [],
    requirements: [],
    ...overrides,
  }),
  overview: (overrides: Partial<WorkTypes.WorkOverview> = {}): WorkTypes.WorkOverview => ({
    open: 12,
    ready_for_development: 3,
    assigned: 2,
    in_development: 4,
    blocked: 1,
    code_review: 1,
    ready_for_qa: 2,
    qa_failed: 1,
    verified: 5,
    sync_failures: 0,
    requirements: { total: 4, verified: 1, with_tasks: 3, coverage_percent: 75 },
    milestones: [],
    links: {},
    ...overrides,
  }),
  settings: (overrides: Partial<WorkTypes.WorkSettings> = {}): WorkTypes.WorkSettings => ({
    project_id: TFX_PROJECT,
    version: 1,
    require_verification_before_completion: true,
    allow_dependency_override: false,
    disabled_transitions: [],
    require_acceptance_criteria_for_qa: true,
    wip_limits: {},
    subsystems: [],
    components: [],
    updated_at: null,
    updated_by: null,
    ...overrides,
  }),
};
// END task manager fixtures
