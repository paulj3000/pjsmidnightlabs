/**
 * v0.4 fakes. Every method rejects with "not mocked" unless a test provides it, so a page cannot
 * silently depend on an unmocked call. Sample data for Task Manager tests lives here too.
 */
import { vi } from 'vitest';
import type { IntegrationsApi } from '../services/integrationsApi';
import type { WorkApi } from '../services/workApi';

function strictFake<T extends object>(name: string, overrides: Partial<T>): T {
  const handler: ProxyHandler<Partial<T>> = {
    get(target, prop: string) {
      if (prop in target) return target[prop as keyof T];
      const fn = vi.fn().mockRejectedValue(new Error(`${name}.${prop} not mocked`));
      (target as Record<string, unknown>)[prop] = fn;
      return fn;
    },
  };
  return new Proxy({ ...overrides }, handler) as T;
}

export const fakeWorkApi = (overrides: Partial<WorkApi> = {}): WorkApi => strictFake('work', overrides);
export const fakeIntegrationsApi = (overrides: Partial<IntegrationsApi> = {}): IntegrationsApi =>
  strictFake('integrations', overrides);
