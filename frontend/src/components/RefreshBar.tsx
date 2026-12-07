import { errorMessage } from '../services/apiClient';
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
  return (
    <div className="refresh-bar" aria-live="polite">
      <span className="refresh-status" data-testid="refresh-status">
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
        <span className="refresh-error" role="status" data-testid="refresh-error">
          Refresh failed ({errorMessage(error)}). Showing data from {lastUpdated.toLocaleTimeString()};
          retrying automatically.
        </span>
      )}
      <span className="muted refresh-interval">Auto-refresh every {intervalSeconds}s</span>
      <button type="button" className="btn btn-secondary btn-sm" onClick={onRefresh} disabled={refreshing}>
        Refresh now
      </button>
    </div>
  );
}
