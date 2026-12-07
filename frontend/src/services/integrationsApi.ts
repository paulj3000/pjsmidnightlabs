/**
 * Universal Integration Engine API client (v0.4). See docs/work/api-contract.md §10.
 * Credentials are sent once (connect / rotate) and never returned.
 */
import type {
  Binding,
  BindingInput,
  Connection,
  ConnectionUpdate,
  ContainerDetail,
  ExternalActionInput,
  ExternalActionResult,
  ExternalContainer,
  GitHubIssueImportResult,
  GitHubIssueRow,
  SyncConflict,
  SyncRun,
  TrelloConnectInput,
} from '../types/integrations';
import type { ApiClient, ApiResult } from './apiClient';

type Query = Record<string, string | number | undefined | null>;
type Page<T> = Promise<ApiResult<{ items: T[] }>>;

export interface IntegrationsApi {
  listConnections(signal?: AbortSignal): Promise<Connection[]>;
  connectTrello(input: TrelloConnectInput): Promise<Connection>;
  getConnection(connectionId: string, signal?: AbortSignal): Promise<Connection>;
  updateConnection(connectionId: string, patch: ConnectionUpdate): Promise<Connection>;
  rotateCredentials(
    connectionId: string,
    input: { api_key?: string; token: string; app_secret?: string },
  ): Promise<Connection>;
  disconnect(connectionId: string): Promise<Connection>;
  listContainers(connectionId: string, signal?: AbortSignal): Promise<ExternalContainer[]>;
  getContainer(connectionId: string, containerId: string, signal?: AbortSignal): Promise<ContainerDetail>;
  listBindings(connectionId: string, signal?: AbortSignal): Promise<Binding[]>;
  createBinding(connectionId: string, input: BindingInput): Promise<Binding>;
  getBinding(connectionId: string, bindingId: string, signal?: AbortSignal): Promise<Binding>;
  updateBinding(connectionId: string, bindingId: string, patch: BindingInput): Promise<Binding>;
  deleteBinding(connectionId: string, bindingId: string): Promise<{ deleted: boolean }>;
  syncBinding(connectionId: string, bindingId: string): Promise<SyncRun>;
  listSyncRuns(connectionId: string, query: Query, signal?: AbortSignal): Page<SyncRun>;
  listConflicts(query: Query, signal?: AbortSignal): Page<SyncConflict>;
  resolveConflict(
    conflictId: string,
    input: { resolution: 'keep_midnight_labs' | 'keep_external' | 'dismiss' },
  ): Promise<SyncConflict>;
  taskExternalAction(
    projectId: string,
    taskId: string,
    input: ExternalActionInput,
  ): Promise<ExternalActionResult>;
  defectExternalAction(
    projectId: string,
    defectId: string,
    input: ExternalActionInput,
  ): Promise<ExternalActionResult>;
  listGitHubIssues(projectId: string, query: Query, signal?: AbortSignal): Page<GitHubIssueRow>;
  importGitHubIssues(
    projectId: string,
    input: { repo_id: number; numbers: number[] },
  ): Promise<GitHubIssueImportResult>;
}

const enc = encodeURIComponent;
const c = (connectionId: string) => `/v1/integrations/${enc(connectionId)}`;

export function createIntegrationsApi(client: ApiClient): IntegrationsApi {
  const get = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<T>(path, { signal, query })).data;
  const send = async <T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
    (await client.request<T>(path, { method, body })).data;
  const items = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<{ items: T[] }>(path, { signal, query })).data.items;

  return {
    listConnections: (signal) => items('/v1/integrations', signal),
    connectTrello: (input) => send('POST', '/v1/integrations/trello', input),
    getConnection: (connectionId, signal) => get(c(connectionId), signal),
    updateConnection: (connectionId, patch) => send('PATCH', c(connectionId), patch),
    rotateCredentials: (connectionId, input) => send('POST', `${c(connectionId)}/credentials`, input),
    disconnect: (connectionId) => send('POST', `${c(connectionId)}/disconnect`, {}),
    listContainers: (connectionId, signal) => items(`${c(connectionId)}/containers`, signal),
    getContainer: (connectionId, containerId, signal) =>
      get(`${c(connectionId)}/containers/${enc(containerId)}`, signal),
    listBindings: (connectionId, signal) => items(`${c(connectionId)}/bindings`, signal),
    createBinding: (connectionId, input) => send('POST', `${c(connectionId)}/bindings`, input),
    getBinding: (connectionId, bindingId, signal) =>
      get(`${c(connectionId)}/bindings/${enc(bindingId)}`, signal),
    updateBinding: (connectionId, bindingId, patch) =>
      send('PATCH', `${c(connectionId)}/bindings/${enc(bindingId)}`, patch),
    deleteBinding: (connectionId, bindingId) =>
      send('DELETE', `${c(connectionId)}/bindings/${enc(bindingId)}`),
    syncBinding: (connectionId, bindingId) =>
      send('POST', `${c(connectionId)}/bindings/${enc(bindingId)}/sync`, {}),
    listSyncRuns: (connectionId, query, signal) =>
      client.request(`${c(connectionId)}/sync-runs`, { query, signal }),
    listConflicts: (query, signal) => client.request('/v1/integrations/conflicts', { query, signal }),
    resolveConflict: (conflictId, input) =>
      send('POST', `/v1/integrations/conflicts/${enc(conflictId)}/resolve`, input),
    taskExternalAction: (projectId, taskId, input) =>
      send('POST', `/v1/projects/${enc(projectId)}/tasks/${enc(taskId)}/external-actions`, input),
    defectExternalAction: (projectId, defectId, input) =>
      send('POST', `/v1/qa/projects/${enc(projectId)}/defects/${enc(defectId)}/external-actions`, input),
    listGitHubIssues: (projectId, query, signal) =>
      client.request(`/v1/projects/${enc(projectId)}/github-issues`, { query, signal }),
    importGitHubIssues: (projectId, input) =>
      send('POST', `/v1/projects/${enc(projectId)}/tasks/import/github-issues`, input),
  };
}
