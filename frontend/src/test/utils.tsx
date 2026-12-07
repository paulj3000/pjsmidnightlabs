import { render } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import type { ReactElement } from 'react';
import { vi } from 'vitest';
import { AuthProvider } from '../auth/AuthContext';
import { createMockAuth } from '../auth/mockAuth';
import type { AuthService } from '../auth/types';
import { AppRoutes } from '../App';
import type { PmlApi } from '../services/api';
import { fakeQaApi } from './qaFixtures';
import { fakeBudgetsApi } from './budgetsFixtures';
import { fakeOrchestratorApi } from './orchestratorFixtures';
import { fakeIntegrationsApi, fakeWorkApi } from './workFixtures';
import type { Account, Agent, DashboardSummary, Message } from '../types/api';
import {
  page,
  sampleActivity,
  sampleAgentCorrelation,
  sampleGitHubStatus,
  sampleNotifications,
  sampleOverview,
  sampleProject,
  sampleProjectOverview,
  samplePullRequest,
  sampleRepository,
  sampleRepositorySummary,
} from './platformFixtures';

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

export const sampleAccount = (overrides: Partial<Account> = {}): Account => ({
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
  ...overrides,
});

export function fakeApi(overrides: Partial<PmlApi> = {}): PmlApi {
  const notImplemented = () => vi.fn().mockRejectedValue(new Error('not mocked'));
  return {
    qa: fakeQaApi(),
    work: fakeWorkApi(),
    integrations: fakeIntegrationsApi(),
    orchestrator: fakeOrchestratorApi(),
    budgets: fakeBudgetsApi(),
    getAccount: vi.fn().mockResolvedValue(sampleAccount()),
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
    listAgentMessages: vi.fn().mockResolvedValue({
      data: { items: [sampleMessage()] },
      pagination: { limit: 25, next_cursor: null },
    }),
    listMessages: vi.fn().mockResolvedValue({
      data: { items: [sampleMessage()] },
      pagination: { limit: 25, next_cursor: null },
    }),
    getMessage: notImplemented(),
    listApiKeys: vi.fn().mockResolvedValue([]),
    createApiKey: notImplemented(),
    rotateApiKey: notImplemented(),
    revokeApiKey: notImplemented(),
    getOverview: vi.fn().mockResolvedValue(sampleOverview()),
    getRealtimeTicket: vi.fn().mockResolvedValue({ ticket: 'test-ticket', expires_in: 60 }),
    listNotifications: vi.fn().mockResolvedValue(sampleNotifications()),
    dismissNotification: vi.fn().mockResolvedValue({ notification_id: 'ntf_0', dismissed: true }),
    getAgentCorrelation: vi.fn().mockResolvedValue(sampleAgentCorrelation()),
    listAgentExecutions: vi.fn().mockResolvedValue([]),
    listProjects: vi.fn().mockResolvedValue({
      data: { items: [sampleProject()], statuses: [] },
      pagination: { limit: 50, next_cursor: null },
    }),
    createProject: notImplemented(),
    getProject: vi.fn().mockResolvedValue(sampleProject()),
    updateProject: notImplemented(),
    archiveProject: notImplemented(),
    getProjectOverview: vi.fn().mockResolvedValue(sampleProjectOverview()),
    linkProjectRepository: notImplemented(),
    unlinkProjectRepository: notImplemented(),
    linkProjectAgent: notImplemented(),
    unlinkProjectAgent: notImplemented(),
    listActivity: vi.fn().mockResolvedValue(page([sampleActivity()])),
    listAudit: vi.fn().mockResolvedValue(page([])),
    getGitHubStatus: vi.fn().mockResolvedValue(sampleGitHubStatus()),
    connectGitHub: notImplemented(),
    disconnectGitHubInstallation: notImplemented(),
    refreshGitHubInstallation: notImplemented(),
    listRepositories: vi.fn().mockResolvedValue([sampleRepository()]),
    trackRepositories: notImplemented(),
    untrackRepository: notImplemented(),
    syncRepository: notImplemented(),
    getRepository: vi.fn().mockResolvedValue(sampleRepositorySummary()),
    listRepositoryResource: vi.fn().mockResolvedValue(page([])),
    getPullRequest: vi.fn().mockResolvedValue(samplePullRequest()),
    ...overrides,
  };
}
