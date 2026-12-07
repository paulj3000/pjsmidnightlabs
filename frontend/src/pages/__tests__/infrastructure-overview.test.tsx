import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import {
  HOST_ID,
  fakeOrchestratorApi,
  sampleEnrollmentToken,
  sampleEnrollmentTokenCreated,
  sampleHost,
  sampleInfraOverview,
} from '../../test/orchestratorFixtures';
import { page, sampleActivity } from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const XSS = '<img src=x onerror="window.__pwned=1">';

function apiWith(orchestrator: Partial<OrchestratorApi>, extra: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({ orchestrator: fakeOrchestratorApi(orchestrator), ...extra });
}

const overviewApi = (overview = sampleInfraOverview(), hosts = [sampleHost()]) => ({
  getInfrastructureOverview: vi.fn().mockResolvedValue(overview),
  listHosts: vi.fn().mockResolvedValue(hosts),
});

describe('Infrastructure overview', () => {
  it('shows counts, the remote-execution-disabled banner and links each host to its detail page', async () => {
    const api = apiWith(overviewApi(), {
      listActivity: vi
        .fn()
        .mockResolvedValue(page([sampleActivity({ title: 'Host registered', type: 'host.registered' })])),
    });
    renderApp('/infrastructure', { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('heading', { level: 1, name: 'Infrastructure' })).toBeInTheDocument();
    expect(await screen.findByTestId('remote-disabled-banner')).toHaveTextContent(
      'Remote execution is disabled',
    );
    expect(screen.queryByTestId('emergency-stop-banner')).not.toBeInTheDocument();
    const summary = screen.getByRole('region', { name: 'Infrastructure summary' });
    expect(within(summary).getByText('Registered hosts')).toBeInTheDocument();
    expect(within(summary).getByText('2 / 2')).toBeInTheDocument();
    const row = screen.getByTestId('host-row');
    expect(within(row).getByRole('link', { name: 'Studio workstation' })).toHaveAttribute(
      'href',
      `/infrastructure/hosts/${HOST_ID}`,
    );
    expect(within(row).getByText('Online')).toBeInTheDocument();
    expect(await screen.findByText('Host registered')).toBeInTheDocument();
    expect(api.listActivity).toHaveBeenCalledWith(
      expect.objectContaining({ type: expect.stringContaining('host.') }),
      expect.anything(),
    );
    const cpu = screen.getByRole('progressbar', { name: 'CPU utilization' });
    expect(cpu).toHaveAttribute('aria-valuenow', '12');
    expect(cpu).toHaveAttribute('aria-valuetext', '12%');
  });

  it('shows the emergency stop banner and "No data" for missing utilization', async () => {
    const api = apiWith(
      overviewApi(
        sampleInfraOverview({
          remote_execution_enabled: true,
          emergency_stop: true,
          utilization: [{ host_id: HOST_ID, display_name: 'Studio', cpu_percent: null, memory_percent: 55 }],
          versions: [{ version: '0.4.0', hosts: 1, compatible: false }],
          warnings: [{ host_id: HOST_ID, message: 'Disk almost full' }],
        }),
      ),
      { listActivity: vi.fn().mockResolvedValue(page([])) },
    );
    renderApp('/infrastructure', { auth: await signedInMockAuth(), api });
    expect(await screen.findByTestId('emergency-stop-banner')).toHaveTextContent('Emergency stop is active');
    expect(screen.queryByTestId('remote-disabled-banner')).not.toBeInTheDocument();
    const util = screen.getByTestId('host-utilization');
    expect(within(util).getAllByText('No data')).toHaveLength(2); // CPU null, disk missing
    expect(within(util).getByRole('progressbar', { name: 'Memory utilization' })).toHaveAttribute(
      'aria-valuenow',
      '55',
    );
    expect(screen.getByText('Incompatible — upgrade required')).toBeInTheDocument();
    expect(screen.getByTestId('infra-warning')).toHaveTextContent('Disk almost full');
  });

  it('renders host-supplied text as plain text', async () => {
    const api = apiWith(
      overviewApi(sampleInfraOverview({ warnings: [{ message: XSS }] }), [
        sampleHost({ display_name: XSS, hostname: '<b>bold</b>' }),
      ]),
      { listActivity: vi.fn().mockResolvedValue(page([])) },
    );
    const { container } = renderApp('/infrastructure', { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('link', { name: XSS })).toBeInTheDocument();
    expect(screen.getByTestId('infra-warning')).toHaveTextContent(XSS);
    const main = container.querySelector('main') ?? container;
    expect(main.querySelector('img')).toBeNull();
    expect(main.querySelector('b')).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
  });

  it('uses fluid layouts (no fixed pixel widths) for mobile', async () => {
    const api = apiWith(overviewApi(), { listActivity: vi.fn().mockResolvedValue(page([])) });
    const { container } = renderApp('/infrastructure', { auth: await signedInMockAuth(), api });
    await screen.findByTestId('host-row');
    const main = container.querySelector('main') ?? container;
    const classes = Array.from(main.querySelectorAll('[class]'), (el) => el.getAttribute('class')).join(' ');
    expect(classes).not.toMatch(/(?<![\w-])(?:w|min-w)-\[\d+px\]/);
    for (const el of main.querySelectorAll<HTMLElement>('[style]')) {
      expect(el.style.width).not.toMatch(/px$/);
    }
  });
});

describe('Host enrollment', () => {
  it('shows the token once with copy and register instructions, and clears it on navigation', async () => {
    const user = userEvent.setup();
    const created = sampleEnrollmentTokenCreated();
    const createEnrollmentToken = vi.fn().mockResolvedValue(created);
    const api = apiWith(
      {
        createEnrollmentToken,
        listEnrollmentTokens: vi.fn().mockResolvedValue([]),
        ...overviewApi(),
      },
      { listActivity: vi.fn().mockResolvedValue(page([])) },
    );
    renderApp('/infrastructure/enroll', { auth: await signedInMockAuth(), api });
    await user.type(await screen.findByLabelText('Name (optional)'), 'Studio');
    await user.selectOptions(screen.getByLabelText('Expires after'), '14400');
    await user.click(screen.getByRole('button', { name: 'Create enrollment token' }));
    expect(createEnrollmentToken).toHaveBeenCalledWith({
      name: 'Studio',
      ttl_seconds: 14400,
      project_ids: undefined,
    });
    const panel = await screen.findByTestId('created-token');
    expect(within(panel).getByTestId('token-value')).toHaveTextContent(created.token);
    expect(within(panel).getByText(/shown only once/)).toBeInTheDocument();
    expect(within(panel).getByText(/can register exactly one host/)).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Copy token' })).toBeInTheDocument();
    expect(within(panel).getAllByText(/pml-orchestrator register --token-stdin/).length).toBeGreaterThan(0);
    expect(within(panel).getByText(/python3 -m venv/)).toBeInTheDocument();
    // TTL options never exceed 24 hours.
    const ttlValues = Array.from((screen.getByLabelText('Expires after') as HTMLSelectElement).options, (o) =>
      Number(o.value),
    );
    expect(Math.max(...ttlValues)).toBeLessThanOrEqual(86400);

    await user.click(screen.getByRole('link', { name: 'Overview' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Infrastructure' })).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Enroll host' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Enroll a host' })).toBeInTheDocument();
    expect(screen.queryByTestId('created-token')).not.toBeInTheDocument();
    expect(screen.queryByText(created.token)).not.toBeInTheDocument();
  });

  it('dismisses the token and revokes an active token after confirmation', async () => {
    const user = userEvent.setup();
    const revokeEnrollmentToken = vi.fn().mockResolvedValue({ deleted: true });
    const api = apiWith({
      createEnrollmentToken: vi.fn().mockResolvedValue(sampleEnrollmentTokenCreated()),
      listEnrollmentTokens: vi.fn().mockResolvedValue([sampleEnrollmentToken()]),
      revokeEnrollmentToken,
    });
    renderApp('/infrastructure/enroll', { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Create enrollment token' }));
    await user.click(await screen.findByRole('button', { name: 'I have copied the token' }));
    expect(screen.queryByTestId('created-token')).not.toBeInTheDocument();

    await user.click(within(screen.getByTestId('token-row')).getByRole('button', { name: 'Revoke Studio' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Revoke enrollment token?' });
    expect(revokeEnrollmentToken).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole('button', { name: 'Revoke token' }));
    await waitFor(() => expect(revokeEnrollmentToken).toHaveBeenCalledWith(sampleEnrollmentToken().token_id));
  });
});
