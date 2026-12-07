/**
 * Remote Orchestrator dashboard API client (v0.5). See docs/orchestrator/api-contract.md §B.
 * The host-facing /v1/orchestrator/* API is never called from the browser.
 */
import type {
  EmailDelivery,
  EmailProjectOverride,
  EmailSettings,
  EmailSettingsInput,
} from '../types/notificationsEmail';
import type { Notification } from '../types/platform';
import type {
  AgentProfile,
  AgentProfileInput,
  CommandCenter,
  DispatchCandidate,
  EnrollmentToken,
  EnrollmentTokenCreated,
  ExecutionJob,
  ExecutionProfile,
  ExecutionProfileInput,
  ExecutionSettings,
  HeartbeatSample,
  Host,
  HostAuditEntry,
  InfrastructureOverview,
  JobEventPage,
  JobHistory,
  JobsOverview,
  NotificationPreferences,
  ProjectExecutionPolicy,
  PromptTemplate,
  Recommendation,
  RenderedPrompt,
  RuleCatalogue,
  RuleExecution,
  WorkflowRule,
  WorktreeReport,
} from '../types/orchestrator';
import type { ApiClient, ApiResult } from './apiClient';

type Query = Record<string, string | number | undefined | null>;
type Page<T> = Promise<ApiResult<{ items: T[] }>>;
type Confirmed<T> = T & { confirm?: string; expected_version?: number };

export interface OrchestratorApi {
  getSettings(signal?: AbortSignal): Promise<ExecutionSettings>;
  updateSettings(patch: Confirmed<Partial<ExecutionSettings>>): Promise<ExecutionSettings>;
  emergencyStop(input: { reason: string }): Promise<ExecutionSettings>;
  clearEmergencyStop(input: { reason: string; confirm: string }): Promise<ExecutionSettings>;
  getProjectPolicy(projectId: string, signal?: AbortSignal): Promise<ProjectExecutionPolicy>;
  updateProjectPolicy(
    projectId: string,
    patch: Confirmed<Partial<ProjectExecutionPolicy>>,
  ): Promise<ProjectExecutionPolicy>;

  listHosts(signal?: AbortSignal): Promise<Host[]>;
  createEnrollmentToken(input: {
    name?: string;
    ttl_seconds?: number;
    project_ids?: string[];
  }): Promise<EnrollmentTokenCreated>;
  listEnrollmentTokens(signal?: AbortSignal): Promise<EnrollmentToken[]>;
  revokeEnrollmentToken(tokenId: string): Promise<{ deleted: boolean }>;
  getHost(hostId: string, signal?: AbortSignal): Promise<Host>;
  updateHost(hostId: string, patch: Confirmed<Partial<Host>>): Promise<Host>;
  revokeHostCredentials(hostId: string): Promise<Host>;
  deregisterHost(hostId: string): Promise<Host>;
  listHeartbeats(hostId: string, query: Query, signal?: AbortSignal): Promise<HeartbeatSample[]>;
  listHostAudit(hostId: string, query: Query, signal?: AbortSignal): Page<HostAuditEntry>;
  listWorktrees(hostId: string, signal?: AbortSignal): Promise<WorktreeReport[]>;
  getInfrastructureOverview(signal?: AbortSignal): Promise<InfrastructureOverview>;

  listAgentProfiles(query: Query, signal?: AbortSignal): Promise<AgentProfile[]>;
  createAgentProfile(input: AgentProfileInput): Promise<AgentProfile>;
  getAgentProfile(profileId: string, signal?: AbortSignal): Promise<AgentProfile>;
  updateAgentProfile(profileId: string, patch: AgentProfileInput): Promise<AgentProfile>;
  listExecutionProfiles(signal?: AbortSignal): Promise<ExecutionProfile[]>;
  createExecutionProfile(input: ExecutionProfileInput): Promise<ExecutionProfile>;
  getExecutionProfile(profileId: string, signal?: AbortSignal): Promise<ExecutionProfile>;
  updateExecutionProfile(profileId: string, patch: ExecutionProfileInput): Promise<ExecutionProfile>;

  listPromptTemplates(signal?: AbortSignal): Promise<PromptTemplate[]>;
  createPromptTemplate(input: { name: string; kind: string; body: string }): Promise<PromptTemplate>;
  getPromptTemplate(templateId: string, signal?: AbortSignal): Promise<PromptTemplate>;
  updatePromptTemplate(
    templateId: string,
    patch: { name?: string; body?: string; expected_version?: number },
  ): Promise<PromptTemplate>;
  listPromptVersions(templateId: string, signal?: AbortSignal): Promise<PromptTemplate[]>;
  renderPrompt(
    templateId: string,
    input: { project_id: string; task_id: string; agent_profile_id?: string; constraints?: string },
  ): Promise<RenderedPrompt>;

  listJobs(query: Query, signal?: AbortSignal): Page<ExecutionJob>;
  getJobsOverview(signal?: AbortSignal): Promise<JobsOverview>;
  createJob(
    projectId: string,
    taskId: string,
    input: {
      agent_profile_id: string;
      template_id?: string;
      prompt?: string;
      base_branch?: string;
      target_branch?: string;
      scheduled_at?: string;
    },
  ): Promise<ExecutionJob>;
  getJob(jobId: string, signal?: AbortSignal): Promise<ExecutionJob>;
  updateJob(
    jobId: string,
    patch: Partial<ExecutionJob> & { expected_version?: number },
  ): Promise<ExecutionJob>;
  submitJob(jobId: string): Promise<ExecutionJob>;
  approveJob(jobId: string, input: { prompt_hash: string; note?: string }): Promise<ExecutionJob>;
  rejectJob(jobId: string, input: { reason: string }): Promise<ExecutionJob>;
  dispatchJob(jobId: string, input: { host_id?: string }): Promise<ExecutionJob>;
  getDispatchPreview(jobId: string, signal?: AbortSignal): Promise<DispatchCandidate[]>;
  cancelJob(jobId: string, input: { reason?: string }): Promise<ExecutionJob>;
  rescheduleJob(jobId: string, input: { scheduled_at: string }): Promise<ExecutionJob>;
  retryJob(jobId: string): Promise<ExecutionJob>;
  reconcileJob(jobId: string, input: { resolution: string; note: string }): Promise<ExecutionJob>;
  getJobHistory(jobId: string, signal?: AbortSignal): Promise<JobHistory>;
  listJobEvents(jobId: string, query: Query, signal?: AbortSignal): Promise<JobEventPage>;
  getJobLogDownload(jobId: string): Promise<{ url: string; expires_at: string }>;

  listRules(query: Query, signal?: AbortSignal): Promise<WorkflowRule[]>;
  createRule(input: Partial<WorkflowRule>): Promise<WorkflowRule>;
  getRule(ruleId: string, signal?: AbortSignal): Promise<WorkflowRule>;
  updateRule(
    ruleId: string,
    patch: Partial<WorkflowRule> & { expected_version?: number },
  ): Promise<WorkflowRule>;
  dryRunRule(ruleId: string, input: { event: Record<string, unknown> }): Promise<{ would: string[] }>;
  listRuleExecutions(ruleId: string, query: Query, signal?: AbortSignal): Page<RuleExecution>;
  /** Executions of every rule (newest first) with per-state counts; filter by ``state`` / ``rule_id``. */
  listAllRuleExecutions(
    query: Query,
    signal?: AbortSignal,
  ): Promise<ApiResult<{ items: RuleExecution[]; counts: Record<string, number> }>>;
  /** Put a failed or dead-lettered execution back to pending and run it (audited). */
  retryRuleExecution(ruleId: string, executionId: string): Promise<RuleExecution>;
  /** The fixed trigger/action catalogue the rule editor offers (the backend validates against the same one). */
  getRuleCatalogue(signal?: AbortSignal): Promise<RuleCatalogue>;
  listRecommendations(query: Query, signal?: AbortSignal): Page<Recommendation>;
  applyRecommendation(recommendationId: string): Promise<Recommendation>;
  dismissRecommendation(recommendationId: string): Promise<Recommendation>;

  markNotificationRead(notificationId: string): Promise<Notification>;
  markAllNotificationsRead(): Promise<{ updated: number }>;
  getNotificationPreferences(signal?: AbortSignal): Promise<NotificationPreferences>;
  updateNotificationPreferences(input: NotificationPreferences): Promise<NotificationPreferences>;
  getEmailSettings(signal?: AbortSignal): Promise<EmailSettings>;
  updateEmailSettings(input: EmailSettingsInput): Promise<EmailSettings>;
  updateEmailProject(projectId: string, input: Partial<EmailProjectOverride>): Promise<EmailSettings>;
  resetEmailProject(projectId: string): Promise<EmailSettings>;
  listEmailDeliveries(query: Query, signal?: AbortSignal): Page<EmailDelivery>;
  sendTestEmail(): Promise<{ queued: boolean; delivery: string }>;

  getCommandCenter(projectId: string, signal?: AbortSignal): Promise<CommandCenter>;
}

const enc = encodeURIComponent;
const h = (hostId: string) => `/v1/hosts/${enc(hostId)}`;
const j = (jobId: string) => `/v1/jobs/${enc(jobId)}`;

export function createOrchestratorApi(client: ApiClient): OrchestratorApi {
  const get = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<T>(path, { signal, query })).data;
  const send = async <T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
    (await client.request<T>(path, { method, body })).data;
  const items = async <T>(path: string, signal?: AbortSignal, query?: Query) =>
    (await client.request<{ items: T[] }>(path, { signal, query })).data.items;

  return {
    getSettings: (signal) => get('/v1/execution/settings', signal),
    updateSettings: (patch) => send('PUT', '/v1/execution/settings', patch),
    emergencyStop: (input) => send('POST', '/v1/execution/emergency-stop', input),
    clearEmergencyStop: (input) => send('POST', '/v1/execution/emergency-stop/clear', input),
    getProjectPolicy: (projectId, signal) => get(`/v1/projects/${enc(projectId)}/execution-policy`, signal),
    updateProjectPolicy: (projectId, patch) =>
      send('PUT', `/v1/projects/${enc(projectId)}/execution-policy`, patch),

    listHosts: (signal) => items('/v1/hosts', signal),
    createEnrollmentToken: (input) => send('POST', '/v1/hosts/enrollment-tokens', input),
    listEnrollmentTokens: (signal) => items('/v1/hosts/enrollment-tokens', signal),
    revokeEnrollmentToken: (tokenId) => send('DELETE', `/v1/hosts/enrollment-tokens/${enc(tokenId)}`),
    getHost: (hostId, signal) => get(h(hostId), signal),
    updateHost: (hostId, patch) => send('PATCH', h(hostId), patch),
    revokeHostCredentials: (hostId) => send('POST', `${h(hostId)}/revoke-credentials`, {}),
    deregisterHost: (hostId) => send('POST', `${h(hostId)}/deregister`, {}),
    listHeartbeats: (hostId, query, signal) => items(`${h(hostId)}/heartbeats`, signal, query),
    listHostAudit: (hostId, query, signal) => client.request(`${h(hostId)}/audit`, { query, signal }),
    listWorktrees: (hostId, signal) => items(`${h(hostId)}/worktrees`, signal),
    getInfrastructureOverview: (signal) => get('/v1/infrastructure/overview', signal),

    listAgentProfiles: (query, signal) => items('/v1/agent-profiles', signal, query),
    createAgentProfile: (input) => send('POST', '/v1/agent-profiles', input),
    getAgentProfile: (profileId, signal) => get(`/v1/agent-profiles/${enc(profileId)}`, signal),
    updateAgentProfile: (profileId, patch) => send('PATCH', `/v1/agent-profiles/${enc(profileId)}`, patch),
    listExecutionProfiles: (signal) => items('/v1/execution-profiles', signal),
    createExecutionProfile: (input) => send('POST', '/v1/execution-profiles', input),
    getExecutionProfile: (profileId, signal) => get(`/v1/execution-profiles/${enc(profileId)}`, signal),
    updateExecutionProfile: (profileId, patch) =>
      send('PATCH', `/v1/execution-profiles/${enc(profileId)}`, patch),

    listPromptTemplates: (signal) => items('/v1/prompt-templates', signal),
    createPromptTemplate: (input) => send('POST', '/v1/prompt-templates', input),
    getPromptTemplate: (templateId, signal) => get(`/v1/prompt-templates/${enc(templateId)}`, signal),
    updatePromptTemplate: (templateId, patch) =>
      send('PATCH', `/v1/prompt-templates/${enc(templateId)}`, patch),
    listPromptVersions: (templateId, signal) =>
      items(`/v1/prompt-templates/${enc(templateId)}/versions`, signal),
    renderPrompt: (templateId, input) =>
      send('POST', `/v1/prompt-templates/${enc(templateId)}/render`, input),

    listJobs: (query, signal) => client.request('/v1/jobs', { query, signal }),
    getJobsOverview: (signal) => get('/v1/jobs/overview', signal),
    createJob: (projectId, taskId, input) =>
      send('POST', `/v1/projects/${enc(projectId)}/tasks/${enc(taskId)}/jobs`, input),
    getJob: (jobId, signal) => get(j(jobId), signal),
    updateJob: (jobId, patch) => send('PATCH', j(jobId), patch),
    submitJob: (jobId) => send('POST', `${j(jobId)}/submit`, {}),
    approveJob: (jobId, input) => send('POST', `${j(jobId)}/approve`, input),
    rejectJob: (jobId, input) => send('POST', `${j(jobId)}/reject`, input),
    dispatchJob: (jobId, input) => send('POST', `${j(jobId)}/dispatch`, input),
    getDispatchPreview: (jobId, signal) => items(`${j(jobId)}/dispatch-preview`, signal),
    cancelJob: (jobId, input) => send('POST', `${j(jobId)}/cancel`, input),
    rescheduleJob: (jobId, input) => send('POST', `${j(jobId)}/reschedule`, input),
    retryJob: (jobId) => send('POST', `${j(jobId)}/retry`, {}),
    reconcileJob: (jobId, input) => send('POST', `${j(jobId)}/reconcile`, input),
    getJobHistory: (jobId, signal) => get(`${j(jobId)}/history`, signal),
    listJobEvents: (jobId, query, signal) => get(`${j(jobId)}/events`, signal, query),
    getJobLogDownload: (jobId) => get(`${j(jobId)}/log-download`),

    listRules: (query, signal) => items('/v1/rules', signal, query),
    createRule: (input) => send('POST', '/v1/rules', input),
    getRule: (ruleId, signal) => get(`/v1/rules/${enc(ruleId)}`, signal),
    updateRule: (ruleId, patch) => send('PATCH', `/v1/rules/${enc(ruleId)}`, patch),
    dryRunRule: (ruleId, input) => send('POST', `/v1/rules/${enc(ruleId)}/dry-run`, input),
    listRuleExecutions: (ruleId, query, signal) =>
      client.request(`/v1/rules/${enc(ruleId)}/executions`, { query, signal }),
    listAllRuleExecutions: (query, signal) => client.request('/v1/rules/executions', { query, signal }),
    retryRuleExecution: (ruleId, executionId) =>
      send('POST', `/v1/rules/${enc(ruleId)}/executions/${enc(executionId)}/retry`, {}),
    getRuleCatalogue: (signal) => get('/v1/rules/catalogue', signal),
    listRecommendations: (query, signal) => client.request('/v1/recommendations', { query, signal }),
    applyRecommendation: (recommendationId) =>
      send('POST', `/v1/recommendations/${enc(recommendationId)}/apply`, {}),
    dismissRecommendation: (recommendationId) =>
      send('POST', `/v1/recommendations/${enc(recommendationId)}/dismiss`, {}),

    markNotificationRead: (notificationId) =>
      send('POST', `/v1/notifications/${enc(notificationId)}/read`, {}),
    markAllNotificationsRead: () => send('POST', '/v1/notifications/read-all', {}),
    getNotificationPreferences: (signal) => get('/v1/notifications/preferences', signal),
    updateNotificationPreferences: (input) => send('PUT', '/v1/notifications/preferences', input),
    getEmailSettings: (signal) => get('/v1/notifications/email', signal),
    updateEmailSettings: (input) => send('PUT', '/v1/notifications/email', input),
    updateEmailProject: (projectId, input) =>
      send('PUT', `/v1/notifications/email/projects/${enc(projectId)}`, input),
    resetEmailProject: (projectId) => send('DELETE', `/v1/notifications/email/projects/${enc(projectId)}`),
    listEmailDeliveries: (query, signal) =>
      client.request('/v1/notifications/email/deliveries', { query, signal }),
    sendTestEmail: () => send('POST', '/v1/notifications/email/test', {}),

    getCommandCenter: (projectId, signal) => get(`/v1/projects/${enc(projectId)}/command-center`, signal),
  };
}
