import { Link, useParams } from 'react-router';
import { Pager } from '../../../components/Pager';
import { ExternalLink, ShortSha } from '../../../components/Platform';
import { OutcomeBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type { AutomatedReportDetail, AutomatedStatus } from '../../../types/qa';
import { formatDateTime, labelize } from '../../../utils/format';
import {
  AUTOMATED_STATUS_LABELS,
  AUTOMATED_STATUS_TONES,
  ENVIRONMENT_LABELS,
  formatPassRate,
} from '../../../utils/qaLabels';
import { STACKED_TABLE, useLoader } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

const PAGE_SIZE = 50;

function duration(ms?: number): string {
  if (ms === undefined || ms === null) return '—';
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export default function AutomatedReport() {
  const { reportId = '' } = useParams();
  const { projectId } = useQaProject();
  useDocumentTitle('Automated report');
  return (
    <QaPage
      title="Automated report"
      breadcrumb={<Link to={qaLink('/qa/automated', projectId)}>← Automated tests</Link>}
    >
      <ReportBody reportId={reportId} />
    </QaPage>
  );
}

function ReportBody({ reportId }: { reportId: string }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const report = useLoader(
    (signal) => api.qa.getAutomatedReport(projectId, reportId, signal),
    `${projectId}|${reportId}`,
  );
  if (report.loading) return <Loading label="Loading report…" />;
  if (report.error && !report.data) {
    const notFound = report.error instanceof ApiError && report.error.status === 404;
    return (
      <ErrorState
        title={notFound ? 'Report not found' : 'Could not load the report'}
        message={errorMessage(report.error)}
      />
    );
  }
  if (!report.data) return null;
  return (
    <div className="flex flex-col gap-4">
      <Header r={report.data} />
      <Suites r={report.data} />
      <Results r={report.data} projectId={projectId} />
    </div>
  );
}

function Header({ r }: { r: AutomatedReportDetail }) {
  const dash = <span className="text-muted">—</span>;
  return (
    <section className="card" aria-labelledby="report-heading">
      <h2 id="report-heading" className="mb-2 wrap-anywhere">
        {r.suite}
      </h2>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="text-[0.85rem] text-muted">Test outcome:</span>
        <OutcomeBadge outcome={r.outcome} />
        <span className="text-[0.85rem] text-muted">Pass rate:</span>
        <strong className="tabular-nums" data-testid="report-pass-rate">
          {formatPassRate(r.pass_rate)}
        </strong>
      </div>
      {r.totals_mismatch && (
        <Notice kind="warning">
          The totals sent with this report disagreed with its individual test results. The counts below are
          computed from the individual results.
        </Notice>
      )}
      {r.results_truncated && (
        <Notice kind="warning">
          This report contained more results than are stored; only the first results are listed. Totals still
          cover every test.
        </Notice>
      )}
      <dl className="kv">
        <dt>Totals</dt>
        <dd className="tabular-nums">
          {r.totals.total} tests · {r.totals.passed} passed · {r.totals.failed} failed · {r.totals.errors}{' '}
          errors · {r.totals.skipped} skipped
        </dd>
        <dt>Repository</dt>
        <dd className="wrap-anywhere">{r.repository || dash}</dd>
        <dt>Branch</dt>
        <dd className="wrap-anywhere">{r.branch || dash}</dd>
        <dt>Commit</dt>
        <dd>
          <ShortSha sha={r.commit_sha} />
        </dd>
        <dt>Build</dt>
        <dd className="wrap-anywhere">
          {r.build_url && /^https:\/\//i.test(r.build_url) ? (
            <ExternalLink href={r.build_url}>{r.build_id || 'Open build'}</ExternalLink>
          ) : (
            r.build_id || dash
          )}
        </dd>
        <dt>CI workflow conclusion</dt>
        <dd>
          {r.workflow_conclusion ? labelize(r.workflow_conclusion) : dash}{' '}
          <span className="text-[0.8rem] text-muted">(reported by CI; not used as test results)</span>
          {r.workflow_run_url && (
            <>
              {' '}
              <ExternalLink href={r.workflow_run_url}>Workflow run</ExternalLink>
            </>
          )}
        </dd>
        <dt>Environment</dt>
        <dd>{r.environment ? ENVIRONMENT_LABELS[r.environment] : dash}</dd>
        <dt>Framework</dt>
        <dd className="wrap-anywhere">
          {r.framework || dash} <span className="text-muted">({r.source_format.toUpperCase()})</span>
        </dd>
        <dt>Duration</dt>
        <dd>{duration(r.duration_ms)}</dd>
        <dt>Received</dt>
        <dd>{formatDateTime(r.received_at)}</dd>
      </dl>
      {r.artifacts.length > 0 && (
        <div className="mt-3">
          <h3 className="mb-1 text-[0.95rem]">Artifacts</h3>
          <ul className="m-0 pl-5">
            {r.artifacts.map((a, i) => (
              <li key={i} className="wrap-anywhere">
                <ExternalLink href={a.url}>{a.name}</ExternalLink>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function Suites({ r }: { r: AutomatedReportDetail }) {
  if (r.suites.length === 0) return null;
  return (
    <section className="card" aria-labelledby="suites-heading">
      <h3 id="suites-heading">Suites</h3>
      <div className="overflow-x-auto">
        <table className={STACKED_TABLE}>
          <thead>
            <tr>
              <th>Suite</th>
              <th>Total</th>
              <th>Passed</th>
              <th>Failed</th>
              <th>Errors</th>
              <th>Skipped</th>
              <th>Duration</th>
            </tr>
          </thead>
          <tbody>
            {r.suites.map((s) => (
              <tr key={s.index}>
                <td className="wrap-anywhere">{s.name}</td>
                <td className="tabular-nums">{s.totals.total}</td>
                <td className="tabular-nums">{s.totals.passed}</td>
                <td className="tabular-nums">{s.totals.failed}</td>
                <td className="tabular-nums">{s.totals.errors}</td>
                <td className="tabular-nums">{s.totals.skipped}</td>
                <td>{duration(s.duration_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Results({ r, projectId }: { r: AutomatedReportDetail; projectId: string }) {
  const api = useApi();
  const [f, setF] = useQueryParams(['status'] as const);
  const filterKey = JSON.stringify([projectId, r.report_id, f.status]);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.qa.listAutomatedResults(
        projectId,
        r.report_id,
        { status: f.status || undefined, limit: PAGE_SIZE, cursor: pager.cursor },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  return (
    <section className="card" aria-labelledby="results-heading">
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <h3 id="results-heading" className="m-0">
          Test results
        </h3>
        <select
          aria-label="Filter by result status"
          value={f.status}
          onChange={(e) => setF({ status: e.target.value })}
        >
          <option value="">All results</option>
          {Object.entries(AUTOMATED_STATUS_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </div>
      {loading && <Loading label="Loading results…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title="No results match" />
        ) : (
          <>
            <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Test results">
              {data.data.items.map((t) => (
                <li
                  key={t.index}
                  className="rounded-control border border-line p-2"
                  data-testid="result-item"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={t.status} />
                    <span className="font-semibold wrap-anywhere">{t.name}</span>
                    <span className="text-[0.8rem] text-muted">{duration(t.duration_ms)}</span>
                  </div>
                  <div className="text-[0.8rem] text-muted wrap-anywhere">
                    {[t.suite, t.classname, t.file].filter(Boolean).join(' · ')}
                  </div>
                  {t.message && (
                    <pre className="mt-1 max-h-64 overflow-auto rounded-control bg-hover p-2 text-[0.8rem] whitespace-pre-wrap wrap-anywhere">
                      {t.message}
                    </pre>
                  )}
                </li>
              ))}
            </ul>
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

function StatusBadge({ status }: { status: AutomatedStatus }) {
  return (
    <span className={`badge badge-${AUTOMATED_STATUS_TONES[status] ?? 'neutral'}`}>
      {AUTOMATED_STATUS_LABELS[status] ?? status}
    </span>
  );
}
