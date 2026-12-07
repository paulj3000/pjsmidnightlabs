import { useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW } from '../../../components/Platform';
import { PlanStatusBadge, PriorityBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ResultProgress } from '../../../components/qa/ResultCounts';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { relativeTime } from '../../../utils/format';
import { formatPassRate, PLAN_STATUSES, PLAN_STATUS_LABELS, qaErrorMessage } from '../../../utils/qaLabels';
import { PlanForm } from './PlanForm';
import { qaLink, useQaProject } from './useQaProject';

const FILTER_KEYS = ['status', 'q', 'sort'] as const;

export default function TestPlans() {
  useDocumentTitle('Test Plans');
  return (
    <QaPage
      title="Test Plans"
      description="Group test cases into plans for a release, feature or environment."
    >
      <PlansBody />
    </QaPage>
  );
}

function PlansBody() {
  const api = useApi();
  const navigate = useNavigate();
  const { projectId } = useQaProject();
  const [f, setF] = useQueryParams(FILTER_KEYS);
  const [creating, setCreating] = useState(false);
  const query = { status: f.status || undefined, q: f.q.trim() || undefined, sort: f.sort || undefined };
  const filterKey = `${projectId}|${JSON.stringify(query)}`;
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) => api.qa.listPlans(projectId, { ...query, limit: 25, cursor: pager.cursor }, signal),
    `plans:${filterKey}|${pager.cursor ?? ''}`,
  );
  const items = state.data?.data.items ?? [];

  return (
    <>
      {creating ? (
        <section className="card" aria-labelledby="new-plan-heading">
          <h2 id="new-plan-heading">New test plan</h2>
          <PlanForm
            submitLabel="Create plan"
            onCancel={() => setCreating(false)}
            onSubmit={async (input) => {
              const plan = await api.qa.createPlan(projectId, input);
              navigate(qaLink(`/qa/plans/${encodeURIComponent(plan.plan_id)}`, projectId));
            }}
          />
        </section>
      ) : (
        <div className="mb-4">
          <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
            New test plan
          </button>
        </div>
      )}

      <section className="card">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 className="m-0">Plans</h2>
          <RefreshBar {...state} onRefresh={state.refresh} />
        </div>
        <div className={FILTER_ROW} role="search" aria-label="Plan filters">
          <input
            type="search"
            aria-label="Search plans"
            placeholder="Search plans…"
            value={f.q}
            onChange={(e) => setF({ q: e.target.value })}
          />
          <select aria-label="Status" value={f.status} onChange={(e) => setF({ status: e.target.value })}>
            <option value="">Not archived</option>
            <option value="all">All, including archived</option>
            {PLAN_STATUSES.map((s) => (
              <option key={s} value={s}>
                {PLAN_STATUS_LABELS[s]}
              </option>
            ))}
          </select>
          <select aria-label="Sort" value={f.sort} onChange={(e) => setF({ sort: e.target.value })}>
            <option value="">Recently updated</option>
            <option value="name">Name</option>
            <option value="priority">Priority</option>
            <option value="created">Created</option>
          </select>
        </div>
        {state.loading ? (
          <Loading label="Loading plans…" />
        ) : !state.data ? (
          <ErrorState title="Could not load plans" message={qaErrorMessage(state.error)} />
        ) : items.length === 0 ? (
          <EmptyState title={f.q || f.status ? 'No plans match these filters' : 'No test plans yet'}>
            Create a plan to group test cases and track their results.
          </EmptyState>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Test plans">
            {items.map((p) => (
              <li
                key={p.plan_id}
                className="rounded-control border border-line bg-elev px-3 py-3"
                data-testid="plan-row"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Link
                    to={qaLink(`/qa/plans/${encodeURIComponent(p.plan_id)}`, projectId)}
                    className="font-semibold wrap-anywhere"
                  >
                    {p.name}
                  </Link>
                  <span className="flex flex-wrap gap-1.5">
                    <PriorityBadge priority={p.priority} />
                    <PlanStatusBadge status={p.status} />
                  </span>
                </div>
                <div className="my-2">
                  <ResultProgress counts={p.progress} />
                </div>
                <div className="flex flex-wrap gap-x-3 text-[0.8rem] text-muted">
                  <span>{p.case_count} case(s)</span>
                  <span>
                    {p.progress.passed} passed · {p.progress.failed} failed · {p.progress.blocked} blocked ·{' '}
                    {p.progress.not_run} not run
                  </span>
                  <span>
                    Pass rate {formatPassRate(p.progress.pass_rate)}
                    {p.progress.pass_rate === null && ' (no executions yet)'}
                  </span>
                  {p.target_release && <span>Release {p.target_release}</span>}
                  <span>Updated {relativeTime(p.updated_at)}</span>
                </div>
              </li>
            ))}
          </ul>
        )}
        <Pager
          page={pager.page}
          hasNext={!!state.data?.pagination?.next_cursor}
          onPrev={pager.prev}
          onNext={() => pager.next(state.data?.pagination?.next_cursor)}
          disabled={state.refreshing}
        />
      </section>
    </>
  );
}
