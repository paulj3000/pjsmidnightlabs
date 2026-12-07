/** Production readiness API client (v0.5.1). Read-only. */
import type { Readiness } from '../types/readiness';
import type { ApiClient } from './apiClient';

export interface ReadinessApi {
  getReadiness(signal?: AbortSignal): Promise<Readiness>;
}

export function createReadinessApi(client: ApiClient): ReadinessApi {
  return {
    getReadiness: async (signal) => (await client.request<Readiness>('/v1/readiness', { signal })).data,
  };
}
