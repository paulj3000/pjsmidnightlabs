import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { config } from '../config';
import { useApi } from './ApiContext';
import { RealtimeClient, RealtimeContext, type HintListener, type RealtimeState } from './realtime';

/** Opens the live-updates socket for signed-in pages. Without a configured URL, pages simply poll. */
export function RealtimeProvider({
  children,
  url = config.realtimeUrl,
}: {
  children: ReactNode;
  url?: string;
}) {
  const api = useApi();
  const [connected, setConnected] = useState(false);
  const listeners = useRef(new Set<HintListener>());

  useEffect(() => {
    if (!url || typeof WebSocket === 'undefined') return;
    const client = new RealtimeClient({
      url,
      getTicket: () => api.getRealtimeTicket(),
      onStatus: setConnected,
    });
    const off = client.subscribe((hint) => listeners.current.forEach((l) => l(hint)));
    client.start();
    return () => {
      off();
      client.stop();
      setConnected(false);
    };
  }, [api, url]);

  const value = useMemo<RealtimeState>(
    () => ({
      connected,
      subscribe(listener) {
        listeners.current.add(listener);
        return () => listeners.current.delete(listener);
      },
    }),
    [connected],
  );
  return <RealtimeContext.Provider value={value}>{children}</RealtimeContext.Provider>;
}
