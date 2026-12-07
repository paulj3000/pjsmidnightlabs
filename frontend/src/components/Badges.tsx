const STATUS_TONES: Record<string, string> = {
  success: 'good',
  succeeded: 'good',
  released: 'good',
  done: 'good',
  completed: 'good',
  complete: 'good',
  ok: 'good',
  passed: 'good',
  running: 'info',
  started: 'info',
  active: 'info',
  in_progress: 'info',
  working: 'info',
  pending: 'neutral',
  queued: 'neutral',
  waiting: 'neutral',
  idle: 'neutral',
  warning: 'warn',
  blocked: 'warn',
  refused: 'warn',
  degraded: 'warn',
  failed: 'bad',
  failure: 'bad',
  error: 'bad',
  crashed: 'bad',
  revoked: 'bad',
  expired: 'warn',
};

/** Explicitly reported status (from data.status). Displayed verbatim, toned by common keywords. */
export function StatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <span className="text-muted">—</span>;
  const tone = STATUS_TONES[status.toLowerCase().replace(/[\s-]+/g, '_')] ?? 'neutral';
  return (
    <span className={`badge badge-${tone}`} title="Status reported by the agent">
      {status}
    </span>
  );
}

/** Reporting freshness: derived from the last report time only — NOT whether the agent is running. */
export function FreshnessBadge({ freshness, minutes }: { freshness?: 'recent' | 'stale'; minutes: number }) {
  if (!freshness) return null;
  return freshness === 'recent' ? (
    <span className="badge badge-outline-good" title={`Reported within the last ${minutes} minutes`}>
      Reported recently
    </span>
  ) : (
    <span className="badge badge-outline-muted" title={`No report in the last ${minutes} minutes`}>
      No recent report
    </span>
  );
}
