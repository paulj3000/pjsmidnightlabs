import { screen, within } from '@testing-library/react';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import { HOST_ID, fakeOrchestratorApi, sampleHost } from '../../test/orchestratorFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

function apiWith(orchestrator: Partial<OrchestratorApi>) {
  return fakeApi({ orchestrator: fakeOrchestratorApi(orchestrator) });
}

const path = `/infrastructure/hosts/${HOST_ID}?tab=resources`;

describe('Host resource limits', () => {
  it('shows each limit with its enforcement status and the isolation mode', async () => {
    const host = sampleHost({
      isolation: 'rlimit',
      resource_enforcement: {
        max_concurrent_jobs: 'enforced',
        max_duration: 'enforced',
        memory: 'enforced',
        cpu: 'unavailable',
        process_count: 'not_configured',
        max_artifact_bytes: 'unsupported',
      },
    });
    const api = apiWith({
      getHost: vi.fn().mockResolvedValue(host),
      listHeartbeats: vi.fn().mockResolvedValue([]),
    });
    renderApp(path, { auth: await signedInMockAuth(), api });
    const table = await screen.findByRole('table', { name: 'Resource limit enforcement' });
    const row = (label: string) => within(table).getByRole('row', { name: new RegExp(`^${label}`) });
    expect(within(row('Memory')).getByText('Enforced')).toBeInTheDocument();
    expect(within(row('CPU')).getByText('Unavailable')).toBeInTheDocument();
    expect(within(row('Process count')).getByText('Not configured')).toBeInTheDocument();
    expect(within(row('Artifact \\(file\\) size')).getByText('Unsupported')).toBeInTheDocument();
    expect(within(row('Log size')).getByText('Not reported')).toBeInTheDocument();
    expect(screen.getByText('Process resource limits (rlimit)')).toBeInTheDocument();
  });

  it('explains when an older host has not reported enforcement', async () => {
    const api = apiWith({
      getHost: vi.fn().mockResolvedValue(sampleHost()),
      listHeartbeats: vi.fn().mockResolvedValue([]),
    });
    renderApp(path, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/has not reported resource-limit enforcement yet/)).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Resource limit enforcement' })).not.toBeInTheDocument();
  });
});
