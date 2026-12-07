import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { NotificationList } from '../../types/platform';
import { PROJECT_ID, sampleNotifications } from '../../test/platformFixtures';
import { fakeOrchestratorApi, sampleCommandCenter } from '../../test/orchestratorFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const STORED_ID = 'ntf_s_01jabcdefghjkmnpqrstvwxyz0';

function v2List(overrides: Partial<NotificationList> = {}): NotificationList {
  const computed = sampleNotifications().items.map((n) => ({
    ...n,
    source: 'computed' as const,
    unread: true,
  }));
  return {
    items: [
      ...computed,
      {
        notification_id: STORED_ID,
        source: 'stored',
        type: 'job.failed',
        code: 'job.failed',
        severity: 'error',
        notification_severity: 'critical',
        title: 'Job TASK-7 failed',
        message: 'Job TASK-7 failed',
        body: 'Exit code 1 <script>x</script>',
        project_id: PROJECT_ID,
        link: '/orchestrator/jobs/job_1',
        unread: true,
        created_at: new Date().toISOString(),
      },
    ],
    count: 3,
    unread_count: 3,
    dismissed_count: 0,
    ...overrides,
  };
}

describe('Notifications v2', () => {
  it('shows unread stored notifications and marks one read', async () => {
    const markNotificationRead = vi.fn().mockResolvedValue({});
    const api = fakeApi({
      listNotifications: vi.fn().mockResolvedValue(v2List()),
      orchestrator: fakeOrchestratorApi({ markNotificationRead }),
    });
    const user = userEvent.setup();
    renderApp('/notifications', { auth: await signedInMockAuth(), api });
    const items = await screen.findAllByTestId('warning');
    expect(items).toHaveLength(3);
    const stored = items[2];
    expect(stored).toHaveAttribute('data-unread', 'true');
    expect(stored).toHaveTextContent('Exit code 1 <script>x</script>');
    expect(stored.querySelector('script')).toBeNull();
    expect(within(stored).getByRole('link', { name: 'Open' })).toHaveAttribute(
      'href',
      '/orchestrator/jobs/job_1',
    );
    // Computed warnings have no read state: only Dismiss.
    expect(within(items[0]).queryByRole('button', { name: /Mark read/ })).toBeNull();
    await user.click(within(stored).getByRole('button', { name: 'Mark read: Job TASK-7 failed' }));
    expect(markNotificationRead).toHaveBeenCalledWith(STORED_ID);
    expect(stored).not.toHaveAttribute('data-unread');
    expect(screen.queryByRole('button', { name: 'Mark all read' })).not.toBeInTheDocument();
  });

  it('marks all read', async () => {
    const markAllNotificationsRead = vi.fn().mockResolvedValue({ updated: 1 });
    const api = fakeApi({
      listNotifications: vi.fn().mockResolvedValue(v2List()),
      orchestrator: fakeOrchestratorApi({ markAllNotificationsRead }),
    });
    const user = userEvent.setup();
    renderApp('/notifications', { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Mark all read' }));
    expect(markAllNotificationsRead).toHaveBeenCalled();
    await waitFor(() => expect(screen.getAllByTestId('warning')[2]).not.toHaveAttribute('data-unread'));
  });

  it('passes unread, project and severity filters to the API', async () => {
    const listNotifications = vi.fn().mockResolvedValue(v2List());
    const api = fakeApi({ listNotifications });
    const user = userEvent.setup();
    renderApp('/notifications', { auth: await signedInMockAuth(), api });
    await screen.findAllByTestId('warning');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Show' }), 'unread');
    await screen.findByRole('option', { name: 'Learning Adventure Island' });
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter by project' }), PROJECT_ID);
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter by severity' }), 'critical');
    await waitFor(() =>
      expect(listNotifications).toHaveBeenLastCalledWith(expect.anything(), {
        status: 'unread',
        project_id: PROJECT_ID,
        severity: 'critical',
      }),
    );
  });

  it('loads and saves preferences', async () => {
    const getNotificationPreferences = vi
      .fn()
      .mockResolvedValue({ muted_types: [], min_severity: 'info', email: false });
    const updateNotificationPreferences = vi
      .fn()
      .mockResolvedValue({ muted_types: ['job.started'], min_severity: 'warning', email: false });
    const api = fakeApi({
      orchestrator: fakeOrchestratorApi({ getNotificationPreferences, updateNotificationPreferences }),
    });
    const user = userEvent.setup();
    renderApp('/notifications', { auth: await signedInMockAuth(), api });
    await screen.findAllByTestId('warning');
    expect(getNotificationPreferences).not.toHaveBeenCalled();
    await user.click(screen.getByText('Notification preferences'));
    const severity = await screen.findByLabelText('Minimum severity');
    await user.selectOptions(severity, 'warning');
    await user.click(screen.getByRole('checkbox', { name: 'Job started' }));
    // v0.5.1: email moved to its own section (optional SES delivery); the old disabled checkbox is gone.
    expect(screen.queryByRole('checkbox', { name: /Email notifications/ })).toBeNull();
    expect(screen.getByText(/Email notifications are configured separately/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Save preferences' }));
    expect(updateNotificationPreferences).toHaveBeenCalledWith({
      muted_types: ['job.started'],
      min_severity: 'warning',
      email: false,
    });
    expect(await screen.findByText('Preferences saved.')).toBeInTheDocument();
  });

  it('uses the unread count for the inbox badge', async () => {
    const api = fakeApi({
      listNotifications: vi.fn().mockResolvedValue(v2List({ count: 3, unread_count: 5 })),
    });
    renderApp('/dashboard', { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('link', { name: 'Notifications (5 unread)' })).toBeInTheDocument();
  });
});

describe('Project command center', () => {
  it('renders the command center tab', async () => {
    const getCommandCenter = vi.fn().mockResolvedValue(sampleCommandCenter());
    const api = fakeApi({ orchestrator: fakeOrchestratorApi({ getCommandCenter }) });
    renderApp(`/projects/${PROJECT_ID}/command-center`, { auth: await signedInMockAuth(), api });
    const cc = await screen.findByTestId('command-center');
    expect(getCommandCenter).toHaveBeenCalledWith(PROJECT_ID, expect.anything());
    expect(within(cc).getByText('One task is blocked')).toBeInTheDocument();
    expect(within(cc).getByText('4/10')).toBeInTheDocument();
    expect(within(cc).getAllByTestId('cc-job')).toHaveLength(1);
    expect(within(cc).getByText('acme/app')).toBeInTheDocument();
    expect(within(cc).getByText('Beta')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Command center' })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/command-center`,
    );
  });

  it('shows an error when the command center cannot be loaded', async () => {
    renderApp(`/projects/${PROJECT_ID}/command-center`, { auth: await signedInMockAuth(), api: fakeApi() });
    expect(await screen.findByText(/command center could not be loaded/)).toBeInTheDocument();
  });
});
