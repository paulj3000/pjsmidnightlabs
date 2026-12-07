/**
 * Job page panel (v0.5.1): the job's cost kind, the limits it runs with, the hard-cost-limit policy (and any
 * audited exception) and each attempt's budget reservation. Provider-reported and estimated amounts are
 * shown in separate columns; estimates are always labelled.
 */
import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { BudgetReservation } from '../../types/budgets';
import {
  COST_KIND_TONES,
  costKindLabel,
  formatEstimatedUsd,
  formatLimit,
  formatSeconds,
  formatUsd,
} from '../../utils/budgets';
import { formatDateTime } from '../../utils/format';
import { badgeClass } from '../../utils/orchestratorLabels';

const DL = 'grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 m-0';

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted">{label}</dt>
      <dd className="m-0 min-w-0 break-words">{children}</dd>
    </>
  );
}

const RESERVATION_STATUS: Record<BudgetReservation['status'], string> = {
  active: 'Reserved (running)',
  settled: 'Settled',
  released: 'Released',
};

export function JobBudgetPanel({ jobId, refreshKey }: { jobId: string; refreshKey?: string | number }) {
  const api = useApi();
  const budget = useLoader(
    (signal) => api.budgets.getJobBudget(jobId, signal),
    `job-budget:${jobId}:${refreshKey}`,
  );
  const data = budget.data;

  return (
    <section className="card" aria-labelledby="job-budget" data-testid="job-budget">
      <h2 id="job-budget">Budget and limits</h2>
      {budget.loading && <p className="text-muted">Loading budget…</p>}
      {budget.error && !data && <p className="text-bad">Budget unavailable: {errorMessage(budget.error)}</p>}
      {data && (
        <>
          <p className="m-0 mb-2 flex flex-wrap items-center gap-2">
            <span
              className={badgeClass(COST_KIND_TONES[data.cost_kind] ?? 'neutral')}
              data-testid="cost-kind"
            >
              Cost: {costKindLabel(data.cost_kind)}
            </span>
            <span className={badgeClass(data.hard_cost_enforcement ? 'good' : 'warn')}>
              {data.hard_cost_enforcement ? 'Monetary limit enforceable' : 'Monetary limit not enforceable'}
            </span>
            {data.simulated && <span className={badgeClass('info')}>Simulated (synthetic numbers)</span>}
          </p>
          {data.provider_note && <p className="text-[0.85rem] text-muted">{data.provider_note}</p>}
          <dl className={DL}>
            <Row label="Max cost">{formatLimit(data.limits.max_cost_usd)}</Row>
            <Row label="Max tokens">
              {data.limits.max_tokens == null ? 'No limit' : data.limits.max_tokens.toLocaleString()}
            </Row>
            <Row label="Max duration">{formatSeconds(data.limits.max_duration_seconds)}</Row>
            <Row label="Max offline">{formatSeconds(data.limits.max_offline_seconds)}</Row>
            <Row label="Max output">{data.limits.max_output_bytes.toLocaleString()} bytes</Row>
          </dl>
          {data.policy.hard_limit_required && (
            <div className="mt-3" data-testid="hard-limit-policy">
              <strong>A hard cost limit is required by policy.</strong>{' '}
              {data.policy.satisfied ? (
                <span>This job satisfies it.</span>
              ) : data.policy.policy_exception ? (
                <span className={badgeClass('warn')} data-testid="policy-exception">
                  Allowed by an audited policy exception
                </span>
              ) : (
                <span className="text-bad">This job cannot satisfy it.</span>
              )}
              {data.policy.policy_exception_reason && (
                <p className="m-0 mt-1 text-[0.85rem]">
                  Exception reason: {data.policy.policy_exception_reason}
                </p>
              )}
              {!data.policy.satisfied && (
                <ul className="m-0 mt-1 pl-5 text-[0.85rem]">
                  {data.policy.problems.map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {data.status_reasons.length > 0 && (
            <div className="mt-3" data-testid="budget-reasons">
              <strong>Blocked by budget:</strong>
              <ul className="m-0 mt-1 pl-5 text-[0.85rem]">
                {data.status_reasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
          )}
          <h3 className="mt-3 text-[0.95rem]">Reservations</h3>
          {data.reservations.length === 0 ? (
            <p className="m-0 text-muted">No budget reserved yet (reserved when a host claims the job).</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="table" data-testid="reservations">
                <thead>
                  <tr>
                    <th scope="col">Attempt</th>
                    <th scope="col">Status</th>
                    <th scope="col">Reserved</th>
                    <th scope="col">Provider reported</th>
                    <th scope="col">Estimated</th>
                  </tr>
                </thead>
                <tbody>
                  {data.reservations.map((r) => (
                    <tr key={r.reservation_id}>
                      <td>{r.attempt}</td>
                      <td>
                        {RESERVATION_STATUS[r.status] ?? r.status}
                        {r.overshoot && <span className={`${badgeClass('bad')} ml-1`}>Over job limit</span>}
                        {r.policy_exception && (
                          <span className={`${badgeClass('warn')} ml-1`}>Policy exception</span>
                        )}
                        {r.settled_at && (
                          <div className="text-[0.8rem] text-muted">{formatDateTime(r.settled_at)}</div>
                        )}
                      </td>
                      <td>{formatEstimatedUsd(r.reserved_estimate_usd)}</td>
                      <td>
                        {r.provider_reported_usd == null
                          ? 'Not reported'
                          : formatUsd(r.provider_reported_usd)}
                      </td>
                      <td>{r.estimated_usd == null ? '—' : formatEstimatedUsd(r.estimated_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="mt-2 text-[0.8rem] text-muted">
            Reservations and estimates are not exact. Monetary limits are enforced only from provider-reported
            usage, at each lease renewal, so a job can overshoot.{' '}
            <Link to="/docs/orchestrator/budgets">Details</Link>
          </p>
        </>
      )}
    </section>
  );
}
