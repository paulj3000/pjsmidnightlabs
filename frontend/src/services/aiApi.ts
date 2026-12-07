/**
 * AI API client: a separate base URL, the same Cognito session as the core API. v0.6 adds engine routes under
 * /v1/ai/* (settings, providers, budgets, runs, knowledge; see docs/api/openapi.yaml, tag AI); feature modules add
 * typed calls here as they ship UI.
 */
import type { AiStatus } from '../types/ai';
import { createAiPmApi, type AiPmApi } from './aiPmApi';
import { ApiError, type ApiClient } from './apiClient';

export interface AiApi {
  /** False when this deployment publishes no AI API URL; calls then fail with `ai_not_configured`. */
  configured: boolean;
  getAiStatus(signal?: AbortSignal): Promise<AiStatus>;
  /** v0.6 AI Project Manager (PML02): pm.* runs and the report schedule. */
  pm: AiPmApi;
}

export function createAiApi(client: ApiClient | null | undefined): AiApi {
  if (!client) {
    return {
      configured: false,
      getAiStatus: () =>
        Promise.reject(new ApiError(0, 'ai_not_configured', 'The AI API is not configured for this site.')),
      pm: createAiPmApi(null),
    };
  }
  return {
    configured: true,
    getAiStatus: async (signal) => (await client.request<AiStatus>('/v1/ai/status', { signal })).data,
    pm: createAiPmApi(client),
  };
}
