import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { WorkApi } from '../../services/workApi';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { fakeWorkApi, taskFx } from '../../test/workFixtures';

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

function api(work: Partial<WorkApi>) {
  return fakeApi({ work: fakeWorkApi(work) });
}

describe('Task dashboard', () => {
  it('links every count to the matching filtered task list', async () => {
    const user = userEvent.setup();
    const listTasks = vi.fn().mockResolvedValue(taskFx.page([taskFx.task({ status: 'ready_for_qa' })]));
    renderApp(`/tasks?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: api({
        getOverview: vi.fn().mockResolvedValue(
          taskFx.overview({
            milestones: [{ ...taskFx.milestone(), progress: taskFx.progress() }],
          }),
        ),
        listTasks,
        listViews: vi.fn().mockResolvedValue([]),
        listMilestones: vi.fn().mockResolvedValue(taskFx.page([])),
      }),
    });
    const blocked = await screen.findByRole('link', { name: /^Blocked/ });
    expect(blocked).toHaveAttribute('href', `/tasks/list?project=${PROJECT_ID}&blocked=true`);
    expect(screen.getByRole('link', { name: /^QA failed/ })).toHaveAttribute(
      'href',
      `/tasks/list?project=${PROJECT_ID}&status=qa_failed`,
    );
    expect(screen.getByRole('link', { name: /^Requirements coverage/ })).toHaveTextContent('75%');
    expect(screen.getByRole('link', { name: /^Sync failures/ })).toHaveAttribute(
      'href',
      `/integrations/conflicts?project=${PROJECT_ID}`,
    );
    // Milestone progress without tasks is never shown as a percentage.
    const ms = screen.getByTestId('dashboard-milestone');
    expect(within(ms).getAllByText('Not enough data')).toHaveLength(2);

    await user.click(screen.getByRole('link', { name: /^Awaiting QA/ }));
    await waitFor(() =>
      expect(listTasks).toHaveBeenLastCalledWith(
        PROJECT_ID,
        expect.objectContaining({ status: 'ready_for_qa' }),
        expect.anything(),
      ),
    );
    expect(await screen.findAllByTestId('task-row')).toHaveLength(1);
  });

  it('switches to the account-wide overview', async () => {
    const user = userEvent.setup();
    const getAccountOverview = vi.fn().mockResolvedValue(taskFx.overview({ blocked: 7 }));
    renderApp(`/tasks?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: api({ getOverview: vi.fn().mockResolvedValue(taskFx.overview()), getAccountOverview }),
    });
    await screen.findByRole('link', { name: /^Blocked/ });
    await user.click(screen.getByRole('radio', { name: 'All projects' }));
    const blocked = await screen.findByRole('link', { name: /^Blocked7/ });
    expect(blocked).toHaveAttribute('href', '/tasks/list?scope=all&status=blocked');
  });
});

describe('Task list', () => {
  const t1 = taskFx.task();
  const t2 = taskFx.task({ task_id: taskFx.TASK_ID_2, key: 'TASK-2', number: 2, title: 'Second task' });

  function listApi(extra: Partial<WorkApi> = {}) {
    const listTasks = vi.fn((_p: string, query: Record<string, unknown>) =>
      Promise.resolve(
        query.cursor
          ? taskFx.page([taskFx.task({ task_id: 'tsk_x', key: 'TASK-30', title: 'Page two task' })])
          : taskFx.page([t1, t2], 'cursor-2'),
      ),
    );
    return {
      listTasks,
      work: {
        listTasks: listTasks as unknown as WorkApi['listTasks'],
        listViews: vi.fn().mockResolvedValue([]),
        listMilestones: vi.fn().mockResolvedValue(taskFx.page([taskFx.milestone()])),
        ...extra,
      },
    };
  }

  it('filters, pages with cursors and applies presets', async () => {
    const user = userEvent.setup();
    const { listTasks, work } = listApi();
    renderApp(`/tasks/list?project=${PROJECT_ID}&view=blocked`, {
      auth: await signedInMockAuth(),
      api: api(work),
    });
    expect(await screen.findAllByTestId('task-row')).toHaveLength(2);
    expect(listTasks).toHaveBeenLastCalledWith(
      PROJECT_ID,
      expect.objectContaining({ blocked: 'true' }),
      expect.anything(),
    );

    await user.click(screen.getByRole('button', { name: 'Next →' }));
    await screen.findByText('Page two task');
    expect(listTasks).toHaveBeenLastCalledWith(
      PROJECT_ID,
      expect.objectContaining({ cursor: 'cursor-2' }),
      expect.anything(),
    );

    await user.selectOptions(screen.getByRole('combobox', { name: 'Priority' }), 'critical');
    await user.click(screen.getByText(/More filters/));
    await user.type(screen.getByRole('textbox', { name: 'Developer' }), 'sam');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Milestone' }), taskFx.MILESTONE_ID);
    await waitFor(() =>
      expect(listTasks).toHaveBeenLastCalledWith(
        PROJECT_ID,
        expect.objectContaining({
          priority: 'critical',
          assigned_developer: 'sam',
          milestone_id: taskFx.MILESTONE_ID,
          blocked: 'true',
          cursor: undefined,
        }),
        expect.anything(),
      ),
    );
  });

  it('runs bulk actions and reports per-task results', async () => {
    const user = userEvent.setup();
    const bulk = vi.fn().mockResolvedValue({
      results: [
        { task_id: t1.task_id, ok: true },
        {
          task_id: t2.task_id,
          ok: false,
          error: { code: 'invalid_transition', message: 'Task is archived' },
        },
      ],
      succeeded: 1,
      failed: 1,
    });
    const { work } = listApi({ bulk });
    renderApp(`/tasks/list?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: api(work) });
    await screen.findAllByTestId('task-row');
    await user.click(screen.getByRole('checkbox', { name: 'Select all tasks on this page' }));
    const bar = screen.getByRole('region', { name: 'Bulk actions' });
    await user.selectOptions(within(bar).getByLabelText('Bulk action'), 'set_priority');
    await user.selectOptions(within(bar).getByLabelText('Priority'), 'critical');
    await user.click(within(bar).getByRole('button', { name: 'Apply to 2' }));
    expect(bulk).toHaveBeenCalledWith(PROJECT_ID, {
      task_ids: [t1.task_id, t2.task_id],
      action: 'set_priority',
      priority: 'critical',
    });
    const result = await screen.findByTestId('bulk-result');
    expect(result).toHaveTextContent('1 succeeded, 1 failed.');
    expect(result).toHaveTextContent('TASK-1: updated');
    expect(result).toHaveTextContent('TASK-2: Task is archived');
  });

  it('saves and deletes views', async () => {
    const user = userEvent.setup();
    const createView = vi.fn().mockResolvedValue({});
    const deleteView = vi.fn().mockResolvedValue({ deleted: true });
    const { work } = listApi({
      listViews: vi.fn().mockResolvedValue([
        {
          view_id: 'tvw_1',
          name: 'My blocked',
          filters: { blocked: 'true' },
          layout: 'list',
          created_at: '',
        },
      ]),
      createView,
      deleteView,
    });
    renderApp(`/tasks/list?project=${PROJECT_ID}&priority=high`, {
      auth: await signedInMockAuth(),
      api: api(work),
    });
    await screen.findAllByTestId('task-row');
    await user.click(screen.getByText(/Saved views/));
    await user.type(screen.getByLabelText('Save current filters as'), 'High priority');
    await user.click(screen.getByRole('button', { name: 'Save view' }));
    expect(createView).toHaveBeenCalledWith(PROJECT_ID, {
      name: 'High priority',
      filters: { priority: 'high' },
      sort: null,
      layout: 'list',
    });
    await user.click(screen.getByRole('button', { name: 'Delete view My blocked' }));
    expect(deleteView).toHaveBeenCalledWith(PROJECT_ID, 'tvw_1');
  });

  it('renders script-like titles as plain text', async () => {
    const evil = '<img src=x onerror=alert(1)><script>alert(1)</script>';
    renderApp(`/tasks/list?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: api({
        listTasks: vi
          .fn()
          .mockResolvedValue(taskFx.page([taskFx.task({ title: evil, labels: ['<b>x</b>'] })])),
        listViews: vi.fn().mockResolvedValue([]),
        listMilestones: vi.fn().mockResolvedValue(taskFx.page([])),
      }),
    });
    expect(await screen.findByText(evil)).toBeInTheDocument();
    expect(screen.getByText('<b>x</b>')).toBeInTheDocument();
    expect(document.querySelector('script')).toBeNull();
    expect(document.querySelector('img[src="x"]')).toBeNull();
  });
});

describe('Task board', () => {
  function boardApi(extra: Partial<WorkApi> = {}) {
    const listTasks = vi.fn().mockResolvedValue(taskFx.page([taskFx.task()]));
    return {
      listTasks,
      work: {
        listTasks,
        getSettings: vi.fn().mockResolvedValue(taskFx.settings({ wip_limits: { in_development: 2 } })),
        getDependencyGraph: vi.fn().mockResolvedValue({
          nodes: [],
          edges: [{ from: taskFx.TASK_ID, to: taskFx.TASK_ID_2, type: 'prerequisite', satisfied: false }],
        }),
        ...extra,
      },
    };
  }

  it('moves a card by drag and drop with the card version', async () => {
    const transitionTask = vi.fn().mockResolvedValue(taskFx.detail({ status: 'in_development', version: 4 }));
    const { work } = boardApi({ transitionTask });
    renderApp(`/tasks/board?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: api(work) });
    const card = await screen.findByTestId('board-card');
    expect(
      within(screen.getByTestId('column-ready_for_development')).getByText('Build the save system'),
    ).toBeTruthy();
    expect(await within(card).findByText('Waiting on 1 prerequisite')).toBeInTheDocument();
    expect(screen.getByTestId('column-in_development')).toHaveTextContent('0 / 2 limit');

    const target = screen.getByTestId('column-in_development');
    fireEvent.dragStart(card, { dataTransfer: { setData: vi.fn(), effectAllowed: '' } });
    fireEvent.dragOver(target);
    fireEvent.drop(target);

    await waitFor(() =>
      expect(transitionTask).toHaveBeenCalledWith(
        PROJECT_ID,
        taskFx.TASK_ID,
        expect.objectContaining({ to: 'in_development', expected_version: 3 }),
      ),
    );
    expect(await screen.findByTestId('board-announcer')).toHaveTextContent('Moved TASK-1 to In development.');
  });

  it('refuses a drop the workflow does not allow without calling the API', async () => {
    const transitionTask = vi.fn();
    const { work } = boardApi({ transitionTask });
    renderApp(`/tasks/board?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: api(work) });
    const card = await screen.findByTestId('board-card');
    const target = screen.getByTestId('column-verified');
    fireEvent.dragStart(card);
    fireEvent.drop(target);
    expect(await screen.findByTestId('board-announcer')).toHaveTextContent(
      'TASK-1 cannot move from Ready for development to Verified',
    );
    expect(transitionTask).not.toHaveBeenCalled();
  });

  it('moves a card with the keyboard-accessible menu', async () => {
    const user = userEvent.setup();
    const transitionTask = vi.fn().mockResolvedValue(taskFx.detail({ status: 'assigned', version: 4 }));
    const { work } = boardApi({ transitionTask });
    renderApp(`/tasks/board?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: api(work) });
    const menu = await screen.findByRole('combobox', { name: 'Move TASK-1 to' });
    expect(within(menu).queryByRole('option', { name: 'Verified' })).toBeNull();
    await user.selectOptions(menu, 'assigned');
    expect(transitionTask).toHaveBeenCalledWith(
      PROJECT_ID,
      taskFx.TASK_ID,
      expect.objectContaining({ to: 'assigned', expected_version: 3 }),
    );
    expect(await screen.findByTestId('board-announcer')).toHaveTextContent('Moved TASK-1 to Assigned.');
  });

  it('asks for a reason before moving a card to blocked', async () => {
    const user = userEvent.setup();
    const transitionTask = vi
      .fn()
      .mockResolvedValue(taskFx.detail({ status: 'blocked', blocked_reason: 'Waiting on design' }));
    const { work } = boardApi({ transitionTask });
    renderApp(`/tasks/board?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: api(work) });
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Move TASK-1 to' }), 'blocked');
    expect(transitionTask).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText('Why is TASK-1 blocked?'), 'Waiting on design');
    await user.click(screen.getByRole('button', { name: 'Mark blocked' }));
    expect(transitionTask).toHaveBeenCalledWith(
      PROJECT_ID,
      taskFx.TASK_ID,
      expect.objectContaining({ to: 'blocked', reason: 'Waiting on design' }),
    );
  });

  it('reloads and explains a 409 version conflict instead of overwriting', async () => {
    const user = userEvent.setup();
    const transitionTask = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'version_conflict', 'The task was modified by another request.'));
    const { work, listTasks } = boardApi({ transitionTask });
    renderApp(`/tasks/board?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: api(work) });
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Move TASK-1 to' }), 'assigned');
    const announcer = await screen.findByTestId('board-announcer');
    await waitFor(() => expect(announcer).toHaveTextContent('was changed by someone else'));
    expect(announcer).toHaveTextContent('nothing was overwritten');
    await waitFor(() => expect(listTasks.mock.calls.length).toBeGreaterThanOrEqual(2));
    // The card stays where the server says it is.
    expect(within(screen.getByTestId('column-assigned')).queryByTestId('board-card')).toBeNull();
  });

  it('explains other 409 rules such as incomplete dependencies', async () => {
    const user = userEvent.setup();
    const transitionTask = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'dependencies_incomplete', 'TASK-2 is not finished.'));
    const { work } = boardApi({ transitionTask });
    renderApp(`/tasks/board?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api: api(work) });
    await user.selectOptions(
      await screen.findByRole('combobox', { name: 'Move TASK-1 to' }),
      'in_development',
    );
    expect(await screen.findByTestId('board-announcer')).toHaveTextContent(
      'Prerequisite tasks are not finished yet. TASK-2 is not finished.',
    );
  });
});
