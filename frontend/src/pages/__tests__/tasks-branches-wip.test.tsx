import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { WorkApi } from '../../services/workApi';
import type {
  AccountWipStatus,
  ProjectBranchesView,
  ProjectWipStatus,
  TaskBranchesView,
} from '../../types/branches';
import type { TaskDetail } from '../../types/work';
import {
  JOB_ID,
  TASK_ID as JOB_TASK_ID,
  fakeOrchestratorApi,
  sampleExecutionSettings,
  sampleJob,
  sampleJobHistory,
} from '../../test/orchestratorFixtures';
import { PROJECT_ID, sampleProjectOverview } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { fakeWorkApi, taskFx } from '../../test/workFixtures';

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

const DETAIL = `/tasks/${taskFx.TASK_ID}?project=${PROJECT_ID}`;

const branchesView = (overrides: Partial<TaskBranchesView> = {}): TaskBranchesView => ({
  task_id: taskFx.TASK_ID,
  key: 'TASK-1',
  repository: 'acme/game',
  target_branch: null,
  version: 4,
  items: [
    {
      repository: 'acme/game',
      branch: 'feature/save-system',
      base_branch: 'main',
      worktree_id: 'wt_save',
      job_ids: [JOB_ID],
      source: 'job',
      added_at: '2026-12-01T10:00:00.000Z',
      jobs: [
        {
          job_id: JOB_ID,
          status: 'completed',
          active: false,
          approved: true,
          uncommitted_files: 2,
          commits: [{ repository: 'acme/game', sha: 'abcdef1234567' }],
          pull_requests: [{ repository: 'acme/game', number: 9 }],
        },
      ],
      commits: [{ repository: 'acme/game', sha: 'abcdef1234567' }],
      pull_requests: [{ repository: 'acme/game', number: 9 }],
      task_commits: [],
    },
  ],
  jobs: [],
  warnings: [
    {
      code: 'job_uncommitted_changes',
      severity: 'warning',
      message: `Job ${JOB_ID} completed with 2 uncommitted file(s) in its worktree; the changes were not discarded.`,
      task_ids: [taskFx.TASK_ID],
      job_ids: [JOB_ID],
    },
  ],
  ...overrides,
});

function detailWork(task: TaskDetail, extra: Partial<WorkApi> = {}): Partial<WorkApi> {
  return {
    getTask: vi.fn().mockResolvedValue(task),
    listTaskHistory: vi.fn().mockResolvedValue(taskFx.page([])),
    listComments: vi.fn().mockResolvedValue(taskFx.page([])),
    getTaskGitHub: vi.fn().mockResolvedValue({
      linked: { pull_requests: [], commits: [], issues: [] },
      detected: { pull_requests: [], commits: [], branches: [] },
      repositories_synced: true,
    }),
    getTaskBranches: vi.fn().mockResolvedValue(branchesView()),
    ...extra,
  };
}

async function renderDetail(task: TaskDetail, extra: Partial<WorkApi> = {}) {
  const work = detailWork(task, extra);
  renderApp(DETAIL, { auth: await signedInMockAuth(), api: fakeApi({ work: fakeWorkApi(work) }) });
  return work;
}

describe('Task branches panel', () => {
  it('lists branches with worktree, jobs, commits, pull requests and warnings', async () => {
    await renderDetail(taskFx.detail({ version: 4 }));
    const list = await screen.findByTestId('task-branches');
    expect(within(list).getByText('feature/save-system')).toBeInTheDocument();
    expect(within(list).getByText('wt_save')).toBeInTheDocument();
    expect(within(list).getByRole('link', { name: JOB_ID })).toHaveAttribute(
      'href',
      `/orchestrator/jobs/${JOB_ID}`,
    );
    expect(within(list).getByText(/2 uncommitted file\(s\)/)).toBeInTheDocument();
    expect(within(list).getByText(/acme\/game#9/)).toBeInTheDocument();
    expect(screen.getByTestId('branch-warnings')).toHaveTextContent('the changes were not discarded');
  });

  it('adds a branch with the task version and reloads the task', async () => {
    const addTaskBranch = vi.fn().mockResolvedValue(branchesView());
    const work = await renderDetail(taskFx.detail({ version: 4, repository: 'acme/game' }), {
      addTaskBranch,
    });
    await screen.findByTestId('task-branches');
    const form = screen.getByRole('form', { name: 'Add a branch' });
    await userEvent.type(within(form).getByLabelText('Branch'), 'fix/load');
    await userEvent.type(within(form).getByLabelText('Base branch (optional)'), 'main');
    await userEvent.click(within(form).getByRole('button', { name: 'Add branch' }));
    await waitFor(() =>
      expect(addTaskBranch).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, {
        repository: 'acme/game',
        branch: 'fix/load',
        base_branch: 'main',
        expected_version: 4,
      }),
    );
    expect(await screen.findByText('Branch fix/load associated.')).toBeInTheDocument();
    await waitFor(() => expect(work.getTask).toHaveBeenCalledTimes(2));
  });

  it('removes a branch and imports branches detected on GitHub', async () => {
    const removeTaskBranch = vi.fn().mockResolvedValue(branchesView({ items: [] }));
    const syncTaskBranchesFromGitHub = vi.fn().mockResolvedValue(branchesView({ added: 2 }));
    await renderDetail(taskFx.detail({ version: 4 }), { removeTaskBranch, syncTaskBranchesFromGitHub });
    await userEvent.click(await screen.findByRole('button', { name: 'Remove branch feature/save-system' }));
    await waitFor(() =>
      expect(removeTaskBranch).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, {
        repository: 'acme/game',
        branch: 'feature/save-system',
        expected_version: 4,
      }),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Import branches detected on GitHub' }));
    expect(await screen.findByText('Imported 2 branch(es) detected on GitHub.')).toBeInTheDocument();
  });

  it('explains a WIP limit and a version conflict on branch edits', async () => {
    const addTaskBranch = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'version_conflict', 'The task was changed by someone else.'));
    await renderDetail(taskFx.detail({ version: 4, repository: 'acme/game' }), { addTaskBranch });
    const form = await screen.findByRole('form', { name: 'Add a branch' });
    await userEvent.type(within(form).getByLabelText('Branch'), 'x');
    await userEvent.click(within(form).getByRole('button', { name: 'Add branch' }));
    expect(await screen.findByText(/Someone else changed this task/)).toBeInTheDocument();
  });
});

describe('WIP limits in the task workflow', () => {
  it('offers an override with a reason when a move would exceed a limit', async () => {
    const message = 'WIP limit reached: The in development stage allows 1 tasks (1 now).';
    const task = taskFx.detail({
      status: 'ready_for_development',
      version: 4,
      allowed_transitions: [
        {
          to: 'in_development',
          allowed: false,
          reason: message,
          override_possible: true,
          wip_limited: true,
          wip: [{ scope: 'stage', ref: 'in_development', limit: 1, current: 1, message }],
        },
      ],
    });
    const transitionTask = vi.fn().mockResolvedValue({ ...task, status: 'in_development', version: 5 });
    await renderDetail(task, { transitionTask });
    await userEvent.selectOptions(await screen.findByLabelText('New status'), 'in_development');
    expect(screen.getByTestId('transition-reason')).toHaveTextContent(message);
    expect(screen.getByTestId('transition-wip')).toHaveTextContent(/override it with a reason/);
    const submit = screen.getByRole('button', { name: 'Override and change status' });
    expect(submit).toBeDisabled();
    await userEvent.click(screen.getByRole('checkbox', { name: /Override this check/ }));
    await userEvent.type(screen.getByLabelText('Reason (required)'), 'Production hotfix');
    await userEvent.click(submit);
    await waitFor(() =>
      expect(transitionTask).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, {
        to: 'in_development',
        reason: 'Production hotfix',
        override: true,
        expected_version: 4,
      }),
    );
  });

  it('shows the 409 wip_limit_reached message when a limit was reached meanwhile', async () => {
    const task = taskFx.detail({
      status: 'ready_for_development',
      allowed_transitions: [{ to: 'in_development', allowed: true }],
    });
    const transitionTask = vi
      .fn()
      .mockRejectedValue(
        new ApiError(
          409,
          'wip_limit_reached',
          'WIP limit reached: The project allows 3 tasks in progress (3 now).',
        ),
      );
    await renderDetail(task, { transitionTask });
    await userEvent.selectOptions(await screen.findByLabelText('New status'), 'in_development');
    await userEvent.click(screen.getByRole('button', { name: 'Change status' }));
    expect(await screen.findByText('A work-in-progress limit is reached.')).toBeInTheDocument();
    expect(screen.getByText(/The project allows 3 tasks in progress \(3 now\)/)).toBeInTheDocument();
  });
});

const wipStatus = (overrides: Partial<ProjectWipStatus> = {}): ProjectWipStatus => ({
  project_id: PROJECT_ID,
  allow_wip_override: false,
  wip_statuses: ['assigned', 'in_development', 'code_review', 'integration'],
  limits: [
    {
      scope: 'stage',
      ref: 'in_development',
      limit: 2,
      current: 2,
      at_limit: true,
      unit: 'tasks',
      counted_from: 'count_item',
      members: [],
    },
    {
      scope: 'group',
      ref: 'backend',
      limit: 3,
      current: 1,
      at_limit: false,
      unit: 'tasks in progress',
      counted_from: 'computed',
      members: [],
    },
  ],
  account_limits: { hosts: 0, agents: 0, agent_profiles: 0 },
  ...overrides,
});

const accountWip = (): AccountWipStatus => ({
  settings: { hosts: { hst_01jf3q9x8z7y6w5v4t3s2r1h01: 2 }, agents: {}, agent_profiles: {}, version: 3 },
  limits: [
    {
      scope: 'host',
      ref: 'hst_01jf3q9x8z7y6w5v4t3s2r1h01',
      name: 'Studio',
      limit: 2,
      current: 1,
      at_limit: false,
      unit: 'active jobs',
      counted_from: 'count_item',
      members: [],
    },
  ],
});

describe('Workflow settings: WIP limits', () => {
  async function openSettings(extra: Partial<WorkApi> = {}) {
    const work: Partial<WorkApi> = {
      getSettings: vi.fn().mockResolvedValue({
        project_id: PROJECT_ID,
        version: 2,
        require_verification_before_completion: true,
        allow_dependency_override: false,
        disabled_transitions: [],
        require_acceptance_criteria_for_qa: true,
        wip_limits: { in_development: 2 },
        project_wip_limit: null,
        allow_wip_override: false,
        capability_groups: [{ name: 'backend', capability: 'python', agent_ids: [], wip_limit: 3 }],
        subsystems: [],
        components: [],
      }),
      getAccountWip: vi.fn().mockResolvedValue(accountWip()),
      ...extra,
    };
    renderApp(`/tasks/settings?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ work: fakeWorkApi(work) }),
    });
    return work;
  }

  it('saves the project limit, override policy and capability groups', async () => {
    const updateSettings = vi.fn().mockImplementation(async (_p, patch) => ({ ...patch, version: 3 }));
    await openSettings({ updateSettings });
    await userEvent.type(await screen.findByLabelText('Tasks in progress in the project'), '5');
    await userEvent.click(screen.getByRole('checkbox', { name: /Allow users to override WIP limits/ }));
    expect(screen.getAllByTestId('capability-group')).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: 'Add capability group' }));
    const rows = screen.getAllByTestId('capability-group');
    await userEvent.type(within(rows[1]).getByLabelText('Group name'), 'review');
    await userEvent.type(
      within(rows[1]).getByLabelText('Agent ids (optional)'),
      'agt_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    );
    await userEvent.type(within(rows[1]).getByLabelText('WIP limit'), '1');
    await userEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    await waitFor(() => expect(updateSettings).toHaveBeenCalled());
    const patch = updateSettings.mock.calls[0][1];
    expect(patch.project_wip_limit).toBe(5);
    expect(patch.allow_wip_override).toBe(true);
    expect(patch.wip_limits).toEqual({ in_development: 2 });
    expect(patch.capability_groups).toEqual([
      { name: 'backend', capability: 'python', agent_ids: [], wip_limit: 3 },
      { name: 'review', capability: null, agent_ids: ['agt_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'], wip_limit: 1 },
    ]);
  });

  it('rejects a group without a tag or agent and limits below 1', async () => {
    const updateSettings = vi.fn();
    await openSettings({ updateSettings });
    await userEvent.click(await screen.findByRole('button', { name: 'Add capability group' }));
    const rows = screen.getAllByTestId('capability-group');
    await userEvent.type(within(rows[1]).getByLabelText('Group name'), 'empty');
    expect(screen.getByText(/every capability group needs a tag or an agent/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save settings' })).toBeDisabled();
  });

  it('edits account-wide limits with their current usage', async () => {
    const updateWipSettings = vi.fn().mockResolvedValue(accountWip().settings);
    await openSettings({ updateWipSettings });
    const section = await screen.findByTestId('account-wip');
    expect(within(section).getByText('Host: Studio: 1 / 2')).toBeInTheDocument();
    await userEvent.click(within(section).getByRole('button', { name: 'Add limit' }));
    const rows = within(section).getAllByTestId('account-wip-row');
    await userEvent.selectOptions(within(rows[1]).getByLabelText('Applies to'), 'agents');
    await userEvent.type(within(rows[1]).getByLabelText('Id'), 'agt_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa');
    await userEvent.type(within(rows[1]).getByLabelText('Limit'), '1');
    await userEvent.click(within(section).getByRole('button', { name: 'Save account limits' }));
    await waitFor(() =>
      expect(updateWipSettings).toHaveBeenCalledWith({
        hosts: { hst_01jf3q9x8z7y6w5v4t3s2r1h01: 2 },
        agents: { agt_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa: 1 },
        agent_profiles: {},
        expected_version: 3,
      }),
    );
    expect(await screen.findByText('Account-wide WIP limits saved.')).toBeInTheDocument();
  });
});

const projectBranches = (): ProjectBranchesView => ({
  project_id: PROJECT_ID,
  items: [
    {
      repository: 'acme/app',
      branch: 'feature/shared',
      base_branches: ['main'],
      worktree_ids: [],
      tasks: [
        {
          task_id: taskFx.TASK_ID,
          key: 'TASK-1',
          title: 'Save',
          status: 'in_development',
          source: 'user',
        },
        {
          task_id: taskFx.TASK_ID_2,
          key: 'TASK-2',
          title: 'Load',
          status: 'in_development',
          source: 'job',
        },
      ],
      jobs: [],
      warnings: [
        {
          code: 'branch_multiple_agents',
          severity: 'warning',
          message: '2 agents are assigned to the development branch feature/shared in acme/app.',
          repository: 'acme/app',
          branch: 'feature/shared',
          task_ids: [taskFx.TASK_ID, taskFx.TASK_ID_2],
          job_ids: [],
        },
      ],
    },
  ],
  warnings: [
    {
      code: 'branch_multiple_agents',
      severity: 'warning',
      message: '2 agents are assigned to the development branch feature/shared in acme/app.',
      repository: 'acme/app',
      branch: 'feature/shared',
      task_ids: [taskFx.TASK_ID, taskFx.TASK_ID_2],
      job_ids: [],
    },
  ],
  warning_counts: { branch_multiple_agents: 1 },
  tasks_with_branches: 2,
});

describe('Project manager and GitHub views', () => {
  it('shows WIP usage and the branch warning summary on the overview', async () => {
    const work = fakeWorkApi({
      getProjectWip: vi.fn().mockResolvedValue(wipStatus()),
      getProjectBranches: vi.fn().mockResolvedValue(projectBranches()),
    });
    renderApp(`/projects/${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ work, getProjectOverview: vi.fn().mockResolvedValue(sampleProjectOverview()) }),
    });
    const wip = await screen.findByTestId('wip-status');
    expect(within(wip).getByText('Stage: in development: 2 / 2 (at limit)')).toBeInTheDocument();
    expect(within(wip).getByText('Capability group (tasks): backend: 1 / 3')).toBeInTheDocument();
    const summary = await screen.findByTestId('project-branch-summary');
    expect(summary).toHaveTextContent('2 task(s) have associated branches across 1 branch(es).');
    expect(summary).toHaveTextContent('Several agents on one branch: 1');
  });

  it('maps branches to tasks on the project Branches tab', async () => {
    const work = fakeWorkApi({ getProjectBranches: vi.fn().mockResolvedValue(projectBranches()) });
    renderApp(`/projects/${PROJECT_ID}/branches`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ work, getProjectOverview: vi.fn().mockResolvedValue(sampleProjectOverview()) }),
    });
    const panel = await screen.findByTestId('project-task-branches');
    expect(await within(panel).findByText('feature/shared')).toBeInTheDocument();
    expect(within(panel).getByRole('link', { name: 'TASK-2' })).toHaveAttribute(
      'href',
      `/tasks/${taskFx.TASK_ID_2}?project=${PROJECT_ID}`,
    );
    expect(within(panel).getByTestId('project-branch-warnings')).toHaveTextContent('2 agents are assigned');
  });

  it('stays quiet when branch data is unavailable', async () => {
    renderApp(`/projects/${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ getProjectOverview: vi.fn().mockResolvedValue(sampleProjectOverview()) }),
    });
    await screen.findByRole('heading', { name: 'Needs attention' });
    expect(screen.queryByTestId('wip-status')).toBeNull();
    expect(screen.queryByTestId('project-branch-summary')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('Orchestrator job ↔ task branch', () => {
  async function openJob(view: TaskBranchesView) {
    const api = fakeApi({
      work: fakeWorkApi({
        getTask: vi.fn().mockRejectedValue(new ApiError(503, 'unavailable', 'later')),
        getTaskGitHub: vi.fn().mockRejectedValue(new ApiError(503, 'unavailable', 'later')),
        getTaskBranches: vi.fn().mockResolvedValue(view),
      }),
      orchestrator: fakeOrchestratorApi({
        getJob: vi.fn().mockResolvedValue(sampleJob({ status: 'completed' })),
        getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings({ remote_execution_enabled: true })),
        getJobHistory: vi.fn().mockResolvedValue(sampleJobHistory()),
        listJobEvents: vi.fn().mockResolvedValue({ items: [], after: null, complete: true }),
      }),
    });
    renderApp(`/orchestrator/jobs/${JOB_ID}`, { auth: await signedInMockAuth(), api });
    return screen.findByTestId('job-task-branch');
  }

  it('shows the task branch the job works on and the warnings about the job', async () => {
    const view = branchesView({
      task_id: JOB_TASK_ID,
      key: 'TASK-7',
      items: [{ ...branchesView().items[0], repository: 'acme/app', branch: 'task/TASK-7' }],
    });
    const section = await openJob(view);
    expect(await within(section).findByText('task/TASK-7')).toBeInTheDocument();
    expect(within(section).getByRole('link', { name: 'TASK-7' })).toHaveAttribute(
      'href',
      `/tasks/${JOB_TASK_ID}?project=${PROJECT_ID}`,
    );
    expect(within(section).getByTestId('job-branch-warnings')).toHaveTextContent('uncommitted file(s)');
  });

  it('says when the job branch is not associated with the task', async () => {
    const section = await openJob(
      branchesView({
        key: 'TASK-7',
        items: [{ ...branchesView().items[0], job_ids: [] }],
        warnings: [],
      }),
    );
    expect(
      await within(section).findByText(/The job's target branch task\/TASK-7 is not associated with TASK-7/),
    ).toBeInTheDocument();
  });
});
