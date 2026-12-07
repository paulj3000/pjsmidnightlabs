/**
 * QA tab of the project page: plans, coverage, recent runs, open defects, latest automated results and
 * release readiness, with links into the QA Manager for this project.
 */
import { Link } from 'react-router';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useApi } from '../../services/ApiContext';
import type { ProjectQaSummary } from '../../types/qa';
import { formatDateTime, relativeTime } from '../../utils/format';
import { formatPassRate, qaErrorMessage, TEST_TYPE_LABELS } from '../../utils/qaLabels';
import { qaLink } from '../../pages/app/qa/useQaProject';
import { Dash, ShortSha, StatTile } from '../Platform';
import { EmptyState, Loading, Notice } from '../States';
import { DefectStatusBadge, OutcomeBadge, PlanStatusBadge, ReadinessBadge, SeverityBadge } from './QaBadges';
import { ResultProgress } from './ResultCounts';
import type { TestType } from '../../types/qa';
import { RUN_STATUS_LABELS } from '../../utils/qaLabels';

export function ProjectQaTab({ projectId }: { projectId: string }) {
  const api = useApi();
  const state = useAutoRefresh(
    (signal) => api.qa.getProjectSummary(projectId, signal),
    `project-qa:${projectId}`,
  );
  if (state.loading) return <Loading label="Loading QA summary…" />;
  if (!state.data) {
    return (
      <section className="card">
        <Notice kind="error">QA summary could not be loaded: {qaErrorMessage(state.error)}</Notice>
      </section>
    );
  }
  return <ProjectQaContent data={state.data} projectId={projectId} />;
}

function ProjectQaContent({ data, projectId }: { data: ProjectQaSummary; projectId: string }) {
  const link = (path: string) => qaLink(path, projectId);
  const cov = data.coverage;
  return (
    <>
      <section
        className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-[0.9rem]"
        aria-label="QA summary"
      >
        <StatTile label="Test plans" value={data.plans.length} to={link('/qa/plans')} />
        <StatTile label="Test cases" value={cov.cases} to={link('/qa/cases')} />
        <StatTile label="Cases in plans" value={cov.cases_in_plans} hint={`of ${cov.cases}`} />
        <StatTile label="Linked to automation" value={cov.automated_linked} hint={`of ${cov.cases}`} />
        <StatTile
          label="Open defects"
          value={data.open_defects.length}
          to={link('/qa/defects')}
          tone={data.open_defects.length ? 'warn' : undefined}
        />
      </section>

      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-2">
        <section className="card min-w-0" aria-labelledby="pqa-plans">
          <h2 id="pqa-plans">Test plans</h2>
          {data.plans.length === 0 ? (
            <EmptyState title="No test plans">
              <Link to={link('/qa/plans')}>Create a test plan</Link>
            </EmptyState>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data.plans.map((p) => (
                <li key={p.plan_id} className="rounded-control border border-line bg-elev px-3 py-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Link
                      to={link(`/qa/plans/${encodeURIComponent(p.plan_id)}`)}
                      className="font-semibold wrap-anywhere"
                    >
                      {p.name}
                    </Link>
                    <PlanStatusBadge status={p.status} />
                  </div>
                  <div className="my-1.5">
                    <ResultProgress counts={p.progress} />
                  </div>
                  <div className="text-[0.8rem] text-muted">
                    {p.case_count} case(s) · pass rate {formatPassRate(p.progress.pass_rate)}
                    {p.progress.pass_rate === null && ' (no executions yet)'}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="pqa-coverage">
          <h2 id="pqa-coverage">Coverage by test type</h2>
          {Object.keys(cov.by_type).length === 0 ? (
            <p className="text-muted">No test cases yet.</p>
          ) : (
            <dl className="kv">
              {(Object.entries(cov.by_type) as Array<[TestType, number]>).map(([type, n]) => (
                <TypeRow key={type} label={TEST_TYPE_LABELS[type] ?? type} n={n} />
              ))}
            </dl>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="pqa-runs">
          <h2 id="pqa-runs">Recent test runs</h2>
          {data.recent_runs.length === 0 ? (
            <p className="text-muted">No test runs yet.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data.recent_runs.map((r) => (
                <li key={r.run_id} className="rounded-control border border-line bg-elev px-3 py-2">
                  <Link
                    to={link(`/qa/runs/${encodeURIComponent(r.run_id)}`)}
                    className="font-semibold wrap-anywhere"
                  >
                    {r.name || r.plan_name}
                  </Link>
                  <div className="text-[0.8rem] text-muted">
                    {RUN_STATUS_LABELS[r.status] ?? r.status} · {r.environment} ·{' '}
                    <ShortSha sha={r.commit_sha} /> ·{' '}
                    <span title={formatDateTime(r.started_at)}>{relativeTime(r.started_at)}</span>
                  </div>
                  <div className="text-[0.8rem] text-muted">
                    {r.counts.passed} passed, {r.counts.failed} failed, {r.counts.blocked} blocked,{' '}
                    {r.counts.not_run} not run · pass rate {formatPassRate(r.counts.pass_rate)}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="pqa-defects">
          <h2 id="pqa-defects">Open defects</h2>
          {data.open_defects.length === 0 ? (
            <p className="text-muted">No open defects.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data.open_defects.map((d) => (
                <li key={d.defect_id} className="rounded-control border border-line bg-elev px-3 py-2">
                  <Link
                    to={link(`/qa/defects/${encodeURIComponent(d.defect_id)}`)}
                    className="font-semibold wrap-anywhere"
                  >
                    {d.key} {d.title}
                  </Link>
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    <SeverityBadge severity={d.severity} />
                    <DefectStatusBadge status={d.status} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="pqa-automated">
          <h2 id="pqa-automated">Latest automated results</h2>
          {data.latest_automated.length === 0 ? (
            <p className="text-muted">No automated test reports received.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data.latest_automated.map((r) => (
                <li key={r.report_id} className="rounded-control border border-line bg-elev px-3 py-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Link
                      to={link(`/qa/automated/${encodeURIComponent(r.report_id)}`)}
                      className="font-semibold wrap-anywhere"
                    >
                      {r.suite}
                    </Link>
                    <OutcomeBadge outcome={r.outcome} />
                  </div>
                  <div className="text-[0.8rem] text-muted">
                    {r.branch ?? <Dash />} · <ShortSha sha={r.commit_sha} /> · {r.totals.passed}/
                    {r.totals.total} passed · pass rate {formatPassRate(r.pass_rate)} ·{' '}
                    {relativeTime(r.received_at)}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="pqa-readiness">
          <h2 id="pqa-readiness">Release readiness</h2>
          {data.readiness.length === 0 ? (
            <p className="text-muted">
              No release candidates. <Link to={link('/qa/readiness')}>Create one</Link>.
            </p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data.readiness.map((rc) => (
                <li
                  key={rc.rc_id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-line bg-elev px-3 py-2"
                >
                  <Link
                    to={link(`/qa/readiness/${encodeURIComponent(rc.rc_id)}`)}
                    className="font-semibold wrap-anywhere"
                  >
                    {rc.name}
                    {rc.version_label && ` (${rc.version_label})`}
                  </Link>
                  <ReadinessBadge status={rc.status} />
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <p>
        <Link to={link('/qa')}>Open the QA Manager for this project →</Link>
      </p>
    </>
  );
}

function TypeRow({ label, n }: { label: string; n: number }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{n}</dd>
    </>
  );
}
