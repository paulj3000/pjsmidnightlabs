import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import {
  fakeOrchestratorApi,
  sampleAgentProfile,
  sampleExecutionSettings,
  sampleHost,
  sampleJob,
} from '../../test/orchestratorFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

function dashboardApi(overrides: Partial<OrchestratorApi> = {}) {
  return fakeApi({
    orchestrator: fakeOrchestratorApi({
      getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings()),
      getJobsOverview: vi.fn().mockResolvedValue({
        counts: { queued: 2, running: 1, starting: 1, awaiting_approval: 3, failed: 1, timed_out: 1 },
        recent: [],
      }),
      listJobs: vi.fn().mockResolvedValue({
        data: {
          items: [sampleJob(), sampleJob({ job_id: 'job_other', task_key: 'TASK-8', status: 'running' })],
        },
        pagination: { limit: 25, next_cursor: null },
      }),
      listHosts: vi.fn().mockResolvedValue([sampleHost()]),
      listAgentProfiles: vi.fn().mockResolvedValue([sampleAgentProfile()]),
      ...overrides,
    }),
  });
}

describe('Orchestrator dashboard', () => {
  it('shows status-group counts that link to a filtered job list', async () => {
    const api = dashboardApi();
    const user = userEvent.setup();
    renderApp('/orchestrator', { auth: await signedInMockAuth(), api });
    const counts = await screen.findByRole('region', { name: 'Jobs by status' });
    const running = within(counts).getByRole('link', { name: /Running/ });
    expect(running).toHaveTextContent('2');
    expect(within(counts).getByRole('link', { name: /Failed/ })).toHaveTextContent('2');
    expect(within(counts).getByRole('link', { name: /Awaiting approval/ })).toHaveTextContent('3');
    expect(await screen.findAllByTestId('job-row')).toHaveLength(2);

    await user.click(running);
    expect(screen.getByTestId('location')).toHaveTextContent('status=claimed,starting,running,cancelling');
    await waitFor(() =>
      expect(api.orchestrator.listJobs).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: 'claimed,starting,running,cancelling' }),
        expect.anything(),
      ),
    );
    expect(screen.getByRole('combobox', { name: 'Filter by status' })).toHaveValue(
      'claimed,starting,running,cancelling',
    );
  });

  it('filters by host and agent profile', async () => {
    const api = dashboardApi();
    const user = userEvent.setup();
    renderApp('/orchestrator', { auth: await signedInMockAuth(), api });
    await screen.findAllByTestId('job-row');
    await user.selectOptions(
      await screen.findByRole('combobox', { name: 'Filter by host' }),
      'Studio workstation',
    );
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Filter by agent profile' }),
      'Backend builder',
    );
    await waitFor(() =>
      expect(api.orchestrator.listJobs).toHaveBeenLastCalledWith(
        expect.objectContaining({
          host_id: sampleHost().host_id,
          agent_profile_id: sampleAgentProfile().agent_profile_id,
        }),
        expect.anything(),
      ),
    );
  });

  it('warns when remote execution is disabled or the emergency stop is active', async () => {
    const api = dashboardApi({
      getSettings: vi
        .fn()
        .mockResolvedValue(
          sampleExecutionSettings({ emergency_stop: true, emergency_stop_reason: 'Runaway agent' }),
        ),
    });
    renderApp('/orchestrator', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/Emergency stop is active/)).toBeInTheDocument();
    expect(screen.getByText(/Runaway agent/)).toBeInTheDocument();
    expect(screen.getByText(/Remote execution is disabled/)).toBeInTheDocument();
  });

  it('shows no banner when execution is enabled', async () => {
    const api = dashboardApi({
      getSettings: vi.fn().mockResolvedValue(sampleExecutionSettings({ remote_execution_enabled: true })),
    });
    renderApp('/orchestrator', { auth: await signedInMockAuth(), api });
    await screen.findAllByTestId('job-row');
    await waitFor(() => expect(api.orchestrator.getSettings).toHaveBeenCalled());
    expect(screen.queryByText(/Remote execution is disabled/)).not.toBeInTheDocument();
  });
});
