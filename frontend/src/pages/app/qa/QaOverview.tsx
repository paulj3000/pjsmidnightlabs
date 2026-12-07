import { Link } from 'react-router';
import { ActivityItem } from '../../../components/ActivityTimeline';
import { FILTER_ROW, StatTile } from '../../../components/Platform';
import { OutcomeBadge, ReadinessBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ResultCountsBar } from '../../../components/qa/ResultCounts';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import type { QaOverview as Overview } from '../../../types/qa';
import { formatDateTime, relativeTime } from '../../../utils/format';
import {
  ENVIRONMENTS,
  ENVIRONMENT_LABELS,
  formatPassRate,
  qaErrorMessage,
  SEVERITIES,
  SEVERITY_LABELS,
  TEST_TYPES,
  TEST_TYPE_LABELS,
} from '../../../utils/qaLabels';
import { qaLink, useQaProject } from './useQaProject';

const FILTER_KEYS = [
  'scope',
  'environment',
  'test_type',
  'severity',
  'from',
  'to',
  'repository',
  'subsystem',
  'release',
] as const;

export default function QaOverview() {
  useDocumentTitle('QA Overview');
  return (
    <QaPage
      title="QA Overview"
      description="Test plans, executions, automated results, defects and release readiness at a glance."
    >
      <OverviewBody />
    </QaPage>
  );
}

function OverviewBody() {
  const api = useApi();
  const { projectId, projects } = useQaProject();
  const [f, setF] = useQueryParams(FILTER_KEYS);
  const allProjects = f.scope === 'all';
  const query = {
    project_id: allProjects ? undefined : projectId,
    environment: f.environment || undefined,
    test_type: f.test_type || undefined,
    severity: f.severity || undefined,
    from: f.from ? new Date(`${f.from}T00:00:00`).toISOString() : undefined,
    to: f.to ? new Date(`${f.to}T23:59:59.999`).toISOString() : undefined,
    repository: f.repository.trim() || undefined,
    subsystem: f.subsystem.trim() || undefined,
    release: f.release.trim() || undefined,
  };
  const key = JSON.stringify(query);
  const state = useAutoRefresh((signal) => api.qa.getOverview(query, signal), `qa-overview:${key}`);
  const projectNames = Object.fromEntries((projects ?? []).map((p) => [p.project_id, p.name]));
  const filtered = FILTER_KEYS.some((k) => k !== 'scope' && f[k]);

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <fieldset className="m-0 flex flex-wrap gap-1 border-0 p-0" aria-label="Overview scope">
          <legend className="sr-only">Overview scope</legend>
          <button
            type="button"
            className={`btn btn-sm ${allProjects ? 'btn-secondary' : 'btn-primary'}`}
            aria-pressed={!allProjects}
            onClick={() => setF({ scope: '' })}
          >
            Selected project
          </button>
          <button
            type="button"
            className={`btn btn-sm ${allProjects ? 'btn-primary' : 'btn-secondary'}`}
            aria-pressed={allProjects}
            onClick={() => setF({ scope: 'all' })}
          >
            All projects
          </button>
        </fieldset>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>

      <div className={FILTER_ROW} role="search" aria-label="Overview filters">
        <select
          aria-label="Environment"
          value={f.environment}
          onChange={(e) => setF({ environment: e.target.value })}
        >
          <option value="">All environments</option>
          {ENVIRONMENTS.map((e) => (
            <option key={e} value={e}>
              {ENVIRONMENT_LABELS[e]}
            </option>
          ))}
        </select>
        <select
          aria-label="Test type"
          value={f.test_type}
          onChange={(e) => setF({ test_type: e.target.value })}
        >
          <option value="">All test types</option>
          {TEST_TYPES.map((t) => (
            <option key={t} value={t}>
              {TEST_TYPE_LABELS[t]}
            </option>
          ))}
        </select>
        <select
          aria-label="Defect severity"
          value={f.severity}
          onChange={(e) => setF({ severity: e.target.value })}
        >
          <option value="">All severities</option>
          {SEVERITIES.map((s) => (
            <option key={s} value={s}>
              {SEVERITY_LABELS[s]}
            </option>
          ))}
        </select>
        <input
          type="search"
          aria-label="Repository"
          placeholder="Repository (owner/name)"
          value={f.repository}
          onChange={(e) => setF({ repository: e.target.value })}
        />
        <input
          type="search"
          aria-label="Subsystem"
          placeholder="Subsystem"
          value={f.subsystem}
          onChange={(e) => setF({ subsystem: e.target.value })}
        />
        <input
          type="search"
          aria-label="Release"
          placeholder="Release"
          value={f.release}
          onChange={(e) => setF({ release: e.target.value })}
        />
        <label className="flex items-center gap-1.5 text-[0.85rem] text-muted">
          From
          <input
            type="date"
            aria-label="From date"
            value={f.from}
            onChange={(e) => setF({ from: e.target.value })}
          />
        </label>
        <label className="flex items-center gap-1.5 text-[0.85rem] text-muted">
          To
          <input
            type="date"
            aria-label="To date"
            value={f.to}
            onChange={(e) => setF({ to: e.target.value })}
          />
        </label>
        {filtered && (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() =>
              setF({
                environment: '',
                test_type: '',
                severity: '',
                from: '',
                to: '',
                repository: '',
                subsystem: '',
                release: '',
              })
            }
          >
            Clear filters
          </button>
        )}
      </div>

      {state.loading ? (
        <Loading label="Loading QA overview…" />
      ) : !state.data ? (
        <ErrorState title="Could not load the QA overview" message={qaErrorMessage(state.error)} />
      ) : (
        <OverviewContent
          data={state.data}
          projectId={projectId}
          projectNames={projectNames}
          all={allProjects}
        />
      )}

      <QaActivity projectId={allProjects ? undefined : projectId} />
    </>
  );
}

function OverviewContent({
  data,
  projectId,
  projectNames,
  all,
}: {
  data: Overview;
  projectId: string;
  projectNames: Record<string, string>;
  all: boolean;
}) {
  const link = (path: string, pid = projectId) => qaLink(path, pid);
  const latest = data.latest_results;
  return (
    <>
      {data.partial && (
        <Notice kind="warning">
          Only the first {data.projects_included} projects are included in this overview; some data is not
          shown.
        </Notice>
      )}
      <section
        className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-[0.9rem]"
        aria-label="QA summary"
      >
        <StatTile label="Test plans" value={data.plans.total} to={all ? undefined : link('/qa/plans')} />
        <StatTile label="Test cases" value={data.cases.total} to={all ? undefined : link('/qa/cases')} />
        <StatTile label="Active runs" value={data.runs.active} to={all ? undefined : link('/qa/runs')} />
        <StatTile label="Passed (latest)" value={latest.passed} />
        <StatTile label="Failed (latest)" value={latest.failed} tone={latest.failed ? 'bad' : undefined} />
        <StatTile
          label="Blocked (latest)"
          value={latest.blocked}
          tone={latest.blocked ? 'warn' : undefined}
        />
        <StatTile label="Awaiting execution" value={data.awaiting_execution} />
        <StatTile
          label="Open defects"
          value={data.defects.open}
          to={all ? undefined : link('/qa/defects')}
          tone={data.defects.open ? 'warn' : undefined}
        />
        <StatTile
          label="Critical defects"
          value={data.defects.critical_open}
          tone={data.defects.critical_open ? 'bad' : undefined}
          hint={`${data.defects.high_open} high`}
        />
        <StatTile label="Awaiting retest" value={data.defects.awaiting_retest} />
      </section>

      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-2">
        <section className="card min-w-0" aria-labelledby="latest-results-heading">
          <h2 id="latest-results-heading">Latest applicable results</h2>
          <p className="text-[0.85rem] text-muted">
            The most recent finalized result of each test case. Older executions of the same case are not
            counted here.
          </p>
          <ResultCountsBar counts={latest} label="Latest applicable results" />
        </section>
        <section className="card min-w-0" aria-labelledby="historical-results-heading">
          <h2 id="historical-results-heading">Historical results (window)</h2>
          <p className="text-[0.85rem] text-muted">
            Every finalized execution in the selected period, including repeated executions of the same case.
          </p>
          <ResultCountsBar counts={data.historical_results} label="Historical results" />
        </section>

        <section className="card min-w-0" aria-labelledby="automated-heading">
          <h2 id="automated-heading">Automated tests</h2>
          <p className="text-[0.85rem] text-muted">
            {data.automated.reports_recent} report(s) received recently.
          </p>
          {data.automated.latest_outcomes.length === 0 ? (
            <p className="text-muted">No automated test reports yet.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0" aria-label="Latest automated outcomes">
              {data.automated.latest_outcomes.map((o) => (
                <li key={o.report_id} className="flex flex-wrap items-center gap-2">
                  <OutcomeBadge outcome={o.outcome} />
                  <Link
                    to={link(`/qa/automated/${encodeURIComponent(o.report_id)}`, o.project_id)}
                    className="wrap-anywhere"
                  >
                    {o.suite}
                  </Link>
                  <span className="text-[0.8rem] text-muted">
                    {o.branch && `${o.branch} · `}pass rate {formatPassRate(o.pass_rate)} ·{' '}
                    {relativeTime(o.received_at)}
                    {all && projectNames[o.project_id] && ` · ${projectNames[o.project_id]}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {data.automated.trend.length > 0 && (
            <TrendTable
              caption="Automated reports per day"
              columns={['Passed', 'Failed', 'Reports']}
              rows={data.automated.trend.map((t) => ({
                date: t.date,
                values: [t.passed, t.failed, t.reports],
                passed: t.passed,
                failed: t.failed,
                total: t.reports,
              }))}
            />
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="manual-trend-heading">
          <h2 id="manual-trend-heading">Manual execution trend</h2>
          {data.manual_trend.length === 0 ? (
            <p className="text-muted">No executions yet.</p>
          ) : (
            <TrendTable
              caption="Finalized manual executions per day"
              columns={['Passed', 'Failed', 'Blocked', 'Executions']}
              rows={data.manual_trend.map((t) => ({
                date: t.date,
                values: [t.passed, t.failed, t.blocked, t.executions],
                passed: t.passed,
                failed: t.failed,
                total: t.executions,
              }))}
            />
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="regression-heading">
          <h2 id="regression-heading">Regression</h2>
          <p className="text-[0.85rem] text-muted">
            {data.regression.proposed} recommendation(s) awaiting a decision.
          </p>
          {data.regression.recent.length === 0 ? (
            <p className="text-muted">No regression recommendations yet.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {data.regression.recent.map((r) => (
                <li key={r.recommendation_id}>
                  <Link to={link('/qa/regression', r.project_id)} className="wrap-anywhere">
                    {r.repository ?? 'Manual'}
                    {r.pull_number ? ` #${r.pull_number}` : ''}
                  </Link>{' '}
                  <span className="text-[0.8rem] text-muted">
                    {r.cases.length} case(s) · {r.status} · {relativeTime(r.created_at)}
                    {!r.coverage_complete && ' · coverage incomplete'}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="readiness-heading">
          <h2 id="readiness-heading">Release readiness</h2>
          {data.readiness.length === 0 ? (
            <p className="text-muted">No release candidates.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {data.readiness.map((r) => (
                <li key={r.rc_id} className="flex flex-wrap items-center gap-2">
                  <ReadinessBadge status={r.status} />
                  <Link
                    to={link(`/qa/readiness/${encodeURIComponent(r.rc_id)}`, r.project_id)}
                    className="wrap-anywhere"
                  >
                    {r.name}
                  </Link>
                  <span className="text-[0.8rem] text-muted" title={formatDateTime(r.updated_at)}>
                    {all && projectNames[r.project_id] && `${projectNames[r.project_id]} · `}
                    {relativeTime(r.updated_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <p className="text-[0.8rem] text-muted">Generated {formatDateTime(data.generated_at)}.</p>
    </>
  );
}

interface TrendRow {
  date: string;
  values: number[];
  passed: number;
  failed: number;
  total: number;
}

/** Accessible table with a small CSS bar per day (passed vs failed share of the day's total). */
function TrendTable({ caption, columns, rows }: { caption: string; columns: string[]; rows: TrendRow[] }) {
  const max = Math.max(1, ...rows.map((r) => r.total));
  return (
    <div className="mt-3 overflow-x-auto">
      <table className="table">
        <caption className="mb-1 text-left text-[0.8rem] text-muted">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Date</th>
            {columns.map((c) => (
              <th key={c} scope="col">
                {c}
              </th>
            ))}
            <th scope="col">
              <span className="sr-only">Chart</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.date}>
              <th scope="row" className="font-normal normal-case tracking-normal text-ink">
                {r.date}
              </th>
              {r.values.map((v, i) => (
                <td key={i} className="tabular-nums">
                  {v}
                </td>
              ))}
              <td className="w-[40%] min-w-[80px]" aria-hidden="true">
                <div
                  className="flex h-2 overflow-hidden rounded-full bg-line"
                  style={{ width: `${(r.total / max) * 100}%` }}
                >
                  {r.total > 0 && (
                    <>
                      <span className="bg-good" style={{ width: `${(r.passed / r.total) * 100}%` }} />
                      <span className="bg-bad" style={{ width: `${(r.failed / r.total) * 100}%` }} />
                    </>
                  )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function QaActivity({ projectId }: { projectId?: string }) {
  const api = useApi();
  const state = useAutoRefresh(
    (signal) => api.listActivity({ category: 'qa', project_id: projectId, limit: 10 }, signal),
    `qa-activity:${projectId ?? 'all'}`,
  );
  const items = state.data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby="qa-activity-heading">
      <h2 id="qa-activity-heading">Recent QA activity</h2>
      {state.loading ? (
        <Loading label="Loading activity…" />
      ) : !state.data ? (
        <p className="text-muted">Activity could not be loaded: {qaErrorMessage(state.error)}</p>
      ) : items.length === 0 ? (
        <EmptyState title="No QA activity yet" />
      ) : (
        <>
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {items.map((e) => (
              <ActivityItem key={e.event_id} event={e} />
            ))}
          </ol>
          <p className="mt-3 mb-0">
            <Link
              to={`/activity?category=qa${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ''}`}
            >
              View all QA activity
            </Link>
          </p>
        </>
      )}
    </section>
  );
}
