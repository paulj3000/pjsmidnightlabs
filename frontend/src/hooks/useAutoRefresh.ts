import { useCallback, useEffect, useRef, useState } from 'react';
import { useRealtime } from '../services/realtime';

/** While live updates are connected, polling is only a safety net. */
export const LIVE_POLL_INTERVAL_MS = 5 * 60_000;
/** Change hints arriving in a burst trigger a single re-fetch. */
export const LIVE_DEBOUNCE_MS = 750;

export interface AutoRefreshState<T> {
  data: T | undefined;
  error: Error | null;
  /** True only for the first load (no data yet). */
  loading: boolean;
  /** True while any request (initial, automatic or manual) is in flight. */
  refreshing: boolean;
  lastUpdated: Date | null;
  refresh: () => void;
}

interface Snapshot<T> {
  key: string;
  data: T | undefined;
  error: Error | null;
  lastUpdated: Date | null;
}

/**
 * Polls `fetcher` every `intervalMs` (60 s by default) without reloading the page.
 *
 * - never overlaps requests (a refresh requested while one is running is coalesced),
 * - keeps the previously loaded data when a refresh fails and recovers automatically on the next tick,
 * - restarts cleanly (aborting stale requests) when `key` changes, e.g. new filters or page,
 * - refreshes immediately when the browser tab becomes visible again,
 * - with live updates connected (RealtimeProvider), re-fetches as soon as the server reports a change
 *   and polls only every LIVE_POLL_INTERVAL_MS as a safety net.
 */
export function useAutoRefresh<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  key: string,
  intervalMs = 60_000,
): AutoRefreshState<T> {
  const [snapshot, setSnapshot] = useState<Snapshot<T>>({
    key,
    data: undefined,
    error: null,
    lastUpdated: null,
  });
  const [refreshing, setRefreshing] = useState(false);
  const realtime = useRealtime();
  const live = !!realtime?.connected;
  const effectiveInterval = live ? Math.max(intervalMs, LIVE_POLL_INTERVAL_MS) : intervalMs;
  const fetcherRef = useRef(fetcher);
  const runRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    fetcherRef.current = fetcher;
  });

  useEffect(() => {
    // All coordination state is local to this effect, so a key change fully isolates old requests.
    let disposed = false;
    let inFlight = false;
    let pending = false;
    let controller: AbortController | null = null;

    const run = async () => {
      await Promise.resolve();
      if (disposed) return;
      if (inFlight) {
        pending = true;
        return;
      }
      inFlight = true;
      controller = new AbortController();
      setRefreshing(true);
      try {
        const result = await fetcherRef.current(controller.signal);
        if (!disposed) setSnapshot({ key, data: result, error: null, lastUpdated: new Date() });
      } catch (err) {
        if (!disposed) {
          const error = err instanceof Error ? err : new Error(String(err));
          setSnapshot((prev) =>
            prev.key === key ? { ...prev, error } : { key, data: undefined, error, lastUpdated: null },
          );
        }
      } finally {
        inFlight = false;
        if (!disposed) {
          setRefreshing(false);
          if (pending) {
            pending = false;
            void run();
          }
        }
      }
    };

    runRef.current = () => void run();
    void run();
    const timer = window.setInterval(() => void run(), effectiveInterval);
    const onVisible = () => {
      if (document.visibilityState === 'visible') void run();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      disposed = true;
      controller?.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [key, effectiveInterval]);

  useEffect(() => {
    if (!realtime) return;
    let timer: number | undefined;
    const off = realtime.subscribe(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => runRef.current(), LIVE_DEBOUNCE_MS);
    });
    return () => {
      off();
      window.clearTimeout(timer);
    };
  }, [realtime]);

  const refresh = useCallback(() => runRef.current(), []);
  const current = snapshot.key === key ? snapshot : { key, data: undefined, error: null, lastUpdated: null };
  return {
    data: current.data,
    error: current.error,
    loading: current.data === undefined && current.error === null,
    refreshing,
    lastUpdated: current.lastUpdated,
    refresh,
  };
}
