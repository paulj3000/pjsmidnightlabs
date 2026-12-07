/** v0.5.2 AI API client: a separate base URL, the same Cognito session as the core API. */
import type { AiStatus } from '../types/ai';
import { ApiError, type ApiClient } from './apiClient';

export interface AiApi {
  /** False when this deployment publishes no AI API URL; calls then fail with `ai_not_configured`. */
  configured: boolean;
  getAiStatus(signal?: AbortSignal): Promise<AiStatus>;
}

export function createAiApi(client: ApiClient | null | undefined): AiApi {
  if (!client) {
    return {
      configured: false,
      getAiStatus: () =>
        Promise.reject(new ApiError(0, 'ai_not_configured', 'The AI API is not configured for this site.')),
    };
  }
  return {
    configured: true,
    getAiStatus: async (signal) => (await client.request<AiStatus>('/v1/ai/status', { signal })).data,
  };
}
