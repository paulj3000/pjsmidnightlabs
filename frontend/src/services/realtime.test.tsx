import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { vi } from 'vitest';
import { LIVE_DEBOUNCE_MS, LIVE_POLL_INTERVAL_MS, useAutoRefresh } from '../hooks/useAutoRefresh';
import {
  parseHint,
  RealtimeClient,
  RealtimeContext,
  type HintListener,
  type RealtimeState,
} from './realtime';

class FakeSocket {
  static OPEN = 1;
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {}
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
}

async function flush() {
  await act(async () => {
    for (let i = 0; i < 5; i++) await Promise.resolve();
  });
}

function fakeRealtime(connected: boolean) {
  const listeners = new Set<HintListener>();
  const state: RealtimeState = {
    connected,
    subscribe(l) {
      listeners.add(l);
      return () => listeners.delete(l);
    },
  };
  const emit = (topics: string[]) => listeners.forEach((l) => l({ type: 'changed', topics, at: '' }));
  const wrapper = ({ children }: { children: ReactNode }) => (
    <RealtimeContext.Provider value={state}>{children}</RealtimeContext.Provider>
  );
  return { emit, wrapper };
}

describe('parseHint', () => {
  it('accepts change hints and rejects anything else', () => {
    expect(parseHint('{"type":"changed","topics":["agents",3],"at":"x"}')).toEqual({
      type: 'changed',
      topics: ['agents'],
      at: 'x',
    });
    expect(parseHint('{"type":"pong"}')).toBeNull();
    expect(parseHint('<script>')).toBeNull();
    expect(parseHint({})).toBeNull();
  });
});

describe('RealtimeClient', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal('WebSocket', FakeSocket);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('connects with a single-use ticket, delivers hints and reconnects with a fresh ticket', async () => {
    const sockets: FakeSocket[] = [];
    const getTicket = vi.fn().mockResolvedValueOnce({ ticket: 't1' }).mockResolvedValueOnce({ ticket: 't2' });
    const status = vi.fn();
    const client = new RealtimeClient({
      url: 'wss://ws.example.test/prod',
      getTicket,
      onStatus: status,
      createSocket: (url) => {
        const s = new FakeSocket(url);
        sockets.push(s);
        return s as unknown as WebSocket;
      },
    });
    const hints = vi.fn();
    client.subscribe(hints);
    client.start();
    await flush();
    expect(sockets[0].url).toBe('wss://ws.example.test/prod?ticket=t1');
    sockets[0].open();
    expect(status).toHaveBeenLastCalledWith(true);
    sockets[0].onmessage?.({ data: '{"type":"changed","topics":["qa"],"at":""}' });
    expect(hints).toHaveBeenCalledWith(expect.objectContaining({ topics: ['qa'] }));

    sockets[0].close();
    expect(status).toHaveBeenLastCalledWith(false);
    await act(async () => {
      vi.advanceTimersByTime(1_000);
    });
    await flush();
    expect(sockets[1].url).toBe('wss://ws.example.test/prod?ticket=t2');
    client.stop();
  });

  it('retries when a ticket cannot be obtained', async () => {
    const getTicket = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ ticket: 'ok' });
    const created: string[] = [];
    const client = new RealtimeClient({
      url: 'wss://x',
      getTicket,
      onStatus: () => undefined,
      createSocket: (url) => {
        created.push(url);
        return new FakeSocket(url) as unknown as WebSocket;
      },
    });
    client.start();
    await flush();
    expect(created).toEqual([]);
    await act(async () => {
      vi.advanceTimersByTime(1_000);
    });
    await flush();
    expect(created).toEqual(['wss://x?ticket=ok']);
    client.stop();
  });
});

describe('useAutoRefresh with live updates', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('re-fetches once per burst of change hints', async () => {
    const { emit, wrapper } = fakeRealtime(true);
    const fetcher = vi.fn(async () => 'x');
    renderHook(() => useAutoRefresh(fetcher, 'k'), { wrapper });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(1);
    emit(['agents']);
    emit(['activity']);
    await act(async () => {
      vi.advanceTimersByTime(LIVE_DEBOUNCE_MS);
    });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('polls only as a safety net while connected', async () => {
    const { wrapper } = fakeRealtime(true);
    const fetcher = vi.fn(async () => 'x');
    renderHook(() => useAutoRefresh(fetcher, 'k'), { wrapper });
    await flush();
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(LIVE_POLL_INTERVAL_MS - 60_000);
    });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('keeps 60-second polling when the socket is down', async () => {
    const { wrapper } = fakeRealtime(false);
    const fetcher = vi.fn(async () => 'x');
    renderHook(() => useAutoRefresh(fetcher, 'k'), { wrapper });
    await flush();
    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});
