/**
 * Live-update client. The server pushes small "changed" hints over a WebSocket (no data); listeners
 * re-fetch through the normal authenticated API. Connecting uses a single-use ticket from
 * POST /v1/realtime/ticket, so the access token never appears in a WebSocket URL.
 */
import { createContext, useContext } from 'react';

export interface ChangeHint {
  type: 'changed';
  topics: string[];
  at: string;
}

export type HintListener = (hint: ChangeHint) => void;

export interface RealtimeState {
  /** True while the socket is open; pages may then poll far less often. */
  connected: boolean;
  subscribe(listener: HintListener): () => void;
}

export const RealtimeContext = createContext<RealtimeState | null>(null);

export function useRealtime(): RealtimeState | null {
  return useContext(RealtimeContext);
}

type SocketFactory = (url: string) => WebSocket;

export interface RealtimeClientOptions {
  url: string;
  getTicket: () => Promise<{ ticket: string }>;
  onStatus: (connected: boolean) => void;
  createSocket?: SocketFactory;
  /** Keep-alive interval (API Gateway drops idle sockets after 10 minutes). */
  pingMs?: number;
  maxBackoffMs?: number;
}

export function parseHint(data: unknown): ChangeHint | null {
  if (typeof data !== 'string' || data.length > 4096) return null;
  try {
    const value = JSON.parse(data) as Partial<ChangeHint>;
    if (value?.type !== 'changed' || !Array.isArray(value.topics)) return null;
    return {
      type: 'changed',
      topics: value.topics.filter((t) => typeof t === 'string'),
      at: String(value.at ?? ''),
    };
  } catch {
    return null;
  }
}

/** Keeps one socket open, reconnecting with exponential backoff (1 s → 60 s, with jitter). */
export class RealtimeClient {
  private socket: WebSocket | null = null;
  private listeners = new Set<HintListener>();
  private attempts = 0;
  private retryTimer: number | undefined;
  private pingTimer: number | undefined;
  private stopped = false;
  private readonly opts: Required<Omit<RealtimeClientOptions, 'createSocket'>> & {
    createSocket: SocketFactory;
  };

  constructor(options: RealtimeClientOptions) {
    this.opts = {
      pingMs: 5 * 60_000,
      maxBackoffMs: 60_000,
      createSocket: (url) => new WebSocket(url),
      ...options,
    };
  }

  subscribe(listener: HintListener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  start(): void {
    this.stopped = false;
    void this.open();
  }

  stop(): void {
    this.stopped = true;
    window.clearTimeout(this.retryTimer);
    window.clearInterval(this.pingTimer);
    const socket = this.socket;
    this.socket = null;
    socket?.close();
  }

  private async open(): Promise<void> {
    if (this.stopped) return;
    let ticket: string;
    try {
      ticket = (await this.opts.getTicket()).ticket;
    } catch {
      this.scheduleRetry();
      return;
    }
    if (this.stopped) return;
    const sep = this.opts.url.includes('?') ? '&' : '?';
    const socket = this.opts.createSocket(`${this.opts.url}${sep}ticket=${encodeURIComponent(ticket)}`);
    this.socket = socket;
    socket.onopen = () => {
      this.attempts = 0;
      this.opts.onStatus(true);
      window.clearInterval(this.pingTimer);
      this.pingTimer = window.setInterval(() => {
        if (socket.readyState === WebSocket.OPEN) socket.send('{"action":"ping"}');
      }, this.opts.pingMs);
    };
    socket.onmessage = (event: MessageEvent) => {
      const hint = parseHint(event.data);
      if (hint) this.listeners.forEach((l) => l(hint));
    };
    socket.onclose = () => {
      window.clearInterval(this.pingTimer);
      if (this.socket !== socket) return;
      this.socket = null;
      this.opts.onStatus(false);
      this.scheduleRetry();
    };
    socket.onerror = () => socket.close();
  }

  private scheduleRetry(): void {
    if (this.stopped) return;
    const base = Math.min(this.opts.maxBackoffMs, 1000 * 2 ** this.attempts);
    this.attempts += 1;
    this.retryTimer = window.setTimeout(() => void this.open(), base / 2 + Math.random() * (base / 2));
  }
}
