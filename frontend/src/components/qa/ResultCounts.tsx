/**
 * Result counts for a set of executions. The pass rate is shown as "—" when nothing was executed:
 * skipped/blocked/not run are never counted as passed and an empty set never reads as 0% or 100%.
 */
import type { ResultCounts } from '../../types/qa';
import { formatPassRate } from '../../utils/qaLabels';

const SEGMENTS: Array<{
  key: keyof Omit<ResultCounts, 'total' | 'pass_rate'>;
  label: string;
  color: string;
}> = [
  { key: 'passed', label: 'Passed', color: 'bg-good' },
  { key: 'failed', label: 'Failed', color: 'bg-bad' },
  { key: 'blocked', label: 'Blocked', color: 'bg-warn' },
  { key: 'skipped', label: 'Skipped', color: 'bg-info' },
  { key: 'not_run', label: 'Not run', color: 'bg-line-strong' },
  { key: 'not_applicable', label: 'N/A', color: 'bg-muted/40' },
];

/** A thin stacked bar of the counts (decorative; the numbers are always listed as text too). */
export function ResultProgress({ counts, label }: { counts: ResultCounts; label?: string }) {
  const total = counts.total || SEGMENTS.reduce((n, s) => n + (counts[s.key] ?? 0), 0);
  return (
    <div
      className="flex h-2 w-full overflow-hidden rounded-full bg-line"
      role="img"
      aria-label={
        label ??
        (total
          ? `${counts.passed} passed, ${counts.failed} failed, ${counts.blocked} blocked, ${counts.not_run} not run of ${total}`
          : 'No cases')
      }
    >
      {total > 0 &&
        SEGMENTS.map((s) =>
          counts[s.key] ? (
            <span key={s.key} className={s.color} style={{ width: `${(counts[s.key] / total) * 100}%` }} />
          ) : null,
        )}
    </div>
  );
}

export function ResultCountsBar({
  counts,
  showBar = true,
  label,
}: {
  counts: ResultCounts;
  showBar?: boolean;
  /** Accessible name of the list (e.g. "Latest results"). */
  label?: string;
}) {
  const nothingRan = counts.pass_rate === null || counts.pass_rate === undefined;
  return (
    <div className="flex flex-col gap-2" data-testid="result-counts">
      {showBar && <ResultProgress counts={counts} />}
      <dl
        className="m-0 flex flex-wrap gap-x-4 gap-y-1 text-[0.85rem] [&_dd]:m-0 [&_dd]:font-semibold [&_dd]:tabular-nums [&_div]:flex [&_div]:gap-1 [&_dt]:text-muted"
        aria-label={label ?? 'Result counts'}
      >
        {SEGMENTS.map((s) => (
          <div key={s.key}>
            <dt>{s.label}</dt>
            <dd>{counts[s.key] ?? 0}</dd>
          </div>
        ))}
        <div>
          <dt>Pass rate</dt>
          <dd data-testid="pass-rate" title={nothingRan ? 'No executions yet' : 'Passed / executed'}>
            {formatPassRate(counts.pass_rate)}
          </dd>
        </div>
      </dl>
      {nothingRan && <p className="m-0 text-[0.8rem] text-muted">No executions yet</p>}
    </div>
  );
}
