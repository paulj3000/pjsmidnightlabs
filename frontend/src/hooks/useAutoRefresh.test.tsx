import { act, renderHook } from '@testing-library/react';
import { vi } from 'vitest';
import { useAutoRefresh } from './useAutoRefresh';

async function flush() {
  await act(async () => {
    for (let i = 0; i < 5; i++) await Promise.resolve();
  });
}

describe('useAutoRefresh', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('loads immediately and refreshes every 60 seconds', async () => {
    let n = 0;
    const fetcher = vi.fn(async () => ++n);
    const { result } = renderHook(() => useAutoRefresh(fetcher, 'k'));
    await flush();
    expect(result.current.data).toBe(1);
    expect(result.current.lastUpdated).toBeInstanceOf(Date);
    await act(async () => {
      vi.advanceTimersByTime(59_000);
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(1_000);
    });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(result.current.data).toBe(2);
  });

  it('retains previous data when a refresh fails and recovers automatically', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce('first')
      .mockRejectedValueOnce(new Error('temporary outage'))
      .mockResolvedValueOnce('recovered');
    const { result } = renderHook(() => useAutoRefresh(fetcher, 'k'));
    await flush();
    expect(result.current.data).toBe('first');
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    await flush();
    expect(result.current.data).toBe('first');
    expect(result.current.error?.message).toBe('temporary outage');
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    await flush();
    expect(result.current.data).toBe('recovered');
    expect(result.current.error).toBeNull();
  });

  it('never runs overlapping requests', async () => {
    let resolve: (v: string) => void = () => undefined;
    let active = 0;
    let maxActive = 0;
    const fetcher = vi.fn(
      () =>
        new Promise<string>((r) => {
          active++;
          maxActive = Math.max(maxActive, active);
          resolve = (v) => {
            active--;
            r(v);
          };
        }),
    );
    const { result } = renderHook(() => useAutoRefresh(fetcher, 'k'));
    await flush();
    act(() => result.current.refresh());
    act(() => result.current.refresh());
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(result.current.refreshing).toBe(true);
    await act(async () => resolve('a'));
    await flush();
    // Coalesced follow-up request runs after the first completes.
    expect(fetcher).toHaveBeenCalledTimes(2);
    await act(async () => resolve('b'));
    await flush();
    expect(maxActive).toBe(1);
    expect(result.current.data).toBe('b');
  });

  it('restarts when the key changes and ignores stale responses', async () => {
    const resolvers: Record<string, (v: string) => void> = {};
    const fetcher = vi.fn((signal: AbortSignal) => {
      void signal;
      return new Promise<string>((r) => {
        resolvers[String(fetcher.mock.calls.length)] = r;
      });
    });
    const { result, rerender } = renderHook(({ k }) => useAutoRefresh(fetcher, k), {
      initialProps: { k: 'a' },
    });
    await flush();
    rerender({ k: 'b' });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(2);
    await act(async () => resolvers['1']('stale'));
    await flush();
    expect(result.current.data).toBeUndefined();
    await act(async () => resolvers['2']('fresh'));
    await flush();
    expect(result.current.data).toBe('fresh');
  });

  it('supports manual refresh', async () => {
    let n = 0;
    const fetcher = vi.fn(async () => ++n);
    const { result } = renderHook(() => useAutoRefresh(fetcher, 'k'));
    await flush();
    act(() => result.current.refresh());
    await flush();
    expect(result.current.data).toBe(2);
  });
});
