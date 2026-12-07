import { errorMessage } from '../services/apiClient';
import { useRealtime } from '../services/realtime';
import { Spinner } from './States';

interface Props {
  lastUpdated: Date | null;
  refreshing: boolean;
  error: Error | null;
  /** Unused: pages refresh themselves (live updates, with polling as the fallback). Kept so callers need not change. */
  onRefresh?: () => void;
  intervalSeconds?: number;
}

/** Shows auto-refresh status: in-flight indicator, live/polling mode and refresh errors. */
export function RefreshBar({ lastUpdated, refreshing, error, intervalSeconds = 60 }: Props) {
  const live = !!useRealtime()?.connected;
  return (
    <div className="flex flex-wrap items-center gap-x-[0.9rem] gap-y-2 text-[0.82rem]" aria-live="polite">
      <span className="inline-flex items-center gap-1.5" data-testid="refresh-status">
        {refreshing ? (
          <>
            <Spinner small /> Refreshing…
          </>
        ) : lastUpdated ? null : (
          'Not loaded yet'
        )}
      </span>
      {error && lastUpdated && (
        <span className="order-5 basis-full text-warn" role="status" data-testid="refresh-error">
          Refresh failed ({errorMessage(error)}). Showing data from {lastUpdated.toLocaleTimeString()};
          retrying automatically.
        </span>
      )}
      {live ? (
        <span className="inline-flex items-center gap-1.5 text-good" data-testid="live-status">
          <span aria-hidden="true" className="size-2 rounded-full bg-good" /> Live updates
        </span>
      ) : (
        <span className="text-muted">Auto-refresh every {intervalSeconds}s</span>
      )}
    </div>
  );
}
