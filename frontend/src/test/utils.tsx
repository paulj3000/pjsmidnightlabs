import { render } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import type { ReactElement } from 'react';
import { vi } from 'vitest';
import { AuthProvider } from '../auth/AuthContext';
import { createMockAuth } from '../auth/mockAuth';
import type { AuthService } from '../auth/types';
import { AppRoutes } from '../App';
import type { PmlApi } from '../services/api';
import type { Agent, DashboardSummary, Message } from '../types/api';

export function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname + location.search}</div>;
}

export async function signedInMockAuth(
  email = 'owner@example.com',
  password = 'CorrectHorse1!x',
): Promise<AuthService> {
  const auth = createMockAuth();
  await auth.signUp(email, password);
  await auth.confirmSignUp(email, '123456');
  await auth.signIn(email, password);
  return auth;
}

export function renderApp(path: string, { auth, api }: { auth: AuthService; api?: PmlApi }) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider service={auth}>
        <AppRoutes api={api} />
        <Routes>
          <Route path="*" element={<LocationProbe />} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

export function renderWithRouter(ui: ReactElement, path = '/') {
  return render(<MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>);
}

export const sampleMessage = (overrides: Partial<Message> = {}): Message => ({
  message_id: '01JF3Q9X8Z7Y6W5V4T3S2R1Q0P',
  agent_id: 'agt_0123456789abcdef0123456789abcdef',
  agent_name: 'LAI-15',
  api_key_id: 'abcdefghij0123456789',
  received_at: new Date(Date.now() - 60_000).toISOString(),
  processed_at: new Date().toISOString(),
  message: 'Platforming QA completed',
  data: {
    project: 'Learning Adventure Island',
    ticket: 'LAI-JMP-06',
    status: 'released',
    steps: 107,
    refused: 2,
    turns: 61,
    outcome: 'success',
  },
  project: 'Learning Adventure Island',
  status: 'released',
  source: 'api',
  ...overrides,
});

export const sampleAgent = (overrides: Partial<Agent> = {}): Agent => ({
  agent_id: 'agt_0123456789abcdef0123456789abcdef',
  agent_name: 'LAI-15',
  first_reported_at: new Date(Date.now() - 86_400_000).toISOString(),
  last_reported_at: new Date(Date.now() - 60_000).toISOString(),
  latest_message: 'Platforming QA completed',
  latest_message_id: '01JF3Q9X8Z7Y6W5V4T3S2R1Q0P',
  latest_data: { project: 'Learning Adventure Island', status: 'released', steps: 107 },
  latest_status: 'released',
  latest_project: 'Learning Adventure Island',
  message_count: 2,
  freshness: 'recent',
  ...overrides,
});

export function sampleDashboard(agents: Agent[] = [sampleAgent()]): DashboardSummary {
  return {
    generated_at: new Date().toISOString(),
    freshness_minutes: 15,
    totals: {
      agents: agents.length,
      recently_reporting: agents.filter((a) => a.freshness === 'recent').length,
      not_recently_reporting: agents.filter((a) => a.freshness === 'stale').length,
      messages_today: 3,
      messages_today_capped: false,
      messages_last_24h: 4,
      messages_last_24h_capped: false,
      active_api_keys: 1,
    },
    today_start: new Date().toISOString(),
    recent_messages: [sampleMessage()],
    agents,
    agents_truncated: false,
  };
}

export function fakeApi(overrides: Partial<PmlApi> = {}): PmlApi {
  const notImplemented = () => vi.fn().mockRejectedValue(new Error('not mocked'));
  return {
    getAccount: notImplemented(),
    updateAccount: notImplemented(),
    getDashboard: vi.fn().mockResolvedValue(sampleDashboard()),
    listAgents: vi.fn().mockResolvedValue({
      data: {
        items: [sampleAgent()],
        facets: { projects: ['Learning Adventure Island'], statuses: ['released'] },
      },
      pagination: { limit: 50, total: 1, next_cursor: null },
    }),
    getAgent: vi.fn().mockResolvedValue(sampleAgent()),
    listAgentMessages: vi
      .fn()
      .mockResolvedValue({
        data: { items: [sampleMessage()] },
        pagination: { limit: 25, next_cursor: null },
      }),
    listMessages: vi
      .fn()
      .mockResolvedValue({
        data: { items: [sampleMessage()] },
        pagination: { limit: 25, next_cursor: null },
      }),
    getMessage: notImplemented(),
    listApiKeys: vi.fn().mockResolvedValue([]),
    createApiKey: notImplemented(),
    rotateApiKey: notImplemented(),
    revokeApiKey: notImplemented(),
    ...overrides,
  };
}
