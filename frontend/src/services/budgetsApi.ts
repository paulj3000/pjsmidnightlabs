/** Budgets and cost enforcement dashboard API client (v0.5.1). See docs/orchestrator/api-contract.md §C. */
import type {
  AgentBudgetLimits,
  BudgetEvent,
  BudgetSettings,
  BudgetStatus,
  JobBudget,
  Patch,
  ProjectBudgetPolicy,
} from '../types/budgets';
import type { ApiClient, ApiResult } from './apiClient';

type Query = Record<string, string | number | undefined | null>;

export interface BudgetsApi {
  getSettings(signal?: AbortSignal): Promise<BudgetSettings>;
  updateSettings(patch: Patch<BudgetSettings>): Promise<BudgetSettings>;
  getProjectPolicy(projectId: string, signal?: AbortSignal): Promise<ProjectBudgetPolicy>;
  updateProjectPolicy(projectId: string, patch: Patch<ProjectBudgetPolicy>): Promise<ProjectBudgetPolicy>;
  getAgentLimits(agentProfileId: string, signal?: AbortSignal): Promise<AgentBudgetLimits>;
  updateAgentLimits(agentProfileId: string, patch: Patch<AgentBudgetLimits>): Promise<AgentBudgetLimits>;
  getStatus(query?: Query, signal?: AbortSignal): Promise<BudgetStatus>;
  listEvents(query: Query, signal?: AbortSignal): Promise<ApiResult<{ items: BudgetEvent[] }>>;
  getJobBudget(jobId: string, signal?: AbortSignal): Promise<JobBudget>;
}

const enc = encodeURIComponent;

export function createBudgetsApi(client: ApiClient): BudgetsApi {
  const get = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<T>(path, { signal, query })).data;
  const put = async <T>(path: string, body: unknown) =>
    (await client.request<T>(path, { method: 'PUT', body })).data;
  return {
    getSettings: (signal) => get('/v1/budgets/settings', signal),
    updateSettings: (patch) => put('/v1/budgets/settings', patch),
    getProjectPolicy: (projectId, signal) => get(`/v1/projects/${enc(projectId)}/budget-policy`, signal),
    updateProjectPolicy: (projectId, patch) => put(`/v1/projects/${enc(projectId)}/budget-policy`, patch),
    getAgentLimits: (agentProfileId, signal) =>
      get(`/v1/agent-profiles/${enc(agentProfileId)}/budget`, signal),
    updateAgentLimits: (agentProfileId, patch) =>
      put(`/v1/agent-profiles/${enc(agentProfileId)}/budget`, patch),
    getStatus: (query, signal) => get('/v1/budgets/status', signal, query),
    listEvents: (query, signal) => client.request('/v1/budgets/events', { query, signal }),
    getJobBudget: (jobId, signal) => get(`/v1/jobs/${enc(jobId)}/budget`, signal),
  };
}
