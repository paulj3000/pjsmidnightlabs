import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { EmailSettings } from '../../types/notificationsEmail';
import { PROJECT_ID } from '../../test/platformFixtures';
import { fakeOrchestratorApi } from '../../test/orchestratorFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const TYPES = [
  { type: 'job.failed', label: 'Job failure' },
  { type: 'host.offline', label: 'Host offline' },
  { type: 'budget.exhausted', label: 'Budget exhausted' },
];

const emailSettings = (overrides: Partial<EmailSettings> = {}): EmailSettings => ({
  status: 'disabled',
  configured: true,
  enabled: false,
  min_severity: 'warning',
  types: TYPES.map((t) => t.type),
  mode: 'immediate',
  projects: {},
  version: 1,
  sender: 'notifications@example.com',
  recipient: 'owner@example.com',
  recipient_masked: 'o***@example.com',
  recipient_source: 'cognito_verified_claim',
  available_types: TYPES,
  limits: { per_hour: 20, per_day: 100 },
  history_days: 30,
  ...overrides,
});

async function openEmail(api: ReturnType<typeof fakeApi>) {
  const user = userEvent.setup();
  renderApp('/notifications', { auth: await signedInMockAuth(), api });
  await screen.findAllByTestId('warning');
  await user.click(screen.getByText('Email notifications', { selector: 'summary' }));
  return user;
}

describe('Email notification settings', () => {
  it('explains that email is not configured and cannot be enabled', async () => {
    const getEmailSettings = vi
      .fn()
      .mockResolvedValue(
        emailSettings({ status: 'not_configured', configured: false, sender: null, recipient_masked: null }),
      );
    const api = fakeApi({ orchestrator: fakeOrchestratorApi({ getEmailSettings }) });
    await openEmail(api);
    expect(await screen.findByTestId('email-status')).toHaveTextContent(/not configured for this platform/);
    expect(screen.getByRole('checkbox', { name: 'Send email notifications' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Send test email' })).toBeNull();
    expect(screen.queryByText('Per-project overrides')).toBeNull();
  });

  it('enables email without ever asking for an address, and sends a test email', async () => {
    const getEmailSettings = vi.fn().mockResolvedValue(emailSettings());
    const updateEmailSettings = vi
      .fn()
      .mockResolvedValue(
        emailSettings({ status: 'enabled', enabled: true, mode: 'daily_summary', version: 2 }),
      );
    const sendTestEmail = vi.fn().mockResolvedValue({ queued: true, delivery: 'soon' });
    const api = fakeApi({
      orchestrator: fakeOrchestratorApi({ getEmailSettings, updateEmailSettings, sendTestEmail }),
    });
    const user = await openEmail(api);
    const form = await screen.findByRole('form', { name: 'Email notification settings' });
    expect(within(form).queryByRole('textbox')).toBeNull(); // no recipient field
    expect(form).toHaveTextContent('o***@example.com');
    await user.click(within(form).getByRole('checkbox', { name: 'Send email notifications' }));
    await user.selectOptions(within(form).getByLabelText('Delivery'), 'daily_summary');
    await user.click(within(form).getByRole('checkbox', { name: 'Host offline' }));
    await user.click(within(form).getByRole('button', { name: 'Save email settings' }));
    expect(updateEmailSettings).toHaveBeenCalledWith({
      enabled: true,
      min_severity: 'warning',
      mode: 'daily_summary',
      types: ['job.failed', 'budget.exhausted'],
      expected_version: 1,
    });
    expect(await screen.findByText('Email settings saved.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Send test email' }));
    await waitFor(() => expect(sendTestEmail).toHaveBeenCalled());
    expect(await screen.findByText(/Test email queued/)).toBeInTheDocument();
  });

  it('saves and resets per-project overrides and shows delivery history', async () => {
    const getEmailSettings = vi.fn().mockResolvedValue(emailSettings({ status: 'enabled', enabled: true }));
    const updateEmailProject = vi.fn().mockResolvedValue(
      emailSettings({
        status: 'enabled',
        enabled: true,
        version: 2,
        projects: { [PROJECT_ID]: { enabled: false } },
      }),
    );
    const resetEmailProject = vi
      .fn()
      .mockResolvedValue(emailSettings({ status: 'enabled', enabled: true, version: 3 }));
    const listEmailDeliveries = vi.fn().mockResolvedValue({
      data: {
        items: [
          {
            delivery_id: 'eml_1',
            at: '2026-12-07T10:00:00.000Z',
            kind: 'immediate',
            status: 'suppressed',
            reason: 'duplicate within 6 hours',
            subject: '[PJS Midnight Labs] Job failed',
          },
        ],
      },
    });
    const api = fakeApi({
      orchestrator: fakeOrchestratorApi({
        getEmailSettings,
        updateEmailProject,
        resetEmailProject,
        listEmailDeliveries,
      }),
    });
    const user = await openEmail(api);
    await screen.findByText('Per-project overrides');
    const projectSelect = screen.getByRole('combobox', { name: 'Project' });
    await waitFor(() => expect(within(projectSelect).getAllByRole('option').length).toBeGreaterThan(1));
    await user.selectOptions(projectSelect, PROJECT_ID);
    await user.click(screen.getByRole('checkbox', { name: 'Email for this project' }));
    await user.click(screen.getByRole('button', { name: 'Save override' }));
    expect(updateEmailProject).toHaveBeenCalledWith(PROJECT_ID, { enabled: false });
    expect(await screen.findByTestId('email-override')).toHaveTextContent('Email off');
    await user.click(screen.getByRole('button', { name: /Reset override/ }));
    expect(resetEmailProject).toHaveBeenCalledWith(PROJECT_ID);
    await waitFor(() => expect(screen.queryByTestId('email-override')).toBeNull());

    await user.click(screen.getByRole('button', { name: 'Show history' }));
    const row = await screen.findByTestId('email-delivery');
    expect(row).toHaveTextContent('Suppressed');
    expect(row).toHaveTextContent('duplicate within 6 hours');
  });
});
