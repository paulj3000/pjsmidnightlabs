/**
 * Milestone progress exactly as the API computed it. Percentages the API could not compute (null) are
 * shown as "Not enough data", never as 0 % or 100 %, and the explanation lines say how each number was
 * derived and what is unknown.
 */
import { Fragment } from 'react';
import { Link } from 'react-router';
import type { MilestoneProgress } from '../../types/work';
import { labelize } from '../../utils/format';
import { percentText, taskLink } from '../../utils/taskLabels';
import { Percent } from './TaskBadges';

const COUNT_LABELS: Array<[keyof MilestoneProgress['counts'], string]> = [
  ['total', 'Total tasks'],
  ['open', 'Outstanding'],
  ['in_development', 'In development'],
  ['blocked', 'Blocked'],
  ['ready_for_qa', 'Ready for QA'],
  ['verified', 'Verified'],
  ['completed', 'Completed'],
  ['cancelled', 'Cancelled'],
];

export function MilestoneProgressView({
  progress,
  projectId,
  compact = false,
}: {
  progress: MilestoneProgress;
  projectId: string;
  compact?: boolean;
}) {
  return (
    <div data-testid="milestone-progress">
      <div className="mb-3 grid grid-cols-2 gap-4 sm:max-w-[460px]">
        <Percent label="Development progress" value={progress.development_percent} />
        <Percent label="Verification progress" value={progress.verification_percent} />
      </div>
      {!compact && (
        <>
          <dl className="kv">
            {COUNT_LABELS.map(([k, label]) => (
              <Fragment key={k}>
                <dt>{label}</dt>
                <dd>{progress.counts?.[k] ?? 0}</dd>
              </Fragment>
            ))}
            <dt>Outstanding defects</dt>
            <dd>{progress.outstanding_defects}</dd>
            <dt>Pull requests</dt>
            <dd>
              {progress.pull_requests.open} open · {progress.pull_requests.merged} merged
              {progress.pull_requests.unknown ? ` · ${progress.pull_requests.unknown} state unknown` : ''}
            </dd>
            <dt>Release readiness</dt>
            <dd>
              {progress.readiness ? (
                <Link
                  to={taskLink(
                    `/qa/readiness/${encodeURIComponent(progress.readiness.release_candidate_id)}`,
                    projectId,
                  )}
                >
                  {labelize(progress.readiness.status)}
                </Link>
              ) : (
                <span className="text-muted">No release candidate assessed</span>
              )}
            </dd>
          </dl>
          <h3 className="mt-3 text-[1rem]">QA progress</h3>
          {progress.qa_progress.length === 0 ? (
            <p className="text-muted">No test plans linked.</p>
          ) : (
            <ul className="text-[0.9rem]">
              {progress.qa_progress.map((p) => (
                <li key={p.plan_id} className="wrap-anywhere">
                  <Link to={taskLink(`/qa/plans/${encodeURIComponent(p.plan_id)}`, projectId)}>{p.name}</Link>
                  : pass rate {percentText(p.pass_rate)} · {p.total} cases · {p.not_run} not run
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      {progress.explanation.length > 0 && (
        <details className="mt-2" open={!compact}>
          <summary className="cursor-pointer text-[0.88rem]">How these numbers are calculated</summary>
          <ul className="mt-1 text-[0.85rem] text-muted" data-testid="progress-explanation">
            {progress.explanation.map((line, i) => (
              <li key={i} className="wrap-anywhere">
                {line}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
