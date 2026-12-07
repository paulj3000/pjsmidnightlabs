import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  fakeApi,
  renderApp,
  sampleAgent,
  sampleDashboard,
  sampleMessage,
  signedInMockAuth,
} from '../../test/utils';

describe('Dashboard', () => {
  it('shows totals, agents and recent messages', async () => {
    const agents = [
      sampleAgent(),
      sampleAgent({
        agent_id: 'agt_ffffffffffffffffffffffffffffffff',
        agent_name: 'Stocks-03',
        latest_status: null,
        latest_project: null,
        latest_message: 'Paper trading analysis completed',
        message_count: 9,
        freshness: 'stale',
        last_reported_at: new Date(Date.now() - 7_200_000).toISOString(),
      }),
    ];
    const api = fakeApi({ getDashboard: vi.fn().mockResolvedValue(sampleDashboard(agents)) });
    renderApp('/dashboard', { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument();
    const stats = await screen.findByRole('region', { name: 'Summary' });
    expect(within(stats).getByText('Total agents').nextSibling).toHaveTextContent('2');
    expect(within(stats).getByText('Messages today').nextSibling).toHaveTextContent('3');
    expect(within(stats).getByText('Active API keys').nextSibling).toHaveTextContent('1');

    const table = screen.getByRole('table');
    expect(within(table).getByText('LAI-15')).toBeInTheDocument();
    expect(within(table).getByText('Stocks-03')).toBeInTheDocument();
    // Freshness and reported status are shown separately.
    expect(within(table).getByText('Reported recently')).toBeInTheDocument();
    expect(within(table).getByText('No recent report')).toBeInTheDocument();
    expect(within(table).getByText('released')).toBeInTheDocument();
    expect(screen.getAllByTestId('message-card')).toHaveLength(1);
    expect(api.getDashboard).toHaveBeenCalledWith(
      expect.objectContaining({ today_start: expect.any(String) }),
      expect.anything(),
    );
  });

  it('sorts and filters the agent table', async () => {
    const agents = [
      sampleAgent({ agent_id: 'agt_1', agent_name: 'Alpha', message_count: 1 }),
      sampleAgent({ agent_id: 'agt_2', agent_name: 'Beta', message_count: 50, freshness: 'stale' }),
    ];
    const api = fakeApi({ getDashboard: vi.fn().mockResolvedValue(sampleDashboard(agents)) });
    const user = userEvent.setup();
    renderApp('/dashboard', { auth: await signedInMockAuth(), api });
    const table = await screen.findByRole('table');
    await user.click(within(table).getByRole('button', { name: /Messages/ }));
    let rows = within(table).getAllByRole('row').slice(1);
    expect(rows[0]).toHaveTextContent('Beta');
    await user.click(within(table).getByRole('button', { name: /Messages/ }));
    rows = within(table).getAllByRole('row').slice(1);
    expect(rows[0]).toHaveTextContent('Alpha');

    await user.selectOptions(screen.getByLabelText('Reporting freshness'), 'stale');
    rows = within(screen.getByRole('table')).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('Beta');
    expect(screen.getByTestId('location')).toHaveTextContent('freshness=stale');

    await user.selectOptions(screen.getByLabelText('Reporting freshness'), '');
    await user.type(screen.getByLabelText('Filter agents'), 'alp');
    rows = within(screen.getByRole('table')).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(1);
  });

  it('shows an empty state for new accounts', async () => {
    const api = fakeApi({
      getDashboard: vi.fn().mockResolvedValue({ ...sampleDashboard([]), recent_messages: [] }),
    });
    renderApp('/dashboard', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('No agents yet')).toBeInTheDocument();
  });

  it('shows an error state with retry when the first load fails', async () => {
    const getDashboard = vi
      .fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValue(sampleDashboard());
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi({ getDashboard }) });
    expect(await screen.findByText('boom')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('table')).toBeInTheDocument();
  });

  it('keeps showing data and an error indicator when a refresh fails', async () => {
    const getDashboard = vi
      .fn()
      .mockResolvedValueOnce(sampleDashboard())
      .mockRejectedValue(new Error('offline'));
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi({ getDashboard }) });
    expect(await screen.findByRole('table')).toBeInTheDocument();
    // No manual refresh button: pages refresh themselves, e.g. when the tab becomes visible again.
    expect(screen.queryByRole('button', { name: 'Refresh now' })).not.toBeInTheDocument();
    expect(screen.getByTestId('refresh-status')).not.toHaveTextContent('Updated');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(await screen.findByTestId('refresh-error')).toHaveTextContent('offline');
    expect(screen.getByRole('table')).toBeInTheDocument();
  });
});

describe('Agents and agent details', () => {
  it('lists agents with filters and links to details', async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    renderApp('/agents', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('LAI-15')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Filter by project'), 'Learning Adventure Island');
    await user.selectOptions(screen.getByLabelText('Sort agents'), 'message_count');
    await waitFor(() =>
      expect(api.listAgents).toHaveBeenLastCalledWith(
        expect.objectContaining({ project: 'Learning Adventure Island', sort: 'message_count' }),
        expect.anything(),
      ),
    );
    await user.click(screen.getByText('LAI-15'));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/agents/agt_'));
  });

  it('shows agent details with dynamically formatted data and history', async () => {
    const api = fakeApi({
      listAgentMessages: vi.fn().mockResolvedValue({
        data: {
          items: [
            sampleMessage(),
            sampleMessage({
              message_id: '01JF3Q9X8Z7Y6W5V4T3S2R1Q0A',
              message: 'Agent started',
              data: { status: 'running', nested: { a: [1] } },
            }),
          ],
        },
        pagination: { limit: 25, next_cursor: 'next-page' },
      }),
    });
    const user = userEvent.setup();
    renderApp('/agents/agt_0123456789abcdef0123456789abcdef', { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('heading', { name: 'LAI-15' })).toBeInTheDocument();
    expect(screen.getByText('Total messages').nextSibling).toHaveTextContent('2');
    const cards = await screen.findAllByTestId('message-card');
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getByText('Ticket')).toBeInTheDocument();
    expect(within(cards[0]).getByText('LAI-JMP-06')).toBeInTheDocument();
    expect(within(cards[0]).getByText('Outcome')).toBeInTheDocument();

    await user.click(within(cards[0]).getByRole('button', { name: 'Raw JSON' }));
    expect(within(cards[0]).getByText(/"ticket": "LAI-JMP-06"/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Next →' }));
    await waitFor(() =>
      expect(api.listAgentMessages).toHaveBeenLastCalledWith(
        'agt_0123456789abcdef0123456789abcdef',
        expect.objectContaining({ cursor: 'next-page' }),
        expect.anything(),
      ),
    );

    await user.selectOptions(screen.getByLabelText('Sort order'), 'asc');
    await waitFor(() =>
      expect(api.listAgentMessages).toHaveBeenLastCalledWith(
        expect.any(String),
        expect.objectContaining({ order: 'asc', cursor: undefined }),
        expect.anything(),
      ),
    );
  });

  it('shows not found for unknown agents', async () => {
    const { ApiError } = await import('../../services/apiClient');
    const api = fakeApi({
      getAgentCorrelation: vi.fn().mockRejectedValue(new ApiError(404, 'not_found', 'Agent not found.')),
    });
    renderApp('/agents/agt_unknown', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('Agent not found')).toBeInTheDocument();
  });
});

describe('Messages', () => {
  it('applies server-side search and explains its scope', async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    renderApp('/messages', { auth: await signedInMockAuth(), api });
    expect(await screen.findAllByTestId('message-card')).toHaveLength(1);
    await user.type(screen.getByLabelText('Search message text'), 'QA');
    expect(await screen.findByTestId('search-scope')).toHaveTextContent('entire message history');
    await waitFor(() =>
      expect(api.listMessages).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: 'QA' }),
        expect.anything(),
      ),
    );
    await user.selectOptions(
      screen.getByLabelText('Filter by agent'),
      'agt_0123456789abcdef0123456789abcdef',
    );
    await waitFor(() =>
      expect(api.listMessages).toHaveBeenLastCalledWith(
        expect.objectContaining({ agent_id: 'agt_0123456789abcdef0123456789abcdef' }),
        expect.anything(),
      ),
    );
  });
});
