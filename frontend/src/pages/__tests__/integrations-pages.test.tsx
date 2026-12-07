import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import type { IntegrationsApi } from '../../services/integrationsApi';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { fakeIntegrationsApi, intFx, reqFx } from '../../test/workFixtures';

const XSS = '<img src=x onerror="alert(1)">';
const KEY = 'a1b2c3d4e5f60718293a4b5c6d7e8f90';
const TOKEN = 'ATTAsupersecrettokenvalue1234567890';
const SECRET = 'appsecretvalue0987654321';

/** Serialized DOM (text and attributes) to prove a secret is not rendered anywhere. */
const pageMarkup = () => new XMLSerializer().serializeToString(document.body);

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

function connectionApi(overrides = {}) {
  return fakeIntegrationsApi({
    getConnection: vi.fn().mockResolvedValue(intFx.connection()),
    listBindings: vi.fn().mockResolvedValue([intFx.binding()]),
    listSyncRuns: vi.fn().mockResolvedValue(reqFx.page([])),
    ...overrides,
  });
}

describe('Integrations list', () => {
  it('shows connections with status, capabilities and write state, plus GitHub Issues', async () => {
    renderApp('/integrations', {
      auth: await signedInMockAuth(),
      api: fakeApi({
        integrations: fakeIntegrationsApi({
          listConnections: vi.fn().mockResolvedValue([intFx.connection({ name: XSS })]),
        }),
      }),
    });
    const card = await screen.findByTestId('connection-card');
    expect(within(card).getByText(XSS)).toBeInTheDocument();
    expect(within(card).getByTitle('Connection status')).toHaveTextContent('Active');
    expect(within(card).getByTitle('External writes')).toHaveTextContent('Read-only');
    expect(card).toHaveTextContent('Create cards');
    expect(document.querySelector('img[src="x"]')).toBeNull();
    expect(screen.getByRole('link', { name: 'Connect Trello' })).toHaveAttribute(
      'href',
      '/integrations/trello/new',
    );
    expect(screen.getByRole('link', { name: 'Browse and import GitHub issues' })).toHaveAttribute(
      'href',
      '/integrations/github-issues',
    );
  });
});

describe('Connect Trello', () => {
  it('builds the read-only authorize link from the typed key and never keeps secrets after submit', async () => {
    const user = userEvent.setup();
    let resolve: (v: unknown) => void = () => {};
    const connectTrello = vi.fn().mockImplementation(() => new Promise((r) => (resolve = r)));
    renderApp('/integrations/trello/new', {
      auth: await signedInMockAuth(),
      api: fakeApi({
        integrations: fakeIntegrationsApi({
          connectTrello,
          getConnection: vi.fn().mockReturnValue(new Promise(() => {})),
        }),
      }),
    });
    const keyInput = await screen.findByLabelText('Trello API key');
    expect(keyInput).toHaveAttribute('type', 'password');
    expect(keyInput).toHaveAttribute('autocomplete', 'off');
    expect(screen.queryByRole('link', { name: /authorize Midnight Labs/ })).toBeNull();
    await user.type(keyInput, KEY);
    const link = screen.getByRole('link', { name: /authorize Midnight Labs/ });
    expect(link.getAttribute('href')).toBe(
      `https://trello.com/1/authorize?expiration=30days&scope=read&response_type=token&name=PJS%20Midnight%20Labs&key=${KEY}`,
    );
    await user.type(screen.getByLabelText('Trello token'), TOKEN);
    await user.type(screen.getByLabelText('Application secret (optional)'), SECRET);
    await user.click(screen.getByRole('button', { name: 'Connect Trello' }));

    expect(connectTrello).toHaveBeenCalledWith({
      name: 'Trello',
      api_key: KEY,
      token: TOKEN,
      app_secret: SECRET,
    });
    // While the request is in flight the inputs are already empty.
    expect(screen.getByLabelText('Trello API key')).toHaveValue('');
    expect(screen.getByLabelText('Trello token')).toHaveValue('');
    expect(screen.getByLabelText('Application secret (optional)')).toHaveValue('');
    expect(pageMarkup()).not.toContain(TOKEN);
    expect(pageMarkup()).not.toContain(SECRET);
    resolve(intFx.connection());
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(`/integrations/${intFx.CONNECTION_ID}`),
    );
  });

  it('clears credentials and asks to re-enter them when verification fails', async () => {
    const user = userEvent.setup();
    const connectTrello = vi
      .fn()
      .mockRejectedValue(new ApiError(400, 'invalid_credentials', 'Trello rejected the token.'));
    renderApp('/integrations/trello/new', {
      auth: await signedInMockAuth(),
      api: fakeApi({ integrations: fakeIntegrationsApi({ connectTrello }) }),
    });
    await user.type(await screen.findByLabelText('Trello API key'), KEY);
    await user.type(screen.getByLabelText('Trello token'), TOKEN);
    await user.click(screen.getByRole('button', { name: 'Connect Trello' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Trello rejected the token.');
    expect(screen.getByRole('alert')).toHaveTextContent('credentials were cleared');
    expect(screen.getByLabelText('Trello token')).toHaveValue('');
    expect(pageMarkup()).not.toContain(TOKEN);
  });
});

describe('Connection detail', () => {
  it('requires confirmation before enabling external writes', async () => {
    const user = userEvent.setup();
    const updateConnection = vi
      .fn()
      .mockResolvedValue(
        intFx.connection({ write_enabled: true, write_permissions: ['comment'], version: 2 }),
      );
    renderApp(`/integrations/${intFx.CONNECTION_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ integrations: connectionApi({ updateConnection }) }),
    });
    const enable = await screen.findByRole('checkbox', { name: 'Allow Midnight Labs to write to Trello' });
    expect(enable).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: /Add comments/ })).toBeDisabled();
    await user.click(enable);
    await user.click(screen.getByRole('checkbox', { name: /Add comments/ }));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('never deleted, archived or closed');
    expect(updateConnection).not.toHaveBeenCalled();

    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(updateConnection).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Save' }));
    await user.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Enable writes' }),
    );
    await waitFor(() =>
      expect(updateConnection).toHaveBeenCalledWith(intFx.CONNECTION_ID, {
        write_enabled: true,
        write_permissions: ['comment'],
        auto_sync: false,
        expected_version: 1,
      }),
    );
    expect(await screen.findByTitle('External writes')).toHaveTextContent('Write enabled (1)');
  });

  it('disables writes without a confirmation', async () => {
    const user = userEvent.setup();
    const updateConnection = vi.fn().mockResolvedValue(intFx.connection({ version: 3 }));
    renderApp(`/integrations/${intFx.CONNECTION_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        integrations: connectionApi({
          getConnection: vi
            .fn()
            .mockResolvedValue(
              intFx.connection({ write_enabled: true, write_permissions: ['comment'], version: 2 }),
            ),
          updateConnection,
        }),
      }),
    });
    await user.click(await screen.findByRole('checkbox', { name: 'Allow Midnight Labs to write to Trello' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(updateConnection).toHaveBeenCalledWith(
        intFx.CONNECTION_ID,
        expect.objectContaining({ write_enabled: false, write_permissions: [], expected_version: 2 }),
      ),
    );
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('discovers boards, binds one to a project and queues a manual sync', async () => {
    const user = userEvent.setup();
    const createBinding = vi
      .fn()
      .mockResolvedValue(intFx.binding({ container_id: 'board2', container_name: 'Ops' }));
    const syncBinding = vi.fn().mockResolvedValue({ sync_id: 'syn_1', status: 'queued' });
    renderApp(`/integrations/${intFx.CONNECTION_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        integrations: connectionApi({
          listContainers: vi.fn().mockResolvedValue([
            { external_id: 'board1', name: 'Game board', closed: false, bound_project_id: PROJECT_ID },
            { external_id: 'board2', name: 'Ops', closed: false, bound_project_id: null },
          ]),
          createBinding,
          syncBinding,
        }),
      }),
    });
    await user.click(await screen.findByRole('button', { name: 'Discover boards' }));
    const rows = await screen.findAllByTestId('board-row');
    expect(rows[0]).toHaveTextContent('Bound to Learning Adventure Island');
    await user.click(within(rows[1]).getByRole('button', { name: 'Bind Ops' }));
    await waitFor(() =>
      expect(createBinding).toHaveBeenCalledWith(intFx.CONNECTION_ID, {
        container_id: 'board2',
        project_id: PROJECT_ID,
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Sync Game board now' }));
    expect(syncBinding).toHaveBeenCalledWith(intFx.CONNECTION_ID, intFx.BINDING_ID);
    expect(await screen.findByText(/was queued/)).toBeInTheDocument();
  });

  it('disconnects only after confirmation', async () => {
    const user = userEvent.setup();
    const disconnect = vi.fn().mockResolvedValue(intFx.connection({ status: 'disconnected', version: 2 }));
    renderApp(`/integrations/${intFx.CONNECTION_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ integrations: connectionApi({ disconnect }) }),
    });
    await user.click(await screen.findByRole('button', { name: 'Disconnect' }));
    expect(disconnect).not.toHaveBeenCalled();
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Disconnect' }));
    await waitFor(() => expect(disconnect).toHaveBeenCalledWith(intFx.CONNECTION_ID));
    expect(await screen.findByTitle('Connection status')).toHaveTextContent('Disconnected');
  });

  it('rotates credentials and clears the inputs', async () => {
    const user = userEvent.setup();
    const rotateCredentials = vi.fn().mockResolvedValue(intFx.connection({ version: 2 }));
    renderApp(`/integrations/${intFx.CONNECTION_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ integrations: connectionApi({ rotateCredentials }) }),
    });
    await user.click(await screen.findByRole('button', { name: 'Rotate credentials' }));
    await user.type(screen.getByLabelText('New Trello token'), TOKEN);
    await user.click(screen.getByRole('button', { name: 'Rotate' }));
    await waitFor(() =>
      expect(rotateCredentials).toHaveBeenCalledWith(intFx.CONNECTION_ID, { token: TOKEN }),
    );
    expect(await screen.findByText('Credentials rotated.')).toBeInTheDocument();
    expect(pageMarkup()).not.toContain(TOKEN);
  });
});

describe('Binding detail', () => {
  function bindingApi(updateBinding: IntegrationsApi['updateBinding']) {
    return fakeApi({
      integrations: fakeIntegrationsApi({
        getBinding: vi.fn().mockResolvedValue(intFx.binding()),
        getContainer: vi.fn().mockResolvedValue(intFx.container()),
        updateBinding,
      }),
    });
  }
  const PATH = `/integrations/${intFx.CONNECTION_ID}/bindings/${intFx.BINDING_ID}`;

  it('saves list, label and ownership mappings with expected_version', async () => {
    const user = userEvent.setup();
    const updateBinding = vi.fn().mockResolvedValue(intFx.binding({ version: 4 }));
    renderApp(PATH, { auth: await signedInMockAuth(), api: bindingApi(updateBinding) });
    const listSelect = await screen.findByLabelText('Status for list To do');
    expect(within(listSelect).queryByRole('option', { name: 'Verified' })).toBeNull();
    expect(within(listSelect).queryByRole('option', { name: 'Completed' })).toBeNull();
    await user.selectOptions(listSelect, 'ready_for_development');
    await user.selectOptions(screen.getByLabelText('Priority for label Urgent'), 'critical');
    await user.selectOptions(screen.getByLabelText('Type for label Urgent'), 'bug');
    await user.selectOptions(screen.getByLabelText('Owner of Title'), 'shared');
    expect(screen.getAllByTestId('ownership-row')[0]).toHaveTextContent('becomes a conflict');
    await user.click(screen.getByRole('checkbox', { name: 'Allow moving cards to Done' }));
    await user.click(screen.getByRole('radio', { name: /Import status from Trello lists/ }));
    await user.click(screen.getByRole('checkbox', { name: /Import card comments/ }));
    await user.click(screen.getByRole('button', { name: 'Save mapping' }));
    await waitFor(() =>
      expect(updateBinding).toHaveBeenCalledWith(
        intFx.CONNECTION_ID,
        intFx.BINDING_ID,
        expect.objectContaining({
          list_status_map: { 'list-todo': 'ready_for_development' },
          label_priority_map: { 'lbl-red': 'critical' },
          label_type_map: { 'lbl-red': 'bug' },
          field_ownership: expect.objectContaining({ title: 'shared' }),
          allowed_move_lists: ['list-done'],
          status_sync_policy: 'import_only',
          import_comments: false,
          expected_version: 3,
        }),
      ),
    );
    expect(await screen.findByText('Mapping saved.')).toBeInTheDocument();
  });

  it('explains a 409 version conflict and offers a reload', async () => {
    const user = userEvent.setup();
    const updateBinding = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'version_conflict', 'Version conflict'));
    renderApp(PATH, { auth: await signedInMockAuth(), api: bindingApi(updateBinding) });
    await user.click(await screen.findByRole('button', { name: 'Save mapping' }));
    expect(await screen.findByText(/Someone else changed this/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload latest' })).toBeInTheDocument();
  });
});

describe('Conflicts', () => {
  it('shows both values as plain text and resolves a conflict', async () => {
    const user = userEvent.setup();
    const listConflicts = vi.fn().mockResolvedValue(reqFx.page([intFx.conflict({ external_value: XSS })]));
    const resolveConflict = vi
      .fn()
      .mockResolvedValue(
        intFx.conflict({ status: 'resolved', resolution: 'keep_external', resolved_by: 'owner@example.com' }),
      );
    renderApp(`/integrations/conflicts`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ integrations: fakeIntegrationsApi({ listConflicts, resolveConflict }) }),
    });
    const card = await screen.findByTestId('conflict-card');
    expect(within(card).getByTestId('ml-value')).toHaveTextContent('Implement checkpoint saves');
    expect(within(card).getByTestId('external-value').textContent).toBe(XSS);
    expect(document.querySelector('img[src="x"]')).toBeNull();
    expect(listConflicts).toHaveBeenCalledWith(
      expect.objectContaining({ status: 'open' }),
      expect.anything(),
    );

    await user.click(within(card).getByRole('button', { name: 'Keep Trello value' }));
    await waitFor(() =>
      expect(resolveConflict).toHaveBeenCalledWith(intFx.CONFLICT_ID, { resolution: 'keep_external' }),
    );
    expect(await screen.findByText(/Kept the external value by owner@example.com/)).toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: 'Dismiss' })).toBeNull();
  });

  it('filters by project and status', async () => {
    const user = userEvent.setup();
    const listConflicts = vi.fn().mockResolvedValue(reqFx.page([]));
    renderApp(`/integrations/conflicts`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ integrations: fakeIntegrationsApi({ listConflicts }) }),
    });
    expect(await screen.findByText('No open conflicts')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Filter by project'), PROJECT_ID);
    await user.selectOptions(screen.getByLabelText('Filter by status'), 'resolved');
    await waitFor(() =>
      expect(listConflicts).toHaveBeenLastCalledWith(
        expect.objectContaining({ project_id: PROJECT_ID, status: 'resolved' }),
        expect.anything(),
      ),
    );
  });
});

describe('GitHub issues import', () => {
  it('imports selected issues and reports created, existing and skipped results', async () => {
    const user = userEvent.setup();
    const listGitHubIssues = vi.fn().mockResolvedValue(
      reqFx.page([
        intFx.issue({ number: 7, title: XSS }),
        intFx.issue({ number: 8, title: 'Menu lag' }),
        intFx.issue({ number: 9, title: 'Spam' }),
        intFx.issue({
          number: 10,
          title: 'Already a task',
          linked_task: { task_id: reqFx.TASK_ID, key: 'TASK-12', status: 'in_development' },
        }),
      ]),
    );
    const importGitHubIssues = vi.fn().mockResolvedValue({
      created: [{ number: 7, task_id: 'tsk_new', key: 'TASK-20' }],
      existing: [{ number: 8, task_id: 'tsk_old', key: 'TASK-5' }],
      skipped: [{ number: 9, reason: 'Pull requests are not imported' }],
    });
    renderApp(`/integrations/github-issues?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ integrations: fakeIntegrationsApi({ listGitHubIssues, importGitHubIssues }) }),
    });
    expect(await screen.findAllByTestId('issue-row')).toHaveLength(4);
    expect(screen.getByText(XSS)).toBeInTheDocument();
    expect(document.querySelector('img[src="x"]')).toBeNull();
    expect(screen.getByRole('checkbox', { name: 'Select acme/game#10' })).toBeDisabled();
    expect(screen.getByRole('link', { name: 'TASK-12' })).toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: 'Select acme/game#7' }));
    await user.click(screen.getByRole('checkbox', { name: 'Select acme/game#8' }));
    await user.click(screen.getByRole('checkbox', { name: 'Select acme/game#9' }));
    await user.click(screen.getByRole('button', { name: 'Import 3 selected as tasks' }));
    await waitFor(() =>
      expect(importGitHubIssues).toHaveBeenCalledWith(PROJECT_ID, { repo_id: 900001, numbers: [7, 8, 9] }),
    );
    const results = await screen.findByTestId('import-results');
    expect(results).toHaveTextContent('1 created, 1 already imported, 1 skipped.');
    expect(within(results).getByRole('link', { name: 'TASK-20' })).toHaveAttribute(
      'href',
      `/tasks/tsk_new?project=${PROJECT_ID}`,
    );
    expect(results).toHaveTextContent('#9: Pull requests are not imported');
  });
});
