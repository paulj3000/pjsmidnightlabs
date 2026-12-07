import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { Account } from '../../types/api';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const account: Account = {
  account_id: 'acct_0123456789abcdef0123456789abcdef',
  display_name: 'Paul',
  email: 'owner@example.com',
  status: 'active',
  created_at: '2026-01-01T00:00:00.000Z',
  updated_at: '2026-01-01T00:00:00.000Z',
  preferences: {
    freshness_minutes: 15,
    timezone: 'local',
    date_format: 'locale',
    heartbeat_warning_minutes: 5,
    heartbeat_offline_minutes: 15,
  },
  usage_limits: {
    rate_limit_per_minute: 600,
    daily_message_quota: 100000,
    max_agents: 1000,
    max_api_keys: 25,
  },
  agent_count: 3,
};

describe('Account settings', () => {
  it('shows account details and saves preferences', async () => {
    const updateAccount = vi.fn().mockResolvedValue({ ...account, display_name: 'Paul J' });
    const user = userEvent.setup();
    renderApp('/settings', {
      auth: await signedInMockAuth(),
      api: fakeApi({ getAccount: vi.fn().mockResolvedValue(account), updateAccount }),
    });
    expect(await screen.findByText(account.account_id)).toBeInTheDocument();
    expect(screen.getByText('600')).toBeInTheDocument();
    const name = screen.getByLabelText('Display name');
    await user.clear(name);
    await user.type(name, 'Paul J');
    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(updateAccount).toHaveBeenCalledWith({
      display_name: 'Paul J',
      preferences: {
        freshness_minutes: 15,
        date_format: 'locale',
        heartbeat_warning_minutes: 5,
        heartbeat_offline_minutes: 15,
      },
    });
    expect(await screen.findByText('Settings saved.')).toBeInTheDocument();
  });

  it('changes the password', async () => {
    const auth = await signedInMockAuth('pw@example.com', 'CorrectHorse1!x');
    const user = userEvent.setup();
    renderApp('/settings', { auth, api: fakeApi({ getAccount: vi.fn().mockResolvedValue(account) }) });
    await user.type(await screen.findByLabelText('Current password'), 'CorrectHorse1!x');
    await user.type(screen.getByLabelText('New password'), 'AnotherGood123');
    await user.click(screen.getByRole('button', { name: 'Change password' }));
    expect(await screen.findByText('Password changed.')).toBeInTheDocument();
  });
});

describe('Integration and docs', () => {
  it('shows integration examples for every language', async () => {
    const user = userEvent.setup();
    renderApp('/integration', { auth: await signedInMockAuth(), api: fakeApi() });
    for (const label of [
      'Python SDK',
      'Python (requests)',
      'Bash / curl',
      'Node.js',
      'JavaScript',
      'PowerShell',
    ]) {
      await user.click(await screen.findByRole('tab', { name: label }));
      expect(screen.getByRole('tabpanel')).toBeInTheDocument();
    }
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Invoke-RestMethod');
  });

  it('renders public documentation', async () => {
    const { createMockAuth } = await import('../../auth/mockAuth');
    renderApp('/docs/integration', { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: 'Integration' })).toBeInTheDocument();
    expect(screen.getByText('payload_too_large')).toBeInTheDocument();
  });
});
