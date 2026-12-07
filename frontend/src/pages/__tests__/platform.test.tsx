import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../services/apiClient';
import {
  AGENT_ID,
  PROJECT_ID,
  REPO_ID,
  page,
  sampleActivity,
  sampleAgentCorrelation,
  sampleGitHubStatus,
  sampleNotifications,
  sampleProject,
  samplePullRequest,
  sampleRepository,
} from '../../test/platformFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

describe('Navigation', () => {
  it('shows the v0.2 modules in the sidebar and every module renders a real page', async () => {
    const auth = await signedInMockAuth();
    const api = fakeApi();
    const user = userEvent.setup();
    renderApp('/dashboard', { auth, api });
    const nav = await screen.findByRole('navigation', { name: 'Dashboard' });
    for (const label of ['Dashboard', 'Projects', 'Agents', 'GitHub', 'Activity', 'Settings']) {
      expect(within(nav).getByRole('link', { name: new RegExp(label) })).toBeInTheDocument();
    }
    const expectations: [string, string][] = [
      ['Projects', 'Projects'],
      ['GitHub', 'GitHub'],
      ['Activity', 'Activity'],
      ['Settings', 'Settings'],
      ['Agents', 'Agents'],
    ];
    for (const [link, heading] of expectations) {
      await user.click(within(nav).getByRole('link', { name: new RegExp(`^\\W*${link}$`) }));
      expect(await screen.findByRole('heading', { level: 1, name: heading })).toBeInTheDocument();
    }
  });

  it('shows the platform overview with recent activity where "Needs attention" used to be', async () => {
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi() });
    const region = await screen.findByRole('region', { name: 'Platform overview' });
    expect(within(region).getByText('Agents online').nextSibling).toHaveTextContent('1');
    // Attention items now live in the notifications inbox, not on the dashboard.
    expect(screen.queryByRole('region', { name: 'Needs attention' })).not.toBeInTheDocument();
    const activity = screen.getByRole('region', { name: 'Recent activity' });
    const builds = screen.getByRole('region', { name: 'Latest builds' });
    // Recent activity shares the two-column row with Latest builds (first column).
    expect(activity.parentElement).toBe(builds.parentElement);
    expect(activity.compareDocumentPosition(builds) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe('Notifications inbox', () => {
  it('shows a count pill next to the avatar and links to /notifications', async () => {
    const user = userEvent.setup();
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi() });
    const inbox = await screen.findByRole('link', { name: 'Notifications (2 unread)' });
    expect(within(inbox).getByTestId('notification-count')).toHaveTextContent('2');
    // The inbox sits to the left of the user menu (avatar).
    const menu = screen.getByRole('button', { name: 'Open user menu' });
    expect(menu.compareDocumentPosition(inbox) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    await user.click(inbox);
    expect(await screen.findByRole('heading', { level: 1, name: 'Notifications' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/notifications');
    expect(await screen.findAllByTestId('warning')).toHaveLength(2);
  });

  it('hides the pill when nothing needs attention', async () => {
    const api = fakeApi({
      listNotifications: vi.fn().mockResolvedValue({ items: [], count: 0, dismissed_count: 0 }),
    });
    renderApp('/notifications', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/all caught up/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Notifications' })).toBeInTheDocument();
    expect(screen.queryByTestId('notification-count')).not.toBeInTheDocument();
  });

  it('dismisses a notification and refreshes the inbox count', async () => {
    const list = vi
      .fn()
      .mockResolvedValueOnce(sampleNotifications())
      .mockResolvedValueOnce(sampleNotifications())
      .mockResolvedValue(
        sampleNotifications({ items: sampleNotifications().items.slice(1), count: 1, dismissed_count: 1 }),
      );
    const dismiss = vi
      .fn()
      .mockResolvedValue({ notification_id: 'ntf_000000000000000000000001', dismissed: true });
    const api = fakeApi({ listNotifications: list, dismissNotification: dismiss });
    const user = userEvent.setup();
    renderApp('/notifications', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('warning')).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: /Dismiss: Pull request #42/ }));
    expect(dismiss).toHaveBeenCalledWith('ntf_000000000000000000000001');
    expect(screen.getAllByTestId('warning')).toHaveLength(1);
    expect(screen.queryByText(/Pull request #42/)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(
        within(screen.getByRole('link', { name: /Notifications \(1 unread\)/ })).getByTestId(
          'notification-count',
        ),
      ).toHaveTextContent('1'),
    );
  });

  it('restores an item when dismissing fails', async () => {
    const api = fakeApi({
      dismissNotification: vi.fn().mockRejectedValue(new ApiError(503, 'service_unavailable', 'Try later')),
    });
    const user = userEvent.setup();
    renderApp('/notifications', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('warning')).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: /Dismiss: Builder/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not dismiss/);
    expect(screen.getAllByTestId('warning')).toHaveLength(2);
  });
});

describe('Projects', () => {
  it('lists projects and creates a new one', async () => {
    const created = sampleProject({ project_id: 'prj_ffffffffffffffffffffffffffffffff', name: 'New Game' });
    const api = fakeApi({ createProject: vi.fn().mockResolvedValue(created) });
    const user = userEvent.setup();
    renderApp('/projects', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('project-row')).toHaveLength(1);
    expect(screen.getByText('Learning Adventure Island')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /New project/ }));
    await user.type(screen.getByLabelText('Project name'), 'New Game');
    await user.click(screen.getByRole('button', { name: 'Create project' }));
    expect(api.createProject).toHaveBeenCalledWith(expect.objectContaining({ name: 'New Game' }));
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(
        '/projects/prj_ffffffffffffffffffffffffffffffff',
      ),
    );
  });

  it('passes list filters to the API', async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    renderApp('/projects', { auth: await signedInMockAuth(), api });
    await screen.findAllByTestId('project-row');
    await user.selectOptions(screen.getByLabelText('Filter by status'), 'testing');
    await waitFor(() =>
      expect(api.listProjects).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: 'testing' }),
        expect.anything(),
      ),
    );
  });

  it('renders every project tab from a URL', async () => {
    const auth = await signedInMockAuth();
    const cases: [string, () => Promise<unknown>][] = [
      ['', () => screen.findByRole('heading', { level: 1, name: /Learning Adventure Island/ })],
      ['/agents', () => screen.findByText('LAI-15')],
      ['/repositories', () => screen.findAllByText('demo-org/web')],
      ['/branches', () => screen.findByText('feature/jump')],
      ['/pull-requests', () => screen.findAllByTestId('pr-row')],
      ['/issues', () => screen.findByText(/Jump feels floaty/)],
      ['/builds', () => screen.findByRole('heading', { level: 1, name: /Learning Adventure Island/ })],
      ['/activity', () => screen.findAllByTestId('activity-item')],
      ['/settings', () => screen.findByRole('button', { name: /Archive/ })],
    ];
    for (const [suffix, check] of cases) {
      const { unmount } = renderApp(`/projects/${PROJECT_ID}${suffix}`, { auth, api: fakeApi() });
      await check();
      unmount();
    }
  });

  it('shows not found for an unknown project', async () => {
    const api = fakeApi({
      getProjectOverview: vi.fn().mockRejectedValue(new ApiError(404, 'not_found', 'Project not found.')),
    });
    renderApp('/projects/prj_unknown', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/not found/i)).toBeInTheDocument();
  });
});

describe('GitHub', () => {
  it('shows connections, tracked repositories and available repositories', async () => {
    const api = fakeApi({
      listRepositories: vi
        .fn()
        .mockResolvedValue([
          sampleRepository(),
          sampleRepository({ repo_id: '900002', full_name: 'demo-org/api', name: 'api', tracked: false }),
        ]),
      trackRepositories: vi.fn().mockResolvedValue({ tracked: ['900002'] }),
    });
    const user = userEvent.setup();
    renderApp('/github', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('demo-org')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Connect another account/ })).toHaveAttribute(
      'href',
      sampleGitHubStatus().install_url,
    );
    expect(await screen.findAllByTestId('tracked-repo')).toHaveLength(1);
    await user.click(screen.getByRole('checkbox', { name: /demo-org\/api/ }));
    await user.click(screen.getByRole('button', { name: 'Track selected (1)' }));
    expect(api.trackRepositories).toHaveBeenCalledWith(['900002']);
  });

  it('explains when the GitHub App is not configured', async () => {
    const api = fakeApi({
      getGitHubStatus: vi.fn().mockResolvedValue(
        sampleGitHubStatus({
          configured: false,
          installations: [],
          install_url: null,
          setup_hint: 'Register the App.',
        }),
      ),
      listRepositories: vi.fn().mockResolvedValue([]),
    });
    renderApp('/github', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('GitHub App not configured')).toBeInTheDocument();
    expect(screen.getByText('Register the App.')).toBeInTheDocument();
  });

  it('exchanges the callback code through the backend', async () => {
    const api = fakeApi({
      connectGitHub: vi.fn().mockResolvedValue({ connected: [1001], skipped: [], installations: [] }),
    });
    renderApp('/github/callback?code=abc&state=signed&installation_id=1001&setup_action=install', {
      auth: await signedInMockAuth(),
      api,
    });
    expect(await screen.findByText(/Connected 1 GitHub installation/)).toBeInTheDocument();
    expect(api.connectGitHub).toHaveBeenCalledWith({
      code: 'abc',
      state: 'signed',
      installation_id: 1001,
      setup_action: 'install',
    });
  });

  it('reports a missing callback code without calling the API', async () => {
    const api = fakeApi({ connectGitHub: vi.fn() });
    renderApp('/github/callback', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/did not return an authorization/)).toBeInTheDocument();
    expect(api.connectGitHub).not.toHaveBeenCalled();
  });

  it('shows repository detail tabs backed by the resource API', async () => {
    const api = fakeApi({
      listRepositoryResource: vi.fn().mockResolvedValue(page([samplePullRequest()], 'cur-2')),
    });
    const user = userEvent.setup();
    renderApp(`/github/repositories/${REPO_ID}/pulls`, { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('pr-row')).toHaveLength(1);
    expect(api.listRepositoryResource).toHaveBeenCalledWith(
      REPO_ID,
      'pulls',
      expect.objectContaining({ state: 'open' }),
      expect.anything(),
    );
    await user.click(screen.getByRole('button', { name: 'Next →' }));
    await waitFor(() =>
      expect(api.listRepositoryResource).toHaveBeenLastCalledWith(
        REPO_ID,
        'pulls',
        expect.objectContaining({ cursor: 'cur-2' }),
        expect.anything(),
      ),
    );
    await user.click(screen.getByRole('link', { name: /#42 Add jump physics/ }));
    expect(await screen.findByRole('heading', { name: 'Checks on the head commit' })).toBeInTheDocument();
  });

  it('shows pull request checks for the head commit', async () => {
    const api = fakeApi({
      listRepositoryResource: vi.fn().mockResolvedValue(
        page([
          {
            check_id: 1,
            name: 'unit-tests',
            status: 'completed',
            conclusion: 'failure',
            head_sha: 'b'.repeat(40),
            started_at: null,
            completed_at: null,
            html_url: 'https://github.com/demo-org/web/runs/1',
            app: 'GitHub Actions',
          },
        ]),
      ),
    });
    renderApp(`/github/repositories/${REPO_ID}/pulls/42`, { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('check-row')).toHaveLength(1);
    expect(api.listRepositoryResource).toHaveBeenCalledWith(
      REPO_ID,
      'checks',
      expect.objectContaining({ sha: 'b'.repeat(40) }),
      expect.anything(),
    );
  });
});

describe('Activity', () => {
  it('filters the timeline, hides heartbeats by default and expands details', async () => {
    const api = fakeApi({ listActivity: vi.fn().mockResolvedValue(page([sampleActivity()], 'next')) });
    const user = userEvent.setup();
    renderApp('/activity', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('activity-item')).toHaveLength(1);
    expect(api.listActivity).toHaveBeenLastCalledWith(
      expect.objectContaining({ include_heartbeats: undefined }),
      expect.anything(),
    );
    await user.click(screen.getByLabelText(/Show heartbeats/));
    await waitFor(() =>
      expect(api.listActivity).toHaveBeenLastCalledWith(
        expect.objectContaining({ include_heartbeats: 'true' }),
        expect.anything(),
      ),
    );
    await user.selectOptions(await screen.findByLabelText('Repository'), REPO_ID);
    await waitFor(() =>
      expect(api.listActivity).toHaveBeenLastCalledWith(
        expect.objectContaining({ repo_id: REPO_ID }),
        expect.anything(),
      ),
    );
    expect(screen.getByTestId('location')).toHaveTextContent(`repo_id=${REPO_ID}`);
    await user.click(screen.getByRole('button', { name: 'Next →' }));
    await waitFor(() =>
      expect(api.listActivity).toHaveBeenLastCalledWith(
        expect.objectContaining({ cursor: 'next' }),
        expect.anything(),
      ),
    );
    await user.click(screen.getAllByText('Details')[0]);
    expect(screen.getAllByText('Number').length).toBeGreaterThan(0);
  });

  it('renders submitted text as text, never as HTML', async () => {
    const hostile = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=1</script>';
    const api = fakeApi({
      listActivity: vi.fn().mockResolvedValue(page([sampleActivity({ title: hostile, summary: hostile })])),
    });
    renderApp('/activity', { auth: await signedInMockAuth(), api });
    expect((await screen.findAllByText(hostile)).length).toBeGreaterThan(0);
    expect(document.querySelector('img[src="x"]')).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
  });
});

describe('Agent detail', () => {
  it('separates reported status from connectivity and shows GitHub correlation', async () => {
    const api = fakeApi({
      getAgentCorrelation: vi.fn().mockResolvedValue(
        sampleAgentCorrelation({
          agent: {
            ...sampleAgentCorrelation().agent,
            agent_status: 'working',
            connectivity: 'offline',
            effective_status: 'offline',
          },
        }),
      ),
    });
    renderApp(`/agents/${AGENT_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('heading', { level: 1, name: 'LAI-15' })).toBeInTheDocument();
    expect(screen.getAllByText(/Offline/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Reported: working/)).toBeInTheDocument();
    const warnings = screen.getAllByTestId('warning');
    expect(warnings.some((w) => w.getAttribute('data-code') === 'insufficient_information')).toBe(true);
    expect(screen.getByRole('heading', { name: 'GitHub' })).toBeInTheDocument();
    expect(screen.getAllByText(/Add jump physics/).length).toBeGreaterThan(0);
  });

  it('only renders https external links', async () => {
    const api = fakeApi({
      getAgentCorrelation: vi.fn().mockResolvedValue(
        sampleAgentCorrelation({
          correlation: {
            ...sampleAgentCorrelation().correlation,
            pull_request: samplePullRequest({ html_url: 'javascript:alert(1)' }),
          },
        }),
      ),
    });
    renderApp(`/agents/${AGENT_ID}`, { auth: await signedInMockAuth(), api });
    await screen.findByRole('heading', { level: 1, name: 'LAI-15' });
    const anchors = Array.from(document.querySelectorAll('a[href]'));
    expect(anchors.some((a) => a.getAttribute('href')?.startsWith('javascript:'))).toBe(false);
  });
});

describe('Settings', () => {
  it('shows the audit log', async () => {
    const api = fakeApi({
      getAccount: vi.fn().mockResolvedValue({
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
        agent_count: 1,
      }),
      listAudit: vi.fn().mockResolvedValue(
        page([
          {
            event_id: 'e1',
            occurred_at: '2026-01-02T00:00:00.000Z',
            actor: 'owner@example.com',
            action: 'project.created',
            target_type: 'project',
            target_id: PROJECT_ID,
            details: null,
          },
        ]),
      ),
    });
    renderApp('/settings', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('audit-row')).toHaveLength(1);
    expect(screen.getByLabelText('Heartbeat offline after (minutes)')).toHaveValue(15);
  });
});
