import { Link } from 'react-router';
import { ExecutionBanners } from '../../../components/orchestrator/ExecutionBanners';
import { JobStatusBadge } from '../../../components/orchestrator/OrchestratorBadges';
import { OrchestratorNav } from '../../../components/orchestrator/OrchestratorNav';
import { STATUS_GROUPS } from '../../../components/orchestrator/constants';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW, PageHeader, StatTile } from '../../../components/Platform';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { JobStatus } from '../../../types/orchestrator';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { JOB_STATUS_LABELS, providerLabel } from '../../../utils/orchestratorLabels';
import { STACKED_TABLE } from '../qa/pageKit';

const PAGE_SIZE = 25;

export default function OrchestratorDashboard() {
  useDocumentTitle('Orchestrator');
  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="Orchestrator"
        description="Jobs that run agents on your own hosts. Every job is reviewed and approved before a host can claim it; a finished job never verifies its task."
        actions={
          <Link to="/orchestrator/jobs/new" className="btn btn-primary">
            New job
          </Link>
        }
      />
      <OrchestratorNav />
      <ExecutionBanners />
      <StatusCounts />
      <JobsTable />
    </div>
  );
}

function StatusCounts() {
  const api = useApi();
  const state = useAutoRefresh((signal) => api.orchestrator.getJobsOverview(signal), 'jobs-overview', 30_000);
  if (state.loading) return <Loading label="Loading job counts…" />;
  if (!state.data) return <ErrorState message={errorMessage(state.error)} />;
  const counts = state.data.counts;
  return (
    <section
      aria-label="Jobs by status"
      className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(140px,1fr))] gap-[0.9rem]"
    >
      {STATUS_GROUPS.map((g) => {
        const value = g.statuses.reduce((sum, s) => sum + (counts[s] ?? 0), 0);
        return (
          <StatTile
            key={g.id}
            label={g.label}
            value={value}
            tone={value && g.tone ? g.tone : undefined}
            to={`/orchestrator?status=${g.statuses.join(',')}`}
          />
        );
      })}
    </section>
  );
}

function statusOptions(current: string) {
  const opts = STATUS_GROUPS.map((g) => ({ value: g.statuses.join(','), label: g.label }));
  const covered = new Set(STATUS_GROUPS.flatMap((g) => g.statuses));
  for (const [value, label] of Object.entries(JOB_STATUS_LABELS)) {
    if (!covered.has(value as JobStatus)) opts.push({ value, label });
  }
  if (current && !opts.some((o) => o.value === current)) {
    opts.push({
      value: current,
      label: current
        .split(',')
        .map((s) => JOB_STATUS_LABELS[s as JobStatus] ?? s)
        .join(', '),
    });
  }
  return opts;
}

function JobsTable() {
  const api = useApi();
  const options = useOrchestratorOptions({ hosts: true, profiles: true });
  const [f, setF] = useQueryParams(['status', 'project', 'host', 'agent'] as const);
  const filterKey = JSON.stringify(f);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.orchestrator.listJobs(
        {
          status: f.status || undefined,
          project_id: f.project || undefined,
          host_id: f.host || undefined,
          agent_profile_id: f.agent || undefined,
          limit: PAGE_SIZE,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
    30_000,
  );
  const { data, error, loading } = state;
  const filtered = !!(f.status || f.project || f.host || f.agent);
  const projectName = (id: string) => options.projects.find((p) => p.project_id === id)?.name ?? id;
  const hostName = (id: string | null | undefined) =>
    id ? (options.hosts.find((h) => h.host_id === id)?.display_name ?? id) : null;
  const profileName = (id: string) => options.profiles.find((p) => p.agent_profile_id === id)?.name ?? id;

  return (
    <section className="card" aria-labelledby="jobs-heading">
      <h2 id="jobs-heading">Jobs</h2>
      <div className={FILTER_ROW} role="search">
        <select
          aria-label="Filter by status"
          value={f.status}
          onChange={(e) => setF({ status: e.target.value })}
        >
          <option value="">All statuses</option>
          {statusOptions(f.status).map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by project"
          value={f.project}
          onChange={(e) => setF({ project: e.target.value })}
        >
          <option value="">All projects</option>
          {options.projects.map((p) => (
            <option key={p.project_id} value={p.project_id}>
              {p.name}
            </option>
          ))}
          {f.project && !options.projects.some((p) => p.project_id === f.project) && (
            <option value={f.project}>{f.project}</option>
          )}
        </select>
        <select aria-label="Filter by host" value={f.host} onChange={(e) => setF({ host: e.target.value })}>
          <option value="">All hosts</option>
          {options.hosts.map((h) => (
            <option key={h.host_id} value={h.host_id}>
              {h.display_name}
            </option>
          ))}
          {f.host && !options.hosts.some((h) => h.host_id === f.host) && (
            <option value={f.host}>{f.host}</option>
          )}
        </select>
        <select
          aria-label="Filter by agent profile"
          value={f.agent}
          onChange={(e) => setF({ agent: e.target.value })}
        >
          <option value="">All agent profiles</option>
          {options.profiles.map((p) => (
            <option key={p.agent_profile_id} value={p.agent_profile_id}>
              {p.name}
            </option>
          ))}
          {f.agent && !options.profiles.some((p) => p.agent_profile_id === f.agent) && (
            <option value={f.agent}>{f.agent}</option>
          )}
        </select>
        {filtered && (
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => setF({ status: '', project: '', host: '', agent: '' })}
          >
            Clear filters
          </button>
        )}
        <RefreshBar {...state} onRefresh={state.refresh} intervalSeconds={30} />
      </div>
      {loading && <Loading label="Loading jobs…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title={filtered ? 'No jobs match these filters' : 'No jobs yet'}>
            {!filtered && <Link to="/orchestrator/jobs/new">Create the first job from a task</Link>}
          </EmptyState>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Status</th>
                    <th>Project</th>
                    <th>Agent profile</th>
                    <th>Host</th>
                    <th>Created</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((job) => (
                    <tr key={job.job_id} data-testid="job-row">
                      <td>
                        <Link
                          to={`/orchestrator/jobs/${encodeURIComponent(job.job_id)}`}
                          className="font-semibold"
                        >
                          {job.task_key ?? job.job_id}
                        </Link>
                        <div className="text-[0.8rem] text-muted">
                          {providerLabel(job.provider)} · attempt {job.attempt}
                        </div>
                      </td>
                      <td>
                        <JobStatusBadge status={job.status} />
                      </td>
                      <td className="wrap-anywhere">{projectName(job.project_id)}</td>
                      <td className="wrap-anywhere">{profileName(job.agent_profile_id)}</td>
                      <td className="wrap-anywhere">
                        {hostName(job.host_id) ?? <span className="text-muted">Not assigned</span>}
                      </td>
                      <td title={formatDateTime(job.created_at)}>{relativeTime(job.created_at)}</td>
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
              disabled={state.refreshing}
            />
          </>
        ))}
    </section>
  );
}
