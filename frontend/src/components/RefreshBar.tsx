import { errorMessage } from '../services/apiClient';
import { useRealtime } from '../services/realtime';
import { Spinner } from './States';

interface Props {
  lastUpdated: Date | null;
  refreshing: boolean;
  error: Error | null;
  onRefresh: () => void;
  intervalSeconds?: number;
}

/** Shows auto-refresh status: last successful refresh, in-flight indicator and refresh errors. */
export function RefreshBar({ lastUpdated, refreshing, error, onRefresh, intervalSeconds = 60 }: Props) {
  const live = !!useRealtime()?.connected;
  return (
    <div className="flex flex-wrap items-center gap-x-[0.9rem] gap-y-2 text-[0.82rem]" aria-live="polite">
      <span className="inline-flex items-center gap-1.5" data-testid="refresh-status">
        {refreshing ? (
          <>
            <Spinner small /> Refreshing…
          </>
        ) : lastUpdated ? (
          <>Updated {lastUpdated.toLocaleTimeString()}</>
        ) : (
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
      <button type="button" className="btn btn-secondary btn-sm" onClick={onRefresh} disabled={refreshing}>
        Refresh now
      </button>
    </div>
  );
}
