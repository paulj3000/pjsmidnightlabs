import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { IntegrationsApi } from '../../services/integrationsApi';
import type { WorkApi } from '../../services/workApi';
import { PROJECT_ID } from '../../test/platformFixtures';
import { DEFECT_ID, fakeQaApi, qaPage, sampleDefectDetail } from '../../test/qaFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { fakeIntegrationsApi, fakeWorkApi, intFx, reqFx } from '../../test/workFixtures';
import type { Task } from '../../types/work';

const PATH = `/qa/defects/${DEFECT_ID}?project=${PROJECT_ID}`;

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

const correctiveTask = { task_id: reqFx.TASK_ID, key: 'TASK-12' } as Task;

function api(
  work: Partial<WorkApi> = {},
  integrations: Partial<IntegrationsApi> = {},
  defect = sampleDefectDetail(),
) {
  return fakeApi({
    qa: fakeQaApi({
      getDefect: vi.fn().mockResolvedValue(defect),
      getDefectGitHub: vi.fn().mockResolvedValue({
        repository_tracked: true,
        links: [],
        possible_retest_ready: false,
        signals: [],
        notes: [],
      }),
      listEvidence: vi.fn().mockResolvedValue(qaPage([])),
    }),
    work: fakeWorkApi(work),
    integrations: fakeIntegrationsApi(integrations),
  });
}

describe('Defect corrective task', () => {
  it('creates a corrective task and links to it', async () => {
    const user = userEvent.setup();
    const createCorrectiveTask = vi.fn().mockResolvedValue({ task: correctiveTask, created: true });
    renderApp(PATH, { auth: await signedInMockAuth(), api: api({ createCorrectiveTask }) });
    await user.type(await screen.findByLabelText('Assign to agent (optional)'), 'agt_123');
    await user.click(screen.getByRole('button', { name: 'Create corrective task' }));
    await waitFor(() =>
      expect(createCorrectiveTask).toHaveBeenCalledWith(PROJECT_ID, DEFECT_ID, {
        assigned_agent_id: 'agt_123',
      }),
    );
    expect(await screen.findByText(/Created corrective task/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'TASK-12' })).toHaveAttribute(
      'href',
      `/tasks/${reqFx.TASK_ID}?project=${PROJECT_ID}`,
    );
  });

  it('reports an existing corrective task instead of a new one', async () => {
    const user = userEvent.setup();
    const createCorrectiveTask = vi.fn().mockResolvedValue({ task: correctiveTask, created: false });
    renderApp(PATH, { auth: await signedInMockAuth(), api: api({ createCorrectiveTask }) });
    await user.click(await screen.findByRole('button', { name: 'Create corrective task' }));
    expect(await screen.findByText(/A corrective task already exists/)).toHaveTextContent(
      'no new task was created',
    );
    expect(screen.queryByText(/Created corrective task/)).toBeNull();
    expect(screen.getByRole('link', { name: 'TASK-12' })).toBeInTheDocument();
  });

  it('links to a corrective task already recorded on the defect', async () => {
    renderApp(PATH, {
      auth: await signedInMockAuth(),
      api: api({}, {}, sampleDefectDetail({ corrective_task_id: reqFx.TASK_ID })),
    });
    expect(await screen.findByRole('link', { name: 'Open the corrective task' })).toHaveAttribute(
      'href',
      `/tasks/${reqFx.TASK_ID}?project=${PROJECT_ID}`,
    );
    expect(screen.queryByRole('button', { name: 'Create corrective task' })).toBeNull();
  });
});

describe('Defect Trello card action', () => {
  it('is hidden while no connection has writes enabled', async () => {
    const listConnections = vi.fn().mockResolvedValue([intFx.connection()]);
    renderApp(PATH, { auth: await signedInMockAuth(), api: api({}, { listConnections }) });
    expect(await screen.findByRole('button', { name: 'Create corrective task' })).toBeInTheDocument();
    await waitFor(() => expect(listConnections).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: 'Create Trello card' })).toBeNull();
  });

  it('creates a Trello card through the write-enabled connection and bound board', async () => {
    const user = userEvent.setup();
    const defectExternalAction = vi.fn().mockResolvedValue({
      action: 'create_card',
      external_id: 'card9',
      url: 'https://trello.com/c/card9',
      status: 'done',
    });
    renderApp(PATH, {
      auth: await signedInMockAuth(),
      api: api(
        {},
        {
          listConnections: vi
            .fn()
            .mockResolvedValue([
              intFx.connection({ write_enabled: true, write_permissions: ['create_item'] }),
            ]),
          listBindings: vi.fn().mockResolvedValue([intFx.binding()]),
          defectExternalAction,
        },
      ),
    });
    await user.click(await screen.findByRole('button', { name: 'Create Trello card' }));
    await waitFor(() =>
      expect(defectExternalAction).toHaveBeenCalledWith(PROJECT_ID, DEFECT_ID, {
        connection_id: intFx.CONNECTION_ID,
        action: 'create_card',
        binding_id: intFx.BINDING_ID,
      }),
    );
    expect(await screen.findByText(/Trello card created/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open the card/ })).toHaveAttribute(
      'href',
      'https://trello.com/c/card9',
    );
  });
});
