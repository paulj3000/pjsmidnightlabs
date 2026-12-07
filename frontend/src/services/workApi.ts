/**
 * Task Manager / Requirements / Milestones API client (v0.4). Every path has a matching route in
 * `backend/work/*.py` and `amplify/pml/resources.ts`. See docs/work/api-contract.md.
 */
import type {
  BulkRequest,
  BulkResult,
  CorrectiveTaskInput,
  CorrectiveTaskResult,
  DependencyGraph,
  DependencyType,
  GitHubIssueDraft,
  Milestone,
  MilestoneDetail,
  MilestoneInput,
  MilestoneWithProgress,
  Requirement,
  RequirementDetail,
  RequirementInput,
  RequirementStatus,
  RequirementTrace,
  RequirementVersion,
  RetestRecommendation,
  SavedView,
  Task,
  TaskComment,
  TaskDependency,
  TaskDetail,
  TaskGitHubActivity,
  TaskHistoryEntry,
  TaskInput,
  TransitionInput,
  WorkOverview,
  WorkSettings,
} from '../types/work';
import type {
  AccountWipSettings,
  AccountWipStatus,
  BranchInput,
  ProjectBranchesView,
  ProjectWipStatus,
  TaskBranchesView,
} from '../types/branches';
import type { ApiClient, ApiResult } from './apiClient';

type Query = Record<string, string | number | undefined | null>;
type Page<T> = Promise<ApiResult<{ items: T[] }>>;

export interface WorkApi {
  getSettings(projectId: string, signal?: AbortSignal): Promise<WorkSettings>;
  updateSettings(
    projectId: string,
    patch: Partial<WorkSettings> & { expected_version?: number },
  ): Promise<WorkSettings>;

  getOverview(projectId: string, signal?: AbortSignal): Promise<WorkOverview>;
  getAccountOverview(signal?: AbortSignal): Promise<WorkOverview>;

  listTasks(projectId: string, query: Query, signal?: AbortSignal): Page<Task>;
  listAccountTasks(query: Query, signal?: AbortSignal): Page<Task>;
  createTask(projectId: string, input: TaskInput): Promise<Task>;
  getTask(projectId: string, taskId: string, signal?: AbortSignal): Promise<TaskDetail>;
  updateTask(projectId: string, taskId: string, patch: TaskInput): Promise<TaskDetail>;
  transitionTask(projectId: string, taskId: string, input: TransitionInput): Promise<TaskDetail>;
  duplicateTask(projectId: string, taskId: string): Promise<Task>;
  listTaskHistory(
    projectId: string,
    taskId: string,
    query: Query,
    signal?: AbortSignal,
  ): Page<TaskHistoryEntry>;
  listComments(projectId: string, taskId: string, query: Query, signal?: AbortSignal): Page<TaskComment>;
  addComment(
    projectId: string,
    taskId: string,
    input: { body: string; attachments?: TaskComment['attachments'] },
  ): Promise<TaskComment>;
  bulk(projectId: string, input: BulkRequest): Promise<BulkResult>;

  getDependencies(
    projectId: string,
    taskId: string,
    signal?: AbortSignal,
  ): Promise<{ prerequisites: TaskDependency[]; dependents: TaskDependency[] }>;
  addDependency(
    projectId: string,
    taskId: string,
    input: { task_id: string; project_id?: string; type: DependencyType },
  ): Promise<TaskDependency>;
  removeDependency(projectId: string, taskId: string, prerequisiteId: string): Promise<{ deleted: boolean }>;
  getDependencyGraph(projectId: string, signal?: AbortSignal): Promise<DependencyGraph>;

  listViews(projectId: string, signal?: AbortSignal): Promise<SavedView[]>;
  createView(projectId: string, input: Omit<SavedView, 'view_id' | 'created_at'>): Promise<SavedView>;
  deleteView(projectId: string, viewId: string): Promise<{ deleted: boolean }>;

  listRequirements(projectId: string, query: Query, signal?: AbortSignal): Page<Requirement>;
  createRequirement(projectId: string, input: RequirementInput): Promise<Requirement>;
  getRequirement(projectId: string, requirementId: string, signal?: AbortSignal): Promise<RequirementDetail>;
  updateRequirement(
    projectId: string,
    requirementId: string,
    patch: RequirementInput,
  ): Promise<RequirementDetail>;
  transitionRequirement(
    projectId: string,
    requirementId: string,
    input: { to: RequirementStatus; reason?: string; expected_version?: number },
  ): Promise<RequirementDetail>;
  listRequirementVersions(
    projectId: string,
    requirementId: string,
    signal?: AbortSignal,
  ): Promise<RequirementVersion[]>;
  getRequirementVersion(
    projectId: string,
    requirementId: string,
    version: number,
    signal?: AbortSignal,
  ): Promise<RequirementVersion>;
  getRequirementTrace(
    projectId: string,
    requirementId: string,
    signal?: AbortSignal,
  ): Promise<RequirementTrace>;
  getTraceability(projectId: string, signal?: AbortSignal): Promise<RequirementTrace[]>;

  listMilestones(projectId: string, query: Query, signal?: AbortSignal): Page<MilestoneWithProgress>;
  createMilestone(projectId: string, input: MilestoneInput): Promise<Milestone>;
  getMilestone(projectId: string, milestoneId: string, signal?: AbortSignal): Promise<MilestoneDetail>;
  updateMilestone(projectId: string, milestoneId: string, patch: MilestoneInput): Promise<MilestoneDetail>;

  createCorrectiveTask(
    projectId: string,
    defectId: string,
    input: CorrectiveTaskInput,
  ): Promise<CorrectiveTaskResult>;
  getRetestRecommendation(
    projectId: string,
    taskId: string,
    signal?: AbortSignal,
  ): Promise<RetestRecommendation>;
  requestRetest(projectId: string, taskId: string, input: { note?: string }): Promise<RetestRecommendation>;

  getTaskGitHub(projectId: string, taskId: string, signal?: AbortSignal): Promise<TaskGitHubActivity>;
  getTaskIssueDraft(projectId: string, taskId: string, signal?: AbortSignal): Promise<GitHubIssueDraft>;

  // v0.5.1 branch associations
  getTaskBranches(projectId: string, taskId: string, signal?: AbortSignal): Promise<TaskBranchesView>;
  addTaskBranch(projectId: string, taskId: string, input: BranchInput): Promise<TaskBranchesView>;
  removeTaskBranch(
    projectId: string,
    taskId: string,
    input: { repository: string; branch: string; expected_version?: number },
  ): Promise<TaskBranchesView>;
  syncTaskBranchesFromGitHub(projectId: string, taskId: string): Promise<TaskBranchesView>;
  getProjectBranches(projectId: string, signal?: AbortSignal): Promise<ProjectBranchesView>;

  // v0.5.1 WIP limits
  getProjectWip(projectId: string, signal?: AbortSignal): Promise<ProjectWipStatus>;
  reconcileProjectWip(projectId: string): Promise<ProjectWipStatus>;
  getAccountWip(signal?: AbortSignal): Promise<AccountWipStatus>;
  getWipSettings(signal?: AbortSignal): Promise<AccountWipSettings>;
  updateWipSettings(
    patch: Partial<Pick<AccountWipSettings, 'hosts' | 'agents' | 'agent_profiles'>> & {
      expected_version?: number;
    },
  ): Promise<AccountWipSettings>;
}

const enc = encodeURIComponent;
const p = (projectId: string) => `/v1/projects/${enc(projectId)}`;
const t = (projectId: string, taskId: string) => `${p(projectId)}/tasks/${enc(taskId)}`;
const r = (projectId: string, requirementId: string) => `${p(projectId)}/requirements/${enc(requirementId)}`;

export function createWorkApi(client: ApiClient): WorkApi {
  const get = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<T>(path, { signal, query })).data;
  const send = async <T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
    (await client.request<T>(path, { method, body })).data;
  const items = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<{ items: T[] }>(path, { signal, query })).data.items;

  return {
    getSettings: (projectId, signal) => get(`${p(projectId)}/work/settings`, signal),
    updateSettings: (projectId, patch) => send('PUT', `${p(projectId)}/work/settings`, patch),
    getOverview: (projectId, signal) => get(`${p(projectId)}/work/overview`, signal),
    getAccountOverview: (signal) => get('/v1/work/overview', signal),

    listTasks: (projectId, query, signal) => client.request(`${p(projectId)}/tasks`, { query, signal }),
    listAccountTasks: (query, signal) => client.request('/v1/tasks', { query, signal }),
    createTask: (projectId, input) => send('POST', `${p(projectId)}/tasks`, input),
    getTask: (projectId, taskId, signal) => get(t(projectId, taskId), signal),
    updateTask: (projectId, taskId, patch) => send('PATCH', t(projectId, taskId), patch),
    transitionTask: (projectId, taskId, input) => send('POST', `${t(projectId, taskId)}/transition`, input),
    duplicateTask: (projectId, taskId) => send('POST', `${t(projectId, taskId)}/duplicate`, {}),
    listTaskHistory: (projectId, taskId, query, signal) =>
      client.request(`${t(projectId, taskId)}/history`, { query, signal }),
    listComments: (projectId, taskId, query, signal) =>
      client.request(`${t(projectId, taskId)}/comments`, { query, signal }),
    addComment: (projectId, taskId, input) => send('POST', `${t(projectId, taskId)}/comments`, input),
    bulk: (projectId, input) => send('POST', `${p(projectId)}/tasks/bulk`, input),

    getDependencies: (projectId, taskId, signal) => get(`${t(projectId, taskId)}/dependencies`, signal),
    addDependency: (projectId, taskId, input) => send('POST', `${t(projectId, taskId)}/dependencies`, input),
    removeDependency: (projectId, taskId, prerequisiteId) =>
      send('DELETE', `${t(projectId, taskId)}/dependencies/${enc(prerequisiteId)}`),
    getDependencyGraph: (projectId, signal) => get(`${p(projectId)}/dependency-graph`, signal),

    listViews: (projectId, signal) => items(`${p(projectId)}/task-views`, signal),
    createView: (projectId, input) => send('POST', `${p(projectId)}/task-views`, input),
    deleteView: (projectId, viewId) => send('DELETE', `${p(projectId)}/task-views/${enc(viewId)}`),

    listRequirements: (projectId, query, signal) =>
      client.request(`${p(projectId)}/requirements`, { query, signal }),
    createRequirement: (projectId, input) => send('POST', `${p(projectId)}/requirements`, input),
    getRequirement: (projectId, requirementId, signal) => get(r(projectId, requirementId), signal),
    updateRequirement: (projectId, requirementId, patch) => send('PATCH', r(projectId, requirementId), patch),
    transitionRequirement: (projectId, requirementId, input) =>
      send('POST', `${r(projectId, requirementId)}/transition`, input),
    listRequirementVersions: (projectId, requirementId, signal) =>
      items(`${r(projectId, requirementId)}/versions`, signal),
    getRequirementVersion: (projectId, requirementId, version, signal) =>
      get(`${r(projectId, requirementId)}/versions/${version}`, signal),
    getRequirementTrace: (projectId, requirementId, signal) =>
      get(`${r(projectId, requirementId)}/traceability`, signal),
    getTraceability: (projectId, signal) => items(`${p(projectId)}/traceability`, signal),

    listMilestones: (projectId, query, signal) =>
      client.request(`${p(projectId)}/milestones`, { query, signal }),
    createMilestone: (projectId, input) => send('POST', `${p(projectId)}/milestones`, input),
    getMilestone: (projectId, milestoneId, signal) =>
      get(`${p(projectId)}/milestones/${enc(milestoneId)}`, signal),
    updateMilestone: (projectId, milestoneId, patch) =>
      send('PATCH', `${p(projectId)}/milestones/${enc(milestoneId)}`, patch),

    createCorrectiveTask: (projectId, defectId, input) =>
      send('POST', `/v1/qa/projects/${enc(projectId)}/defects/${enc(defectId)}/corrective-task`, input),
    getRetestRecommendation: (projectId, taskId, signal) => get(`${t(projectId, taskId)}/retest`, signal),
    requestRetest: (projectId, taskId, input) =>
      send('POST', `${t(projectId, taskId)}/request-retest`, input),

    getTaskGitHub: (projectId, taskId, signal) => get(`${t(projectId, taskId)}/github`, signal),
    getTaskIssueDraft: (projectId, taskId, signal) =>
      get(`${t(projectId, taskId)}/github-issue-draft`, signal),

    getTaskBranches: (projectId, taskId, signal) => get(`${t(projectId, taskId)}/branches`, signal),
    addTaskBranch: (projectId, taskId, input) => send('POST', `${t(projectId, taskId)}/branches`, input),
    removeTaskBranch: (projectId, taskId, input) =>
      send('POST', `${t(projectId, taskId)}/branches/remove`, input),
    syncTaskBranchesFromGitHub: (projectId, taskId) =>
      send('POST', `${t(projectId, taskId)}/branches/sync-github`, {}),
    getProjectBranches: (projectId, signal) => get(`${p(projectId)}/branches`, signal),

    getProjectWip: (projectId, signal) => get(`${p(projectId)}/work/wip`, signal),
    reconcileProjectWip: (projectId) => send('POST', `${p(projectId)}/work/wip/reconcile`, {}),
    getAccountWip: (signal) => get('/v1/wip', signal),
    getWipSettings: (signal) => get('/v1/wip/settings', signal),
    updateWipSettings: (patch) => send('PUT', '/v1/wip/settings', patch),
  };
}
