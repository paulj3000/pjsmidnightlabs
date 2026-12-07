/** v0.5 fake: every method rejects with "not mocked" unless a test provides it. */
import { vi } from 'vitest';
import type { OrchestratorApi } from '../services/orchestratorApi';

export function fakeOrchestratorApi(overrides: Partial<OrchestratorApi> = {}): OrchestratorApi {
  const handler: ProxyHandler<Partial<OrchestratorApi>> = {
    get(target, prop: string) {
      if (prop in target) return target[prop as keyof OrchestratorApi];
      const fn = vi.fn().mockRejectedValue(new Error(`orchestrator.${prop} not mocked`));
      (target as Record<string, unknown>)[prop] = fn;
      return fn;
    },
  };
  return new Proxy({ ...overrides }, handler) as OrchestratorApi;
}
