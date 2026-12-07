import { useState } from 'react';
import { Link } from 'react-router';
import { STACKED_TABLE } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { RuleExecution, RuleExecutionState } from '../../types/orchestrator';
import { formatDateTime, labelize } from '../../utils/format';
import { Notice } from '../States';
import { EXECUTION_STATE_LABELS } from './constants';

const STATE_BADGE: Record<RuleExecutionState, string> = {
  pending: 'badge badge-info',
  processing: 'badge badge-info',
  completed: 'badge badge-good',
  failed: 'badge badge-warn',
  dead_letter: 'badge badge-bad',
};

export function ExecutionStateBadge({ state }: { state: RuleExecutionState | undefined }) {
  const s = state ?? 'completed';
  return <span className={STATE_BADGE[s] ?? 'badge badge-neutral'}>{EXECUTION_STATE_LABELS[s] ?? s}</span>;
}

/**
 * Rule executions with their durable state (pending → processing → completed | failed → dead-lettered),
 * attempts and a Retry action for failed / dead-lettered ones. Retrying is a user action and is audited.
 */
export function RuleExecutionsTable({
  items,
  showRule = false,
  onRetried,
}: {
  items: RuleExecution[];
  showRule?: boolean;
  onRetried: (updated: RuleExecution) => void;
}) {
  const api = useApi();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function retry(x: RuleExecution) {
    setBusy(x.execution_id);
    setError(null);
    try {
      onRetried(await api.orchestrator.retryRuleExecution(x.rule_id, x.execution_id));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      {error && <Notice kind="error">Could not retry: {error}</Notice>}
      <div className="overflow-x-auto">
        <table className={STACKED_TABLE}>
          <thead>
            <tr>
              <th>When</th>
              {showRule && <th>Rule</th>}
              <th>Event</th>
              <th>State</th>
              <th>Outcome</th>
              <th>Attempts</th>
              <th>Details</th>
              <th>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((x) => (
              <tr key={`${x.rule_id}:${x.execution_id}`} data-testid="rule-execution" data-state={x.state}>
                <td>{formatDateTime(x.at)}</td>
                {showRule && (
                  <td className="wrap-anywhere">
                    <Link to={`/orchestrator/rules/${encodeURIComponent(x.rule_id)}`}>
                      {x.rule_name ?? x.rule_id}
                    </Link>
                  </td>
                )}
                <td className="wrap-anywhere">{x.event_title ?? x.event_type ?? x.event_id}</td>
                <td>
                  <ExecutionStateBadge state={x.state} />
                </td>
                <td>{x.outcome ? labelize(x.outcome) : '—'}</td>
                <td>
                  {x.attempts ?? 0}
                  {x.max_attempts ? ` / ${x.max_attempts}` : ''}
                  {x.state === 'failed' && x.next_attempt_at && (
                    <span className="block text-[0.8rem] text-muted">
                      next {formatDateTime(x.next_attempt_at)}
                    </span>
                  )}
                </td>
                <td className="wrap-anywhere">{x.last_error ?? x.details ?? '—'}</td>
                <td>
                  {x.retryable && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={busy === x.execution_id}
                      aria-label={`Retry execution ${x.execution_id}`}
                      onClick={() => void retry(x)}
                    >
                      {busy === x.execution_id ? 'Retrying…' : 'Retry'}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
