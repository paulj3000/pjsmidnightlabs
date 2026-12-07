import type {
  Account,
  Agent,
  AgentListResponse,
  ApiKey,
  CreatedApiKey,
  DashboardSummary,
  Message,
  Preferences,
} from '../types/api';
import type {
  ActivityEvent,
  AgentCorrelation,
  AuditEvent,
  Execution,
  GitHubInstallation,
  GitHubStatus,
  NotificationList,
  PlatformOverview,
  Project,
  ProjectInput,
  ProjectOverview,
  ProjectStatus,
  PullRequest,
  Repository,
  RepositoryResources,
  RepositorySummary,
} from '../types/platform';
import type { ApiClient, ApiResult } from './apiClient';
import { createIntegrationsApi, type IntegrationsApi } from './integrationsApi';
import { createOrchestratorApi, type OrchestratorApi } from './orchestratorApi';
import { createAiApi, type AiApi } from './aiApi';
import { createBudgetsApi, type BudgetsApi } from './budgetsApi';
import { createQaApi, type QaApi } from './qaApi';
import { createReadinessApi, type ReadinessApi } from './readinessApi';
import { createWorkApi, type WorkApi } from './workApi';

export type Query = Record<string, string | number | undefined | null>;

export interface PmlApi {
  /** v0.3 QA Manager. */
  qa: QaApi;
  work: WorkApi;
  integrations: IntegrationsApi;
  orchestrator: OrchestratorApi;
  budgets: BudgetsApi;
  /** v0.5.1 production readiness (optional so existing test doubles stay valid). */
  readiness?: ReadinessApi;
  /** v0.5.2 AI API (separate base URL, same session; optional so existing test doubles stay valid). */
  ai?: AiApi;
  getAccount(signal?: AbortSignal): Promise<Account>;
  updateAccount(patch: { display_name?: string; preferences?: Partial<Preferences> }): Promise<Account>;
  getDashboard(query: Query, signal?: AbortSignal): Promise<DashboardSummary>;
  listAgents(query: Query, signal?: AbortSignal): Promise<ApiResult<AgentListResponse>>;
  getAgent(agentId: string, signal?: AbortSignal): Promise<Agent>;
  listAgentMessages(
    agentId: string,
    query: Query,
    signal?: AbortSignal,
  ): Promise<ApiResult<{ items: Message[] }>>;
  listMessages(query: Query, signal?: AbortSignal): Promise<ApiResult<{ items: Message[] }>>;
  getMessage(messageId: string, signal?: AbortSignal): Promise<Message>;
  listApiKeys(signal?: AbortSignal): Promise<ApiKey[]>;
  createApiKey(name: string, expiresAt?: string): Promise<CreatedApiKey>;
  rotateApiKey(keyId: string, gracePeriodMinutes?: number): Promise<CreatedApiKey>;
  revokeApiKey(keyId: string): Promise<ApiKey>;

  // ---- v0.2: overview, agents
  getOverview(query: Query, signal?: AbortSignal): Promise<PlatformOverview>;
  /** v0.5: optional `query` filters (`project_id`, `severity`, `status: unread|all`, `cursor`). */
  listNotifications(signal?: AbortSignal, query?: Query): Promise<NotificationList>;
  /** Single-use ticket for opening the live-updates WebSocket. */
  getRealtimeTicket(): Promise<{ ticket: string; expires_in: number }>;
  dismissNotification(notificationId: string): Promise<{ notification_id: string; dismissed: boolean }>;
  getAgentCorrelation(agentId: string, signal?: AbortSignal): Promise<AgentCorrelation>;
  listAgentExecutions(agentId: string, signal?: AbortSignal): Promise<Execution[]>;

  // ---- projects
  listProjects(
    query: Query,
    signal?: AbortSignal,
  ): Promise<ApiResult<{ items: Project[]; statuses: ProjectStatus[] }>>;
  createProject(input: ProjectInput): Promise<Project>;
  getProject(projectId: string, signal?: AbortSignal): Promise<Project>;
  updateProject(projectId: string, patch: ProjectInput): Promise<Project>;
  archiveProject(projectId: string): Promise<Project>;
  getProjectOverview(projectId: string, signal?: AbortSignal): Promise<ProjectOverview>;
  linkProjectRepository(projectId: string, repoId: string): Promise<Project>;
  unlinkProjectRepository(projectId: string, repoId: string): Promise<Project>;
  linkProjectAgent(projectId: string, agentId: string): Promise<Project>;
  unlinkProjectAgent(projectId: string, agentId: string): Promise<Project>;

  // ---- activity and audit
  listActivity(query: Query, signal?: AbortSignal): Promise<ApiResult<{ items: ActivityEvent[] }>>;
  listAudit(query: Query, signal?: AbortSignal): Promise<ApiResult<{ items: AuditEvent[] }>>;

  // ---- GitHub
  getGitHubStatus(signal?: AbortSignal): Promise<GitHubStatus>;
  connectGitHub(input: {
    code: string;
    state: string;
    installation_id?: number;
    setup_action?: string;
  }): Promise<{
    connected: number[];
    skipped: { installation_id: number; reason: string }[];
    installations: GitHubInstallation[];
  }>;
  disconnectGitHubInstallation(installationId: number): Promise<{ repositories_revoked: number }>;
  refreshGitHubInstallation(installationId: number): Promise<Repository[]>;
  listRepositories(query: Query, signal?: AbortSignal): Promise<Repository[]>;
  trackRepositories(repoIds: string[]): Promise<{ tracked: string[] }>;
  untrackRepository(repoId: string): Promise<Repository>;
  syncRepository(repoId: string): Promise<Repository>;
  getRepository(repoId: string, signal?: AbortSignal): Promise<RepositorySummary>;
  listRepositoryResource<K extends keyof RepositoryResources>(
    repoId: string,
    resource: K,
    query: Query,
    signal?: AbortSignal,
  ): Promise<ApiResult<{ items: RepositoryResources[K][] }>>;
  getPullRequest(repoId: string, number: number, signal?: AbortSignal): Promise<PullRequest>;
}

const enc = encodeURIComponent;

export function createApi(client: ApiClient, aiClient?: ApiClient): PmlApi {
  return {
    ai: createAiApi(aiClient),
    qa: createQaApi(client),
    work: createWorkApi(client),
    integrations: createIntegrationsApi(client),
    orchestrator: createOrchestratorApi(client),
    budgets: createBudgetsApi(client),
    readiness: createReadinessApi(client),
    getAccount: async (signal) => (await client.request<Account>('/v1/account', { signal })).data,
    updateAccount: async (patch) =>
      (await client.request<Account>('/v1/account', { method: 'PATCH', body: patch })).data,
    getDashboard: async (query, signal) =>
      (await client.request<DashboardSummary>('/v1/dashboard', { query, signal })).data,
    listAgents: (query, signal) => client.request<AgentListResponse>('/v1/agents', { query, signal }),
    getAgent: async (agentId, signal) =>
      (await client.request<Agent>(`/v1/agents/${enc(agentId)}`, { signal })).data,
    listAgentMessages: (agentId, query, signal) =>
      client.request<{ items: Message[] }>(`/v1/agents/${enc(agentId)}/messages`, { query, signal }),
    listMessages: (query, signal) => client.request<{ items: Message[] }>('/v1/messages', { query, signal }),
    getMessage: async (messageId, signal) =>
      (await client.request<Message>(`/v1/messages/${enc(messageId)}`, { signal })).data,
    listApiKeys: async (signal) =>
      (await client.request<{ items: ApiKey[] }>('/v1/api-keys', { signal })).data.items,
    createApiKey: async (name, expiresAt) =>
      (
        await client.request<CreatedApiKey>('/v1/api-keys', {
          method: 'POST',
          body: expiresAt ? { name, expires_at: expiresAt } : { name },
        })
      ).data,
    rotateApiKey: async (keyId, gracePeriodMinutes = 0) =>
      (
        await client.request<CreatedApiKey>(`/v1/api-keys/${enc(keyId)}/rotate`, {
          method: 'POST',
          body: { grace_period_minutes: gracePeriodMinutes },
        })
      ).data,
    revokeApiKey: async (keyId) =>
      (await client.request<ApiKey>(`/v1/api-keys/${enc(keyId)}`, { method: 'DELETE' })).data,

    getRealtimeTicket: async () =>
      (
        await client.request<{ ticket: string; expires_in: number }>('/v1/realtime/ticket', {
          method: 'POST',
        })
      ).data,
    listNotifications: async (signal, query) =>
      (await client.request<NotificationList>('/v1/notifications', { signal, query })).data,
    dismissNotification: async (notificationId) =>
      (
        await client.request<{ notification_id: string; dismissed: boolean }>(
          `/v1/notifications/${enc(notificationId)}/dismiss`,
          { method: 'POST' },
        )
      ).data,
    getOverview: async (query, signal) =>
      (await client.request<PlatformOverview>('/v1/overview', { query, signal })).data,
    getAgentCorrelation: async (agentId, signal) =>
      (await client.request<AgentCorrelation>(`/v1/agents/${enc(agentId)}/correlation`, { signal })).data,
    listAgentExecutions: async (agentId, signal) =>
      (await client.request<{ items: Execution[] }>(`/v1/agents/${enc(agentId)}/executions`, { signal })).data
        .items,

    listProjects: (query, signal) =>
      client.request<{ items: Project[]; statuses: ProjectStatus[] }>('/v1/projects', { query, signal }),
    createProject: async (input) =>
      (await client.request<Project>('/v1/projects', { method: 'POST', body: input })).data,
    getProject: async (projectId, signal) =>
      (await client.request<Project>(`/v1/projects/${enc(projectId)}`, { signal })).data,
    updateProject: async (projectId, patch) =>
      (await client.request<Project>(`/v1/projects/${enc(projectId)}`, { method: 'PATCH', body: patch }))
        .data,
    archiveProject: async (projectId) =>
      (await client.request<Project>(`/v1/projects/${enc(projectId)}/archive`, { method: 'POST', body: {} }))
        .data,
    getProjectOverview: async (projectId, signal) =>
      (await client.request<ProjectOverview>(`/v1/projects/${enc(projectId)}/overview`, { signal })).data,
    linkProjectRepository: async (projectId, repoId) =>
      (
        await client.request<Project>(`/v1/projects/${enc(projectId)}/repositories/${enc(repoId)}`, {
          method: 'PUT',
        })
      ).data,
    unlinkProjectRepository: async (projectId, repoId) =>
      (
        await client.request<Project>(`/v1/projects/${enc(projectId)}/repositories/${enc(repoId)}`, {
          method: 'DELETE',
        })
      ).data,
    linkProjectAgent: async (projectId, agentId) =>
      (
        await client.request<Project>(`/v1/projects/${enc(projectId)}/agents/${enc(agentId)}`, {
          method: 'PUT',
        })
      ).data,
    unlinkProjectAgent: async (projectId, agentId) =>
      (
        await client.request<Project>(`/v1/projects/${enc(projectId)}/agents/${enc(agentId)}`, {
          method: 'DELETE',
        })
      ).data,

    listActivity: (query, signal) =>
      client.request<{ items: ActivityEvent[] }>('/v1/activity', { query, signal }),
    listAudit: (query, signal) => client.request<{ items: AuditEvent[] }>('/v1/audit', { query, signal }),

    getGitHubStatus: async (signal) => (await client.request<GitHubStatus>('/v1/github', { signal })).data,
    connectGitHub: async (input) =>
      (
        await client.request<{
          connected: number[];
          skipped: { installation_id: number; reason: string }[];
          installations: GitHubInstallation[];
        }>('/v1/github/installations', { method: 'POST', body: input })
      ).data,
    disconnectGitHubInstallation: async (installationId) =>
      (
        await client.request<{ repositories_revoked: number }>(
          `/v1/github/installations/${enc(String(installationId))}`,
          { method: 'DELETE' },
        )
      ).data,
    refreshGitHubInstallation: async (installationId) =>
      (
        await client.request<{ items: Repository[] }>(
          `/v1/github/installations/${enc(String(installationId))}/refresh`,
          { method: 'POST', body: {} },
        )
      ).data.items,
    listRepositories: async (query, signal) =>
      (await client.request<{ items: Repository[] }>('/v1/github/repositories', { query, signal })).data
        .items,
    trackRepositories: async (repoIds) =>
      (
        await client.request<{ tracked: string[] }>('/v1/github/repositories', {
          method: 'POST',
          body: { repo_ids: repoIds },
        })
      ).data,
    untrackRepository: async (repoId) =>
      (await client.request<Repository>(`/v1/github/repositories/${enc(repoId)}`, { method: 'DELETE' })).data,
    syncRepository: async (repoId) =>
      (
        await client.request<Repository>(`/v1/github/repositories/${enc(repoId)}/sync`, {
          method: 'POST',
          body: {},
        })
      ).data,
    getRepository: async (repoId, signal) =>
      (await client.request<RepositorySummary>(`/v1/github/repositories/${enc(repoId)}`, { signal })).data,
    listRepositoryResource: (repoId, resource, query, signal) =>
      client.request(`/v1/github/repositories/${enc(repoId)}/${enc(resource)}`, { query, signal }),
    getPullRequest: async (repoId, number, signal) =>
      (
        await client.request<PullRequest>(
          `/v1/github/repositories/${enc(repoId)}/pulls/${enc(String(number))}`,
          { signal },
        )
      ).data,
  };
}
