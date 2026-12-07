/**
 * AI API client: a separate base URL, the same Cognito session as the core API. v0.6 adds engine routes under
 * /v1/ai/* (settings, providers, budgets, runs, knowledge; see docs/api/openapi.yaml, tag AI) and the Recommendation
 * Center, operating-mode policy, Command Center and conversations. Feature modules add typed calls here as they ship
 * UI. When the deployment publishes no AI API URL, `configured` is false and every call rejects with
 * `ai_not_configured`.
 */
import type { AiStatus } from '../types/ai';
import type {
  AiBudgets,
  AiCredentialStatus,
  AiPolicy,
  AiProvider,
  AiRoutes,
  AiRun,
  AiSettings,
  AiUsage,
  CommandResponse,
  Conversation,
  KnowledgeDoc,
  Recommendation,
  RecommendationDetail,
  RecommendationList,
} from '../types/aiCenter';
import { ApiError, type ApiClient, type ApiResult } from './apiClient';

export type AiQuery = Record<string, string | number | undefined | null>;
import { createAiPmApi, type AiPmApi } from './aiPmApi';
import { createAiReviewApi, type AiReviewApi } from './aiReviewApi';
import { createAiQaApi, type AiQaApi } from './aiQaApi';

export interface AiApi {
  /** False when this deployment publishes no AI API URL; calls then fail with `ai_not_configured`. */
  configured: boolean;
  getAiStatus(signal?: AbortSignal): Promise<AiStatus>;
  // Recommendation Center
  listRecommendations(query: AiQuery, signal?: AbortSignal): Promise<ApiResult<RecommendationList>>;
  getRecommendation(id: string, signal?: AbortSignal): Promise<RecommendationDetail>;
  approveRecommendation(
    id: string,
    body: { approval_hash: string; confirmation?: string; note?: string },
  ): Promise<Recommendation>;
  rejectRecommendation(id: string, reason?: string): Promise<Recommendation>;
  dismissRecommendation(id: string, reason?: string): Promise<Recommendation>;
  applyRecommendation(id: string, approvalHash?: string): Promise<Recommendation>;
  getPolicy(signal?: AbortSignal): Promise<AiPolicy>;
  updatePolicy(body: { auto_apply: string[]; version?: number }): Promise<AiPolicy>;
  // Command Center
  sendCommand(body: {
    message: string;
    project_id?: string;
    conversation_id?: string;
    idempotency_key?: string;
  }): Promise<CommandResponse>;
  listConversations(query: AiQuery, signal?: AbortSignal): Promise<ApiResult<{ items: Conversation[] }>>;
  getConversation(id: string, signal?: AbortSignal): Promise<Conversation>;
  deleteConversation(id: string): Promise<unknown>;
  // Engine: runs, settings, providers, routing, budgets, usage, knowledge
  getRun(id: string, signal?: AbortSignal): Promise<AiRun>;
  listRuns(query: AiQuery, signal?: AbortSignal): Promise<ApiResult<{ items: AiRun[] }>>;
  getSettings(signal?: AbortSignal): Promise<AiSettings>;
  updateSettings(patch: Record<string, unknown>): Promise<AiSettings>;
  listProviders(signal?: AbortSignal): Promise<{ items: AiProvider[]; catalog_version?: string }>;
  /** Write-only: the key is sent once and never returned (the response is a masked status). */
  putCredential(provider: string, apiKey: string): Promise<AiCredentialStatus>;
  deleteCredential(provider: string): Promise<unknown>;
  testProvider(provider: string): Promise<AiRun>;
  getRoutes(signal?: AbortSignal): Promise<AiRoutes>;
  updateRoutes(patch: Record<string, unknown>): Promise<AiRoutes>;
  getBudgets(signal?: AbortSignal): Promise<AiBudgets>;
  updateBudgets(patch: Record<string, unknown>): Promise<AiBudgets['limits']>;
  getUsage(query: AiQuery, signal?: AbortSignal): Promise<AiUsage>;
  listKnowledge(projectId: string, signal?: AbortSignal): Promise<ApiResult<{ items: KnowledgeDoc[] }>>;
  createKnowledge(
    projectId: string,
    body: { title: string; kind: string; content: string },
  ): Promise<KnowledgeDoc>;
  deleteKnowledge(projectId: string, docId: string): Promise<unknown>;
  /** v0.6 AI Project Manager (PML02): pm.* runs and the report schedule. */
  pm: AiPmApi;
  /** v0.7 AI Code Review Manager (PML05): reviews, findings, verification, readiness (advisory). */
  review: AiReviewApi;
  /** v0.7 AI QA Manager (PML04): visual QA settings and the AI QA dashboard. */
  qa: AiQaApi;
}

const enc = encodeURIComponent;

/** Stand-in client for deployments without an AI API URL: every request fails with `ai_not_configured`. */
const UNCONFIGURED = {
  request: () =>
    Promise.reject(new ApiError(0, 'ai_not_configured', 'The AI API is not configured for this site.')),
} as unknown as ApiClient;

export function createAiApi(client: ApiClient | null | undefined): AiApi {
  const c = client ?? UNCONFIGURED;
  const get = async <T>(path: string, signal?: AbortSignal, query?: AiQuery) =>
    (await c.request<T>(path, { signal, query })).data;
  const send = async <T>(method: 'POST' | 'PUT' | 'DELETE', path: string, body?: unknown) =>
    (await c.request<T>(path, { method, body })).data;
  const rec = (id: string, action: string) => `/v1/ai/recommendations/${enc(id)}/${action}`;
  return {
    configured: !!client,
    getAiStatus: (signal) => get<AiStatus>('/v1/ai/status', signal),
    listRecommendations: (query, signal) =>
      c.request<RecommendationList>('/v1/ai/recommendations', { query, signal }),
    getRecommendation: (id, signal) => get<RecommendationDetail>(`/v1/ai/recommendations/${enc(id)}`, signal),
    approveRecommendation: (id, body) => send<Recommendation>('POST', rec(id, 'approve'), body),
    rejectRecommendation: (id, reason) =>
      send<Recommendation>('POST', rec(id, 'reject'), reason ? { reason } : {}),
    dismissRecommendation: (id, reason) =>
      send<Recommendation>('POST', rec(id, 'dismiss'), reason ? { reason } : {}),
    applyRecommendation: (id, approvalHash) =>
      send<Recommendation>('POST', rec(id, 'apply'), approvalHash ? { approval_hash: approvalHash } : {}),
    getPolicy: (signal) => get<AiPolicy>('/v1/ai/policy', signal),
    updatePolicy: (body) => send<AiPolicy>('PUT', '/v1/ai/policy', body),
    sendCommand: (body) => send<CommandResponse>('POST', '/v1/ai/command', body),
    listConversations: (query, signal) =>
      c.request<{ items: Conversation[] }>('/v1/ai/conversations', { query, signal }),
    getConversation: (id, signal) => get<Conversation>(`/v1/ai/conversations/${enc(id)}`, signal),
    deleteConversation: (id) => send('DELETE', `/v1/ai/conversations/${enc(id)}`),
    getRun: (id, signal) => get<AiRun>(`/v1/ai/runs/${enc(id)}`, signal),
    listRuns: (query, signal) => c.request<{ items: AiRun[] }>('/v1/ai/runs', { query, signal }),
    getSettings: (signal) => get<AiSettings>('/v1/ai/settings', signal),
    updateSettings: (patch) => send<AiSettings>('PUT', '/v1/ai/settings', patch),
    listProviders: (signal) =>
      get<{ items: AiProvider[]; catalog_version?: string }>('/v1/ai/providers', signal),
    putCredential: (provider, apiKey) =>
      send<AiCredentialStatus>('PUT', `/v1/ai/providers/${enc(provider)}/credentials`, { api_key: apiKey }),
    deleteCredential: (provider) => send('DELETE', `/v1/ai/providers/${enc(provider)}/credentials`),
    testProvider: (provider) => send<AiRun>('POST', `/v1/ai/providers/${enc(provider)}/test`),
    getRoutes: (signal) => get<AiRoutes>('/v1/ai/routes', signal),
    updateRoutes: (patch) => send<AiRoutes>('PUT', '/v1/ai/routes', patch),
    getBudgets: (signal) => get<AiBudgets>('/v1/ai/budgets', signal),
    updateBudgets: (patch) => send<AiBudgets['limits']>('PUT', '/v1/ai/budgets', patch),
    getUsage: (query, signal) => get<AiUsage>('/v1/ai/usage', signal, query),
    listKnowledge: (projectId, signal) =>
      c.request<{ items: KnowledgeDoc[] }>(`/v1/ai/projects/${enc(projectId)}/knowledge`, { signal }),
    createKnowledge: (projectId, body) =>
      send<KnowledgeDoc>('POST', `/v1/ai/projects/${enc(projectId)}/knowledge`, body),
    deleteKnowledge: (projectId, docId) =>
      send('DELETE', `/v1/ai/projects/${enc(projectId)}/knowledge/${enc(docId)}`),
    pm: createAiPmApi(client ?? null),
    review: createAiReviewApi(client ?? null),
    qa: createAiQaApi(client ?? null),
  };
}
