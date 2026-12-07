/**
 * AI QA Manager calls on the AI API (v0.7, PML04): the visual QA settings and the AI QA dashboard. Analyses are
 * started with the generic runs routes (`api.ai.pm.startRun`). See docs/api/openapi.yaml (tag AI) and
 * docs/ai/qa-manager.md.
 */
import type { AiQaDashboard, AiQaSettings, AiQaSettingsUpdate } from '../types/aiQa';
import { ApiError, type ApiClient } from './apiClient';

export interface AiQaApi {
  getSettings(signal?: AbortSignal): Promise<AiQaSettings>;
  putSettings(update: AiQaSettingsUpdate): Promise<AiQaSettings>;
  getDashboard(projectId: string, signal?: AbortSignal): Promise<AiQaDashboard>;
}

const notConfigured = () =>
  Promise.reject(new ApiError(0, 'ai_not_configured', 'The AI API is not configured for this site.'));

export function createAiQaApi(client: ApiClient | null | undefined): AiQaApi {
  if (!client) return { getSettings: notConfigured, putSettings: notConfigured, getDashboard: notConfigured };
  const enc = encodeURIComponent;
  return {
    getSettings: async (signal) =>
      (await client.request<AiQaSettings>('/v1/ai/qa/settings', { signal })).data,
    putSettings: async (update) =>
      (await client.request<AiQaSettings>('/v1/ai/qa/settings', { method: 'PUT', body: update })).data,
    getDashboard: async (projectId, signal) =>
      (await client.request<AiQaDashboard>(`/v1/ai/qa/projects/${enc(projectId)}/dashboard`, { signal }))
        .data,
  };
}
