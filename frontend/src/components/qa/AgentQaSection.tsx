/**
 * QA work associated with an agent (defects assigned to it, plans listing it as a tester). Purely
 * informational and fail-soft: an error is shown inline and never breaks the agent page.
 */
import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { useApi } from '../../services/ApiContext';
import type { AgentQaSummary } from '../../types/qa';
import { relativeTime, formatDateTime } from '../../utils/format';
import { qaErrorMessage } from '../../utils/qaLabels';
import { qaLink } from '../../pages/app/qa/useQaProject';
import { Loading } from '../States';
import { DefectStatusBadge, PlanStatusBadge, SeverityBadge } from './QaBadges';
import { ResultProgress } from './ResultCounts';

export function AgentQaSection({ agentId }: { agentId: string }) {
  const api = useApi();
  const [state, setState] = useState<{ key: string; data?: AgentQaSummary; error?: string }>({ key: '' });

  useEffect(() => {
    const ctrl = new AbortController();
    let promise: Promise<AgentQaSummary>;
    try {
      promise = api.qa.getAgentSummary(agentId, ctrl.signal);
    } catch (err) {
      promise = Promise.reject(err);
    }
    promise
      .then((data) => setState({ key: agentId, data }))
      .catch((err: unknown) => {
        if (!ctrl.signal.aborted)
          setState({ key: agentId, error: qaErrorMessage(err, 'QA data is unavailable.') });
      });
    return () => ctrl.abort();
  }, [api, agentId]);

  const current = state.key === agentId ? state : { key: agentId };

  return (
    <section className="card" aria-labelledby="agent-qa-heading" data-testid="agent-qa">
      <h2 id="agent-qa-heading">QA</h2>
      <p className="text-muted text-[0.85rem]">
        Assignments are informational; nothing is dispatched to the agent.
      </p>
      {current.error ? (
        <p className="text-muted" role="status">
          QA information could not be loaded: {current.error}
        </p>
      ) : !current.data ? (
        <Loading label="Loading QA assignments…" />
      ) : (
        <div className="grid grid-cols-1 gap-x-5 gap-y-4 lg:grid-cols-2">
          <div className="min-w-0">
            <h3>Assigned defects ({current.data.defects.length})</h3>
            {current.data.defects.length === 0 ? (
              <p className="text-muted">No defects are assigned to this agent.</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {current.data.defects.map((d) => (
                  <li key={d.defect_id} className="rounded-control border border-line bg-elev px-3 py-2">
                    <Link
                      to={qaLink(`/qa/defects/${encodeURIComponent(d.defect_id)}`, d.project_id)}
                      className="font-semibold wrap-anywhere"
                    >
                      {d.key} {d.title}
                    </Link>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[0.8rem] text-muted">
                      <DefectStatusBadge status={d.status} />
                      <SeverityBadge severity={d.severity} />
                      <span title={formatDateTime(d.updated_at)}>updated {relativeTime(d.updated_at)}</span>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="min-w-0">
            <h3>Test plan assignments ({current.data.plans.length})</h3>
            {current.data.plans.length === 0 ? (
              <p className="text-muted">This agent is not listed as a tester on any test plan.</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {current.data.plans.map((p) => (
                  <li key={p.plan_id} className="rounded-control border border-line bg-elev px-3 py-2">
                    <Link
                      to={qaLink(`/qa/plans/${encodeURIComponent(p.plan_id)}`, p.project_id)}
                      className="font-semibold wrap-anywhere"
                    >
                      {p.name}
                    </Link>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[0.8rem] text-muted">
                      <PlanStatusBadge status={p.status} />
                      <span>{p.case_count} case(s)</span>
                      {p.target_release && <span>release {p.target_release}</span>}
                    </div>
                    <div className="mt-2">
                      <ResultProgress counts={p.progress} />
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
