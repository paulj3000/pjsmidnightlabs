/**
 * QA Manager test fixtures and a fake QaApi. Every method rejects with "not mocked" unless a test
 * (or a default below) provides a value, so a page cannot silently depend on an unmocked call.
 */
import { vi } from 'vitest';
import type { QaApi } from '../services/qaApi';

export function fakeQaApi(overrides: Partial<QaApi> = {}): QaApi {
  const handler: ProxyHandler<Partial<QaApi>> = {
    get(target, prop: string) {
      if (prop in target) return target[prop as keyof QaApi];
      const fn = vi.fn().mockRejectedValue(new Error(`qa.${prop} not mocked`));
      (target as Record<string, unknown>)[prop] = fn;
      return fn;
    },
  };
  return new Proxy({ ...overrides }, handler) as QaApi;
}
