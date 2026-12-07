import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import {
  HOST_ID,
  fakeOrchestratorApi,
  sampleAgentProfile,
  sampleExecutionSettings,
  sampleHost,
  sampleInfraOverview,
  sampleProjectPolicy,
} from '../../test/orchestratorFixtures';
import { PROJECT_ID, page } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const PHRASE = 'ENABLE REMOTE EXECUTION';
const XSS = '<script>window.__pwned=1</script><img src=x>';

function apiWith(orchestrator: Partial<OrchestratorApi>, extra: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({ orchestrator: fakeOrchestratorApi(orchestrator), ...extra });
}

const settingsApi = (overrides: Partial<OrchestratorApi> = {}) => ({
  getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings()),
  getProjectPolicy: vi.fn().mockResolvedValue(sampleProjectPolicy()),
  ...overrides,
});

beforeEach(() => window.localStorage.clear());

describe('Execution settings', () => {
  it('requires the confirmation phrase to enable remote execution for the account', async () => {
    const user = userEvent.setup();
    const updateSettings = vi
      .fn()
      .mockResolvedValue(sampleExecutionSettings({ remote_execution_enabled: true, version: 2 }));
    const api = apiWith(settingsApi({ updateSettings }));
    renderApp('/infrastructure/settings', { auth: await signedInMockAuth(), api });
    expect(await screen.findByTestId('remote-disabled-banner')).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: 'Enable remote execution…' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Enable remote execution?' });
    const confirm = within(dialog).getByRole('button', { name: 'Enable remote execution' });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/to confirm/), 'enable remote execution');
    expect(confirm).toBeDisabled();
    await user.clear(within(dialog).getByLabelText(/to confirm/));
    await user.type(within(dialog).getByLabelText(/to confirm/), PHRASE);
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    expect(updateSettings).toHaveBeenCalledWith({
      remote_execution_enabled: true,
      confirm: PHRASE,
      expected_version: 1,
    });
    await waitFor(() => expect(screen.queryByTestId('remote-disabled-banner')).not.toBeInTheDocument());
  });

  it('requires a reason for the emergency stop and the phrase to clear it', async () => {
    const user = userEvent.setup();
    const emergencyStop = vi
      .fn()
      .mockResolvedValue(
        sampleExecutionSettings({ emergency_stop: true, emergency_stop_reason: 'Runaway agent', version: 2 }),
      );
    const clearEmergencyStop = vi.fn().mockResolvedValue(sampleExecutionSettings({ version: 3 }));
    const api = apiWith(settingsApi({ emergencyStop, clearEmergencyStop }));
    renderApp('/infrastructure/settings', { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Emergency stop' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Activate the emergency stop?' });
    const stop = within(dialog).getByRole('button', { name: 'Stop all execution' });
    expect(stop).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/Reason/), '   ');
    expect(stop).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/Reason/), 'Runaway agent');
    await user.click(stop);
    expect(emergencyStop).toHaveBeenCalledWith({ reason: 'Runaway agent' });
    expect(await screen.findByTestId('emergency-stop-banner')).toHaveTextContent('Runaway agent');

    await user.click(screen.getByRole('button', { name: 'Clear emergency stop…' }));
    const clear = screen.getByRole('alertdialog', { name: 'Clear the emergency stop?' });
    await user.type(within(clear).getByLabelText(/Reason/), 'Fixed');
    expect(within(clear).getByRole('button', { name: 'Clear emergency stop' })).toBeDisabled();
    await user.type(within(clear).getByLabelText(/to confirm/), PHRASE);
    await user.click(within(clear).getByRole('button', { name: 'Clear emergency stop' }));
    expect(clearEmergencyStop).toHaveBeenCalledWith({ reason: 'Fixed', confirm: PHRASE });
  });

  it('requires the phrase to enable project execution and saves repositories and providers', async () => {
    const user = userEvent.setup();
    const updateProjectPolicy = vi
      .fn()
      .mockResolvedValueOnce(sampleProjectPolicy({ execution_enabled: true, version: 2 }))
      .mockResolvedValueOnce(
        sampleProjectPolicy({
          execution_enabled: true,
          allowed_repositories: ['acme/app'],
          allowed_providers: ['simulated', 'codex'],
          version: 3,
        }),
      );
    const api = apiWith(settingsApi({ updateProjectPolicy }));
    renderApp(`/infrastructure/settings?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    const editor = await screen.findByTestId('policy-editor');
    await user.click(within(editor).getByRole('button', { name: 'Enable execution…' }));
    const dialog = within(editor).getByRole('alertdialog');
    const enable = within(dialog).getByRole('button', { name: 'Enable' });
    expect(enable).toBeDisabled();
    expect(updateProjectPolicy).not.toHaveBeenCalled();
    await user.type(within(dialog).getByLabelText(/to confirm/), PHRASE);
    await user.click(enable);
    expect(updateProjectPolicy).toHaveBeenCalledWith(PROJECT_ID, {
      execution_enabled: true,
      confirm: PHRASE,
      expected_version: 1,
    });
    await screen.findByRole('button', { name: 'Disable execution' });

    await user.type(screen.getByLabelText(/Allowed repositories/), 'acme/app');
    await user.click(screen.getByRole('checkbox', { name: 'Codex CLI' }));
    await user.click(screen.getByRole('button', { name: 'Save policy' }));
    expect(updateProjectPolicy).toHaveBeenLastCalledWith(PROJECT_ID, {
      allowed_repositories: ['acme/app'],
      allowed_providers: ['simulated', 'codex'],
      require_approval: true,
      expected_version: 2,
    });
    expect(await screen.findByText('Policy saved.')).toBeInTheDocument();
  });

  it('activates the project kill switch directly but needs the phrase to clear it', async () => {
    const user = userEvent.setup();
    const updateProjectPolicy = vi
      .fn()
      .mockResolvedValue(sampleProjectPolicy({ kill_switch: true, version: 2 }));
    const api = apiWith(settingsApi({ updateProjectPolicy }));
    renderApp(`/infrastructure/settings?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Activate kill switch' }));
    expect(updateProjectPolicy).toHaveBeenCalledWith(PROJECT_ID, { kill_switch: true, expected_version: 1 });
    await user.click(await screen.findByRole('button', { name: 'Clear kill switch…' }));
    expect(screen.getByRole('alertdialog', { name: 'Clear the project kill switch?' })).toBeInTheDocument();
    expect(updateProjectPolicy).toHaveBeenCalledTimes(1);
  });
});

describe('Host detail', () => {
  const hostPath = `/infrastructure/hosts/${HOST_ID}`;

  it('shows overview facts and switches tabs through the URL', async () => {
    const user = userEvent.setup();
    const api = apiWith({
      getHost: vi
        .fn()
        .mockResolvedValue(sampleHost({ utilization: { cpu_percent: null, memory_percent: 30 } })),
      listAgentProfiles: vi
        .fn()
        .mockResolvedValue([
          sampleAgentProfile(),
          sampleAgentProfile({ agent_profile_id: 'agp_x', host_id: null, name: 'Other' }),
        ]),
    });
    renderApp(hostPath, { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('heading', { level: 1, name: /Studio workstation/ })).toBeInTheDocument();
    const tabs = screen.getByRole('tablist', { name: 'Host sections' });
    expect(within(tabs).getAllByRole('tab')).toHaveLength(10);
    expect(within(tabs).getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
    await user.click(within(tabs).getByRole('tab', { name: 'Agents' }));
    expect(screen.getByTestId('location')).toHaveTextContent('?tab=agents');
    expect(await screen.findByRole('link', { name: 'Backend builder' })).toBeInTheDocument();
    expect(screen.queryByText('Other')).not.toBeInTheDocument();
  });

  it('lists execution history filtered by host and renders heartbeat samples accessibly', async () => {
    const user = userEvent.setup();
    const listJobs = vi
      .fn()
      .mockResolvedValue({ data: { items: [] }, pagination: { limit: 25, next_cursor: null } });
    const listHeartbeats = vi.fn().mockResolvedValue([
      {
        at: '2026-12-07T08:00:00Z',
        cpu_percent: 10,
        memory_percent: 20,
        disk_percent: null,
        running_jobs: 0,
      },
      {
        at: '2026-12-07T08:05:00Z',
        cpu_percent: 30,
        memory_percent: 25,
        disk_percent: null,
        running_jobs: 1,
      },
    ]);
    const api = apiWith({ getHost: vi.fn().mockResolvedValue(sampleHost()), listJobs, listHeartbeats });
    renderApp(`${hostPath}?tab=history`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('No jobs have run on this host')).toBeInTheDocument();
    expect(listJobs).toHaveBeenCalledWith(expect.objectContaining({ host_id: HOST_ID }), expect.anything());
    await user.click(screen.getByRole('tab', { name: 'Resources' }));
    const table = await screen.findByRole('table', { name: 'Heartbeat samples' });
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    expect(within(table).getAllByText('No data')).toHaveLength(2);
    expect(screen.getByRole('img', { name: /CPU %: 2 samples, latest 30%/ })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Disk %: no data' })).toBeInTheDocument();
  });

  it('renders reported errors, conflicts and worktrees as plain text', async () => {
    const user = userEvent.setup();
    const api = apiWith({
      getHost: vi.fn().mockResolvedValue(
        sampleHost({
          recent_errors: [{ at: '2026-12-07T08:00:00Z', message: XSS }],
          conflicts: [{ kind: 'tmux_session', description: 'session dev-1 already running' }],
        }),
      ),
      listWorktrees: vi.fn().mockResolvedValue([
        {
          worktree_id: 'wt1',
          repository_ref: 'acme/app',
          branch: 'task/T-1',
          head_sha: 'abcdef1234567890',
          dirty: true,
          stale: true,
          job_id: null,
          owner: 'owner',
          reported_at: new Date().toISOString(),
        },
      ]),
    });
    const { container } = renderApp(`${hostPath}?tab=logs`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(XSS)).toBeInTheDocument();
    expect(screen.getByText('session dev-1 already running')).toBeInTheDocument();
    expect(container.querySelector('main script, main img')).toBeNull();
    await user.click(screen.getByRole('tab', { name: 'Worktrees' }));
    const row = await screen.findByTestId('worktree-row');
    expect(within(row).getByText('Uncommitted changes')).toBeInTheDocument();
    expect(within(row).getByText('Stale')).toBeInTheDocument();
    expect(within(row).getByText('Owner (manual)')).toBeInTheDocument();
  });

  it('requires the confirmation phrase to enable execution on the host and saves configuration', async () => {
    const user = userEvent.setup();
    const updateHost = vi.fn().mockResolvedValue(sampleHost({ execution_enabled: true, version: 4 }));
    const getHost = vi.fn().mockResolvedValue(sampleHost());
    const api = apiWith({ getHost, updateHost });
    renderApp(`${hostPath}?tab=configuration`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Enable execution on this host…' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Enable remote execution on this host?' });
    expect(within(dialog).getByRole('button', { name: 'Enable execution' })).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/to confirm/), PHRASE);
    await user.click(within(dialog).getByRole('button', { name: 'Enable execution' }));
    expect(updateHost).toHaveBeenCalledWith(HOST_ID, {
      execution_enabled: true,
      confirm: PHRASE,
      expected_version: 3,
    });

    await user.clear(screen.getByLabelText('Display name'));
    await user.type(screen.getByLabelText('Display name'), 'Renamed');
    await user.click(screen.getByLabelText(/Maintenance mode/));
    await user.click(screen.getByRole('button', { name: 'Save configuration' }));
    expect(updateHost).toHaveBeenLastCalledWith(
      HOST_ID,
      expect.objectContaining({
        display_name: 'Renamed',
        maintenance: true,
        tags: ['linux'],
        expected_version: 3,
      }),
    );
    expect(updateHost.mock.calls[1][1]).not.toHaveProperty('execution_enabled');
  });

  it('revokes credentials and deregisters only after confirmation', async () => {
    const user = userEvent.setup();
    const revokeHostCredentials = vi.fn().mockResolvedValue(sampleHost());
    const deregisterHost = vi.fn().mockResolvedValue(sampleHost({ enabled: false }));
    const api = apiWith(
      {
        getHost: vi.fn().mockResolvedValue(sampleHost()),
        revokeHostCredentials,
        deregisterHost,
        getInfrastructureOverview: vi.fn().mockResolvedValue(sampleInfraOverview()),
        listHosts: vi.fn().mockResolvedValue([]),
      },
      { listActivity: vi.fn().mockResolvedValue(page([])) },
    );
    renderApp(`${hostPath}?tab=security`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Revoke credentials…' }));
    let dialog = screen.getByRole('alertdialog', { name: /Revoke credentials for/ });
    expect(dialog).toHaveTextContent('cannot be undone');
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(revokeHostCredentials).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Revoke credentials…' }));
    dialog = screen.getByRole('alertdialog', { name: /Revoke credentials for/ });
    await user.click(within(dialog).getByRole('button', { name: 'Revoke credentials' }));
    expect(revokeHostCredentials).toHaveBeenCalledWith(HOST_ID);
    expect(
      await screen.findByText('Credentials revoked. The host must be enrolled again.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Deregister host…' }));
    dialog = screen.getByRole('alertdialog', { name: /Deregister/ });
    expect(dialog).toHaveTextContent('cancellation is requested');
    await user.click(within(dialog).getByRole('button', { name: 'Deregister host' }));
    expect(deregisterHost).toHaveBeenCalledWith(HOST_ID);
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/infrastructure$/));
  });
});
