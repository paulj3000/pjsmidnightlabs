import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { WorkApi } from '../../services/workApi';
import type { TaskDetail } from '../../types/work';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { fakeWorkApi, taskFx } from '../../test/workFixtures';

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

const DETAIL = `/tasks/${taskFx.TASK_ID}?project=${PROJECT_ID}`;

function detailWork(task: TaskDetail, extra: Partial<WorkApi> = {}): Partial<WorkApi> {
  return {
    getTask: vi.fn().mockResolvedValue(task),
    listTaskHistory: vi.fn().mockResolvedValue(
      taskFx.page([
        {
          history_id: 'h1',
          type: 'transition',
          from: 'backlog',
          to: 'ready_for_development',
          reason: 'Planned',
          actor: 'owner@example.com',
          actor_type: 'user',
          at: '2026-11-02T09:00:00.000Z',
        },
      ]),
    ),
    listComments: vi.fn().mockResolvedValue(taskFx.page([])),
    getTaskGitHub: vi.fn().mockResolvedValue({
      linked: { pull_requests: [], commits: [], issues: [] },
      detected: {
        pull_requests: [{ repository: 'acme/game', number: 8, title: 'TASK-1 save system' }],
        commits: [],
        branches: [],
      },
      repositories_synced: true,
    }),
    ...extra,
  };
}

async function renderDetail(task: TaskDetail, extra: Partial<WorkApi> = {}, path = DETAIL) {
  const work = detailWork(task, extra);
  renderApp(path, { auth: await signedInMockAuth(), api: fakeApi({ work: fakeWorkApi(work) }) });
  return work;
}

describe('Task detail', () => {
  it('shows every field as text and the history timeline', async () => {
    await renderDetail(taskFx.detail({ description: 'Line one\n<b>not bold</b>', labels: ['save'] }));
    expect(await screen.findByTestId('task-title')).toHaveTextContent('Build the save system');
    expect(screen.getByText(/<b>not bold<\/b>/)).toBeInTheDocument();
    expect(document.querySelector('b')).toBeNull();
    expect(
      await screen.findByText('Changed status from Backlog to Ready for development'),
    ).toBeInTheDocument();
    expect(screen.getByText('Reason: Planned')).toBeInTheDocument();
  });

  it('requires an override confirmation and a reason when the API offers an override', async () => {
    const user = userEvent.setup();
    const transitionTask = vi.fn().mockResolvedValue(taskFx.detail({ status: 'in_development', version: 4 }));
    await renderDetail(
      taskFx.detail({
        allowed_transitions: [
          {
            to: 'in_development',
            allowed: false,
            override_possible: true,
            reason: 'TASK-2 is not finished.',
          },
          { to: 'verified', allowed: false, reason: 'Not allowed from Ready for development.' },
          { to: 'cancelled', allowed: true },
        ],
      }),
      { transitionTask },
    );
    const select = await screen.findByLabelText('New status');
    expect(within(select).getByRole('option', { name: /Verified/ })).toBeDisabled();
    await user.selectOptions(select, 'in_development');
    expect(screen.getByTestId('transition-reason')).toHaveTextContent('TASK-2 is not finished.');
    const submit = screen.getByRole('button', { name: 'Override and change status' });
    expect(submit).toBeDisabled();
    await user.click(screen.getByRole('checkbox', { name: /Override this check/ }));
    expect(submit).toBeDisabled(); // reason still missing
    await user.type(screen.getByLabelText('Reason (required)'), 'Hotfix for launch');
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(transitionTask).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, {
      to: 'in_development',
      reason: 'Hotfix for launch',
      override: true,
      expected_version: 3,
    });
    expect(await screen.findByText('Status changed to In development.')).toBeInTheDocument();
  });

  it('explains a version conflict on a transition and offers a reload', async () => {
    const user = userEvent.setup();
    const work = await renderDetail(taskFx.detail(), {
      transitionTask: vi.fn().mockRejectedValue(new ApiError(409, 'version_conflict', 'Version mismatch.')),
    });
    await user.selectOptions(await screen.findByLabelText('New status'), 'cancelled');
    await user.click(screen.getByRole('button', { name: 'Change status' }));
    expect(await screen.findByText(/Someone else changed this task/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reload latest' }));
    await waitFor(() => expect(work.getTask).toHaveBeenCalledTimes(2));
  });

  it('shows the cycle error when a dependency would close a cycle', async () => {
    const user = userEvent.setup();
    const addDependency = vi
      .fn()
      .mockRejectedValue(
        new ApiError(409, 'dependency_cycle', 'Dependency cycle: TASK-1 → TASK-2 → TASK-1.'),
      );
    const listTasks = vi
      .fn()
      .mockResolvedValue(
        taskFx.page([
          taskFx.task(),
          taskFx.task({ task_id: taskFx.TASK_ID_2, key: 'TASK-2', number: 2, title: 'Second task' }),
        ]),
      );
    await renderDetail(taskFx.detail(), { addDependency, listTasks });
    await user.type(await screen.findByLabelText('Find task'), 'TASK-2');
    await user.click(screen.getByRole('button', { name: 'Find' }));
    expect(listTasks).toHaveBeenCalledWith(PROJECT_ID, { q: 'TASK-2', limit: 10 });
    // The task itself is never offered as its own dependency.
    expect(screen.queryByRole('button', { name: 'Add TASK-1 as dependency' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Add TASK-2 as dependency' }));
    expect(addDependency).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, {
      task_id: taskFx.TASK_ID_2,
      project_id: undefined,
      type: 'prerequisite',
    });
    const alert = await screen.findByText('That dependency would create a cycle.');
    expect(alert.closest('[role="alert"]')).toHaveTextContent('TASK-1 → TASK-2 → TASK-1');
  });

  it('lists prerequisites with satisfied state and removes one', async () => {
    const user = userEvent.setup();
    const removeDependency = vi.fn().mockResolvedValue({ deleted: true });
    const prereq = {
      ...taskFx.task({
        task_id: taskFx.TASK_ID_2,
        key: 'TASK-2',
        title: 'Second task',
        status: 'in_development',
      }),
    };
    const work = await renderDetail(
      taskFx.detail({
        dependencies: {
          prerequisites: [{ task: prereq, type: 'prerequisite', cross_project: true, satisfied: false }],
          dependents: [],
        },
        blocked_by: [prereq],
      }),
      { removeDependency },
    );
    const dep = await screen.findByTestId('dependency');
    expect(dep).toHaveTextContent('Not satisfied');
    expect(dep).toHaveTextContent('Other project');
    expect(screen.getByTestId('blocked-by')).toHaveTextContent('Waiting on TASK-2');
    await user.click(within(dep).getByRole('button', { name: 'Remove dependency on TASK-2' }));
    expect(removeDependency).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, taskFx.TASK_ID_2);
    await waitFor(() => expect(work.getTask).toHaveBeenCalledTimes(2));
  });

  it('records acceptance criterion evidence with the task version', async () => {
    const user = userEvent.setup();
    const updateTask = vi.fn().mockResolvedValue(taskFx.detail({ version: 4 }));
    await renderDetail(taskFx.detail(), { updateTask });
    await user.click(
      await screen.findByRole('button', { name: 'Edit criterion: Progress survives a reload' }),
    );
    await user.click(screen.getByRole('checkbox', { name: 'Met' }));
    const save = screen.getByRole('button', { name: 'Save criterion' });
    expect(save).toBeDisabled(); // evidence required
    await user.selectOptions(screen.getByLabelText('Evidence (required)'), 'qa_execution');
    await user.type(screen.getByLabelText('Evidence id'), 'exe_123');
    await user.click(save);
    expect(updateTask).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, {
      acceptance_criteria: [
        {
          id: 'ac1',
          text: 'Progress survives a reload',
          met: true,
          evidence: { kind: 'qa_execution', ref: 'exe_123', note: null },
        },
      ],
      expected_version: 3,
    });
  });

  it('links a detected pull request only when the user asks', async () => {
    const user = userEvent.setup();
    const updateTask = vi.fn().mockResolvedValue(taskFx.detail({ version: 4 }));
    await renderDetail(taskFx.detail(), { updateTask });
    const detected = await screen.findByTestId('github-detected');
    expect(updateTask).not.toHaveBeenCalled();
    await user.click(within(detected).getByRole('button', { name: 'Link pull request acme/game#8' }));
    expect(updateTask).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, {
      pull_requests: [{ repository: 'acme/game', number: 8 }],
      expected_version: 3,
    });
  });

  it('shows a copyable issue draft and the retest recommendation for defect tasks', async () => {
    const user = userEvent.setup();
    const requestRetest = vi.fn().mockResolvedValue({ recommend: true, reasons: [], defects: [] });
    await renderDetail(taskFx.detail({ defect_ids: ['def_1'], status: 'ready_for_qa' }), {
      getTaskIssueDraft: vi.fn().mockResolvedValue({
        title: 'TASK-1 Build the save system',
        body: 'Body <script>x</script>',
        labels: ['feature'],
        repository: 'acme/game',
        new_issue_url: 'https://github.com/acme/game/issues/new?title=x',
      }),
      getRetestRecommendation: vi.fn().mockResolvedValue({
        recommend: true,
        reasons: ['Linked pull request acme/game#8 was merged.'],
        defects: [{ defect_id: 'def_1', key: 'DEF-1', status: 'fixed' }],
      }),
      requestRetest,
    });
    expect(await screen.findByTestId('retest-recommendation')).toHaveTextContent('recommended');
    expect(screen.getByText('Linked pull request acme/game#8 was merged.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request retest' }));
    expect(requestRetest).toHaveBeenCalledWith(PROJECT_ID, taskFx.TASK_ID, { note: undefined });

    await user.click(screen.getByRole('button', { name: 'Prepare issue draft' }));
    const draft = await screen.findByTestId('issue-draft');
    expect(within(draft).getByLabelText('Body')).toHaveValue('Body <script>x</script>');
    expect(within(draft).getByRole('link', { name: /Open a new issue in acme\/game/ })).toHaveAttribute(
      'href',
      'https://github.com/acme/game/issues/new?title=x',
    );
    expect(document.querySelector('script')).toBeNull();
  });

  it('renders a script-like title as text', async () => {
    const evil = '<script>alert("x")</script><img src=x onerror=alert(1)>';
    await renderDetail(taskFx.detail({ title: evil, blocked_reason: evil, status: 'blocked' }));
    expect(await screen.findByTestId('task-title')).toHaveTextContent(evil);
    expect(document.querySelector('script')).toBeNull();
    expect(document.querySelector('img[src="x"]')).toBeNull();
  });
});

describe('Task form', () => {
  it('creates a task with acceptance criteria and a parent', async () => {
    const user = userEvent.setup();
    const createTask = vi.fn().mockResolvedValue(taskFx.task());
    renderApp(`/tasks/new?project=${PROJECT_ID}&parent=${taskFx.TASK_ID_2}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          createTask,
          listMilestones: vi.fn().mockResolvedValue(taskFx.page([])),
          getTask: vi.fn().mockReturnValue(new Promise(() => undefined)),
        }),
      }),
    });
    await user.type(await screen.findByLabelText('Title'), 'New thing');
    await user.type(screen.getByLabelText('Acceptance criteria'), 'First{enter}Second');
    await user.type(screen.getByLabelText('Labels'), 'ui, save');
    await user.click(screen.getByRole('button', { name: 'Create task' }));
    expect(createTask).toHaveBeenCalledWith(
      PROJECT_ID,
      expect.objectContaining({
        title: 'New thing',
        labels: ['ui', 'save'],
        parent_task_id: taskFx.TASK_ID_2,
        acceptance_criteria: [{ text: 'First' }, { text: 'Second' }],
      }),
    );
  });

  it('sends expected_version on edit and explains a conflict', async () => {
    const user = userEvent.setup();
    const getTask = vi.fn().mockResolvedValue(taskFx.detail());
    const updateTask = vi.fn().mockRejectedValue(new ApiError(409, 'version_conflict', 'Version mismatch.'));
    renderApp(`/tasks/${taskFx.TASK_ID}/edit?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          getTask,
          updateTask,
          listMilestones: vi.fn().mockResolvedValue(taskFx.page([])),
        }),
      }),
    });
    const title = await screen.findByLabelText('Title');
    await user.clear(title);
    await user.type(title, 'Renamed');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(updateTask).toHaveBeenCalledWith(
      PROJECT_ID,
      taskFx.TASK_ID,
      expect.objectContaining({
        title: 'Renamed',
        expected_version: 3,
        acceptance_criteria: [{ id: 'ac1', text: 'Progress survives a reload', met: false, evidence: null }],
      }),
    );
    expect(await screen.findByText(/Someone else changed this task/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reload latest' }));
    await waitFor(() => expect(getTask).toHaveBeenCalledTimes(2));
  });
});

describe('Milestones', () => {
  it('never shows a percentage when the API returns null', async () => {
    renderApp(`/tasks/milestones/${taskFx.MILESTONE_ID}?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          getMilestone: vi.fn().mockResolvedValue(taskFx.milestoneDetail({ release_candidate_id: 'rc_1' })),
        }),
      }),
    });
    const progress = await screen.findByTestId('milestone-progress');
    expect(within(progress).getAllByText('Not enough data')).toHaveLength(2);
    expect(progress).not.toHaveTextContent(/\b0%/);
    expect(within(progress).queryByRole('progressbar')).toBeNull();
    expect(screen.getByTestId('progress-explanation')).toHaveTextContent('no percentage can be computed');
    expect(screen.getByRole('link', { name: 'Open release readiness' })).toHaveAttribute(
      'href',
      `/qa/readiness/rc_1?project=${PROJECT_ID}`,
    );
  });

  it('shows computed percentages with a progress bar', async () => {
    renderApp(`/tasks/milestones?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          listMilestones: vi.fn().mockResolvedValue(
            taskFx.page([
              taskFx.milestone({
                progress: taskFx.progress({ development_percent: 40, verification_percent: 0 }),
              }),
            ]),
          ),
        }),
      }),
    });
    const row = await screen.findByTestId('milestone-row');
    expect(row).toHaveTextContent('40%');
    expect(row).toHaveTextContent('0%');
    expect(within(row).getAllByRole('progressbar')).toHaveLength(2);
  });

  it('creates a milestone', async () => {
    const user = userEvent.setup();
    const createMilestone = vi.fn().mockResolvedValue(taskFx.milestone());
    renderApp(`/tasks/milestones?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          listMilestones: vi.fn().mockResolvedValue(taskFx.page([])),
          createMilestone,
          getMilestone: vi.fn().mockReturnValue(new Promise(() => undefined)),
        }),
      }),
    });
    await user.click(await screen.findByRole('button', { name: 'New milestone' }));
    await user.type(screen.getByLabelText('Name'), 'Beta');
    await user.click(screen.getByRole('button', { name: 'Create milestone' }));
    expect(createMilestone).toHaveBeenCalledWith(
      PROJECT_ID,
      expect.objectContaining({ name: 'Beta', status: 'planned' }),
    );
  });
});

describe('Dependencies and settings', () => {
  it('renders the dependency graph as a nested, cycle-safe list', async () => {
    const a = { ...taskFx.task(), cross_project: false };
    const b = {
      ...taskFx.task({ task_id: taskFx.TASK_ID_2, key: 'TASK-2', title: 'Second task' }),
      cross_project: true,
    };
    renderApp(`/tasks/dependencies?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({
          getDependencyGraph: vi.fn().mockResolvedValue({
            nodes: [a, b],
            edges: [
              { from: b.task_id, to: a.task_id, type: 'prerequisite', satisfied: false },
              // A pathological gating cycle (the API rejects these) must still render finitely.
              { from: a.task_id, to: b.task_id, type: 'blocks', satisfied: true },
            ],
          }),
        }),
      }),
    });
    expect(await screen.findByTestId('graph-summary')).toHaveTextContent(
      '2 tasks · 2 dependencies · 1 not yet satisfied',
    );
    expect(screen.getAllByTestId('graph-edge')).toHaveLength(2);
    expect(screen.getAllByText('Already shown above (cycle)').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Other project').length).toBeGreaterThan(0);
  });

  it('saves the workflow policy with expected_version', async () => {
    const user = userEvent.setup();
    const updateSettings = vi.fn().mockResolvedValue(taskFx.settings({ version: 2 }));
    renderApp(`/tasks/settings?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        work: fakeWorkApi({ getSettings: vi.fn().mockResolvedValue(taskFx.settings()), updateSettings }),
      }),
    });
    await user.click(
      await screen.findByRole('checkbox', { name: /Allow overriding incomplete prerequisites/ }),
    );
    await user.click(screen.getByRole('checkbox', { name: 'Allow In development to Ready for QA' }));
    await user.type(screen.getByRole('spinbutton', { name: 'In development' }), '3');
    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(updateSettings).toHaveBeenCalledWith(
      PROJECT_ID,
      expect.objectContaining({
        allow_dependency_override: true,
        disabled_transitions: [['in_development', 'ready_for_qa']],
        wip_limits: { in_development: 3 },
        expected_version: 1,
      }),
    );
    expect(await screen.findByText('Workflow settings saved.')).toBeInTheDocument();
  });
});
