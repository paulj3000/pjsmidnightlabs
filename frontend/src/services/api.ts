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
import type { ApiClient, ApiResult } from './apiClient';

export type Query = Record<string, string | number | undefined | null>;

export interface PmlApi {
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
}

const enc = encodeURIComponent;

export function createApi(client: ApiClient): PmlApi {
  return {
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
  };
}
