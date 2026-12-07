/**
 * AI Project Manager calls on the AI API (v0.6, PML02): the generic runs routes used by the `pm.*` features and the
 * report schedule. See docs/api/openapi.yaml (tag AI) and docs/ai/project-manager.md.
 */
import type { AiRun, ReportSchedule, ReportScheduleUpdate } from '../types/aiPm';
import { ApiError, type ApiClient, type ApiResult } from './apiClient';

export interface AiRunQuery {
  feature?: string;
  project_id?: string;
  status?: string;
  limit?: number;
  cursor?: string;
  [key: string]: string | number | undefined;
}

export interface AiPmApi {
  startRun(feature: string, input: Record<string, unknown>, projectId?: string | null): Promise<AiRun>;
  getRun(runId: string, signal?: AbortSignal): Promise<AiRun>;
  listRuns(query: AiRunQuery, signal?: AbortSignal): Promise<ApiResult<{ items: AiRun[] }>>;
  getReportSchedule(signal?: AbortSignal): Promise<ReportSchedule>;
  putReportSchedule(update: ReportScheduleUpdate): Promise<ReportSchedule>;
}

const notConfigured = () =>
  Promise.reject(new ApiError(0, 'ai_not_configured', 'The AI API is not configured for this site.'));

export function createAiPmApi(client: ApiClient | null | undefined): AiPmApi {
  if (!client) {
    return {
      startRun: notConfigured,
      getRun: notConfigured,
      listRuns: notConfigured,
      getReportSchedule: notConfigured,
      putReportSchedule: notConfigured,
    };
  }
  const enc = encodeURIComponent;
  return {
    startRun: async (feature, input, projectId) =>
      (
        await client.request<AiRun>('/v1/ai/runs', {
          method: 'POST',
          body: { feature, input, ...(projectId ? { project_id: projectId } : {}) },
        })
      ).data,
    getRun: async (runId, signal) =>
      (await client.request<AiRun>(`/v1/ai/runs/${enc(runId)}`, { signal })).data,
    listRuns: (query, signal) => client.request<{ items: AiRun[] }>('/v1/ai/runs', { query, signal }),
    getReportSchedule: async (signal) =>
      (await client.request<ReportSchedule>('/v1/ai/pm/report-schedule', { signal })).data,
    putReportSchedule: async (update) =>
      (await client.request<ReportSchedule>('/v1/ai/pm/report-schedule', { method: 'PUT', body: update }))
        .data,
  };
}
