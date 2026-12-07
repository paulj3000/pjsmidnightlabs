import { Link } from 'react-router';
import { CopyButton } from '../../../components/CopyButton';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW, ShortSha } from '../../../components/Platform';
import { OutcomeBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { config } from '../../../config';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { AutomatedSummaryEntry } from '../../../types/qa';
import { formatDateTime, labelize, relativeTime } from '../../../utils/format';
import { ENVIRONMENT_LABELS, OUTCOME_LABELS, formatPassRate } from '../../../utils/qaLabels';
import { STACKED_TABLE } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

const PAGE_SIZE = 25;

export default function Automated() {
  useDocumentTitle('Automated tests');
  return (
    <QaPage
      title="Automated tests"
      description="Test reports submitted from CI. Outcomes come from the individual test results."
    >
      <div className="flex flex-col gap-4">
        <WorkflowCallout />
        <Summary />
        <Reports />
      </div>
    </QaPage>
  );
}

function WorkflowCallout() {
  // Without a configured API (tests, misconfigured builds) show the path, as before v0.5.2.
  const endpoint = config.services.qaReportUrl || '/v1/qa/reports';
  return (
    <section className="card" aria-labelledby="ci-heading">
      <h2 id="ci-heading" className="text-[1.05rem]">
        How outcomes are computed
      </h2>
      <div className="notice notice-warning" role="note">
        A green CI workflow is not the same as passing tests: outcome is computed from the individual test
        results; the workflow conclusion is shown separately.
      </div>
      <p className="mt-3 mb-1 text-[0.88rem]">
        Send JSON or JUnit reports with a project API key (<code>X-API-Key</code>) to:
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <code className="wrap-anywhere" data-testid="ingestion-endpoint">
          POST {endpoint}
        </code>
        <CopyButton text={endpoint} label="Copy endpoint" />
      </div>
      <p className="mt-2 mb-0 text-[0.88rem]">
        <Link to="/docs/qa-automated">Read the automated reporting guide</Link>
      </p>
    </section>
  );
}

function Trend({ entry }: { entry: AutomatedSummaryEntry }) {
  const points = [...entry.trend].reverse(); // oldest first, left to right
  if (points.length === 0) return <span className="text-muted">—</span>;
  return (
    <div>
      <div className="flex h-6 items-end gap-0.5" aria-hidden="true">
        {points.map((p) => (
          <span
            key={p.report_id}
            title={`${OUTCOME_LABELS[p.outcome]} · ${formatPassRate(p.pass_rate)} · ${formatDateTime(p.received_at)}`}
            className={`w-1.5 rounded-sm ${
              p.outcome === 'passed' ? 'bg-good' : p.outcome === 'failed' ? 'bg-bad' : 'bg-line-strong'
            }`}
            style={{ height: `${p.pass_rate === null ? 20 : Math.max(10, p.pass_rate)}%` }}
          />
        ))}
      </div>
      <ul className="sr-only" aria-label={`Recent outcomes of ${entry.suite}, newest first`}>
        {entry.trend.map((p) => (
          <li key={p.report_id}>
            {OUTCOME_LABELS[p.outcome]}, pass rate {formatPassRate(p.pass_rate)},{' '}
            {formatDateTime(p.received_at)}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Summary() {
  const api = useApi();
  const { projectId } = useQaProject();
  const [f] = useQueryParams(['branch'] as const);
  const state = useAutoRefresh(
    (signal) => api.qa.getAutomatedSummary(projectId, { branch: f.branch || undefined }, signal),
    `summary|${projectId}|${f.branch}`,
  );
  const { data, error, loading } = state;
  return (
    <section className="card" aria-labelledby="summary-heading">
      <h2 id="summary-heading">Latest by suite</h2>
      {loading && <Loading label="Loading summary…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.length === 0 ? (
          <EmptyState title="No automated reports yet">
            Submit a report from CI to see suite outcomes here.
          </EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className={STACKED_TABLE}>
              <thead>
                <tr>
                  <th>Suite</th>
                  <th>Branch</th>
                  <th>Test outcome</th>
                  <th>Pass rate</th>
                  <th>Workflow conclusion</th>
                  <th>Trend</th>
                </tr>
              </thead>
              <tbody>
                {data.map((e) => (
                  <tr key={`${e.suite}|${e.branch ?? ''}`} data-testid="suite-row">
                    <td>
                      <Link
                        to={qaLink(`/qa/automated/${e.latest.report_id}`, projectId)}
                        className="font-semibold wrap-anywhere"
                      >
                        {e.suite}
                      </Link>
                      <div className="text-[0.8rem] text-muted">
                        <ShortSha sha={e.latest.commit_sha} /> · {relativeTime(e.latest.received_at)}
                      </div>
                    </td>
                    <td className="wrap-anywhere">{e.branch || <span className="text-muted">—</span>}</td>
                    <td>
                      <OutcomeBadge outcome={e.latest.outcome} />
                    </td>
                    <td className="tabular-nums" data-testid="suite-pass-rate">
                      {formatPassRate(e.latest.pass_rate)}
                    </td>
                    <td>
                      <span className="text-[0.85rem]">
                        {e.latest.workflow_conclusion ? labelize(e.latest.workflow_conclusion) : '—'}
                      </span>
                    </td>
                    <td>
                      <Trend entry={e} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </section>
  );
}

function Reports() {
  const api = useApi();
  const { projectId } = useQaProject();
  const [f, setF] = useQueryParams(['suite', 'branch', 'commit_sha', 'environment', 'outcome'] as const);
  const filterKey = JSON.stringify([projectId, f]);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.qa.listAutomatedReports(
        projectId,
        {
          suite: f.suite.trim() || undefined,
          branch: f.branch.trim() || undefined,
          commit_sha: f.commit_sha.trim() || undefined,
          environment: f.environment || undefined,
          outcome: f.outcome || undefined,
          limit: PAGE_SIZE,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  return (
    <section className="card" aria-labelledby="reports-heading">
      <h2 id="reports-heading">Reports</h2>
      <div className={FILTER_ROW} role="search">
        <input
          aria-label="Filter by suite"
          placeholder="Suite…"
          value={f.suite}
          onChange={(e) => setF({ suite: e.target.value })}
        />
        <input
          aria-label="Filter by branch"
          placeholder="Branch…"
          value={f.branch}
          onChange={(e) => setF({ branch: e.target.value })}
        />
        <input
          aria-label="Filter by commit SHA"
          placeholder="Commit SHA…"
          value={f.commit_sha}
          onChange={(e) => setF({ commit_sha: e.target.value })}
        />
        <select
          aria-label="Filter by environment"
          value={f.environment}
          onChange={(e) => setF({ environment: e.target.value })}
        >
          <option value="">Any environment</option>
          {Object.entries(ENVIRONMENT_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by outcome"
          value={f.outcome}
          onChange={(e) => setF({ outcome: e.target.value })}
        >
          <option value="">Any outcome</option>
          {Object.entries(OUTCOME_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      {loading && <Loading label="Loading reports…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title="No reports match" />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Suite</th>
                    <th>Commit</th>
                    <th>Test outcome</th>
                    <th>Tests</th>
                    <th>Pass rate</th>
                    <th>Workflow conclusion</th>
                    <th>Received</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((r) => (
                    <tr key={r.report_id} data-testid="report-row">
                      <td>
                        <Link
                          to={qaLink(`/qa/automated/${r.report_id}`, projectId)}
                          className="font-semibold wrap-anywhere"
                        >
                          {r.suite}
                        </Link>
                        {r.branch && <div className="text-[0.8rem] text-muted wrap-anywhere">{r.branch}</div>}
                      </td>
                      <td>
                        <ShortSha sha={r.commit_sha} />
                      </td>
                      <td>
                        <OutcomeBadge outcome={r.outcome} />
                      </td>
                      <td className="text-[0.85rem] tabular-nums">
                        {r.totals.passed}/{r.totals.total} passed
                        {r.totals.failed + r.totals.errors > 0 &&
                          `, ${r.totals.failed + r.totals.errors} failed`}
                      </td>
                      <td className="tabular-nums">{formatPassRate(r.pass_rate)}</td>
                      <td className="text-[0.85rem]">
                        {r.workflow_conclusion ? labelize(r.workflow_conclusion) : '—'}
                      </td>
                      <td title={formatDateTime(r.received_at)}>{relativeTime(r.received_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager
              page={pager.page}
              hasNext={!!data.pagination?.next_cursor}
              onPrev={pager.prev}
              onNext={() => pager.next(data.pagination?.next_cursor)}
            />
          </>
        ))}
    </section>
  );
}
