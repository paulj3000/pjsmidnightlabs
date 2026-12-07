/**
 * Project command center (GET /v1/projects/{id}/command-center): one bounded summary of requirements,
 * tasks, agents, hosts, jobs, repositories, QA, milestones, readiness, activity and attention items.
 * Every value is rendered as text.
 */
import { Link } from 'react-router';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { CommandCenter as CommandCenterData } from '../../types/orchestrator';
import { formatDateTime, labelize } from '../../utils/format';
import { providerLabel, roleLabel } from '../../utils/orchestratorLabels';
import { StatTile } from '../Platform';
import { RefreshBar } from '../RefreshBar';
import { EmptyState, Loading, Notice } from '../States';
import { HostStatusBadge, JobStatusBadge } from './OrchestratorBadges';
import { withProject } from './constants';

const str = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v : null);

/** A short text label for a loosely-typed record (milestone, task, activity item). */
function recordLabel(item: Record<string, unknown>): string {
  return (
    str(item.title) ??
    str(item.name) ??
    str(item.message) ??
    str(item.summary) ??
    str(item.key) ??
    str(item.type) ??
    'Item'
  );
}

/** In-app links only (a leading single slash). */
const appPath = (link: string | null | undefined) => (link && /^\/(?!\/)/.test(link) ? link : null);

export function CommandCenter({ projectId }: { projectId: string }) {
  const api = useApi();
  const state = useAutoRefresh(
    (signal) => api.orchestrator.getCommandCenter(projectId, signal),
    `command-center:${projectId}`,
  );
  if (state.loading) return <Loading label="Loading command center…" />;
  if (!state.data) {
    return (
      <section className="card">
        <Notice kind="error">The command center could not be loaded: {errorMessage(state.error)}</Notice>
      </section>
    );
  }
  return (
    <div data-testid="command-center">
      <div className="mb-3 flex justify-end">
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      <CommandCenterContent data={state.data} projectId={projectId} />
    </div>
  );
}

function CommandCenterContent({ data, projectId }: { data: CommandCenterData; projectId: string }) {
  const link = (path: string) => withProject(path, projectId);
  return (
    <>
      <section className="card" aria-labelledby="cc-attention">
        <h2 id="cc-attention">Needs attention</h2>
        {data.attention.length === 0 ? (
          <p className="text-muted">Nothing needs attention.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {data.attention.map((a, i) => {
              const href = appPath(a.link);
              return (
                <li
                  key={i}
                  data-testid="attention-item"
                  className={`rounded-control border border-line px-3 py-2`}
                >
                  <span className="mr-2 badge badge-neutral">{labelize(a.severity)}</span>
                  <span className="wrap-anywhere">{a.message}</span>
                  {href && (
                    <>
                      {' '}
                      <Link to={href}>Open</Link>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section
        className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-[0.9rem]"
        aria-label="Command center summary"
      >
        <StatTile
          label="Requirements verified"
          value={`${data.requirements.verified}/${data.requirements.total}`}
          to={link('/requirements')}
        />
        <StatTile label="Backlog tasks" value={data.tasks.backlog} to={link('/tasks/list')} />
        <StatTile label="Active tasks" value={data.tasks.active} to={link('/tasks/board')} />
        <StatTile
          label="Blocked tasks"
          value={data.tasks.blocked}
          tone={data.tasks.blocked ? 'warn' : undefined}
        />
        <StatTile label="Ready for QA" value={data.tasks.ready_for_qa} />
        <StatTile
          label="Active jobs"
          value={data.jobs.length}
          to={`/orchestrator?project=${encodeURIComponent(projectId)}`}
        />
        <StatTile
          label="Open defects"
          value={data.qa.open_defects}
          to={link('/qa/defects')}
          tone={data.qa.open_defects ? 'warn' : undefined}
        />
        <StatTile
          label="QA pass rate"
          value={data.qa.pass_rate == null ? '—' : `${Math.round(data.qa.pass_rate * 100)}%`}
          to={link('/qa')}
        />
      </section>

      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-2">
        <section className="card min-w-0" aria-labelledby="cc-jobs">
          <h2 id="cc-jobs">Active jobs</h2>
          {data.jobs.length === 0 ? (
            <p className="text-muted">No active jobs.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {data.jobs.map((j) => (
                <li key={j.job_id} data-testid="cc-job" className="flex flex-wrap items-center gap-2">
                  <Link to={`/orchestrator/jobs/${encodeURIComponent(j.job_id)}`}>
                    {j.task_key ?? j.job_id}
                  </Link>
                  <JobStatusBadge status={j.status} />
                  <span className="text-[0.85rem] text-muted">{providerLabel(j.provider)}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="cc-agents">
          <h2 id="cc-agents">Agents and hosts</h2>
          {data.agents.length === 0 && data.hosts.length === 0 ? (
            <p className="text-muted">No agent profiles or hosts are assigned to this project.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {data.agents.map((a) => (
                <li key={a.agent_profile_id}>
                  <Link to={`/agents/profiles/${encodeURIComponent(a.agent_profile_id)}`}>{a.name}</Link>{' '}
                  <span className="text-[0.85rem] text-muted">
                    {roleLabel(a.role)} · {providerLabel(a.provider)}
                    {a.enabled ? '' : ' · disabled'}
                  </span>
                </li>
              ))}
              {data.hosts.map((h) => (
                <li key={h.host_id} className="flex flex-wrap items-center gap-2">
                  <Link to={`/infrastructure/hosts/${encodeURIComponent(h.host_id)}`}>{h.display_name}</Link>
                  <HostStatusBadge status={h.status} />
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="cc-repos">
          <h2 id="cc-repos">Repositories</h2>
          {data.repositories.length === 0 ? (
            <p className="text-muted">No linked repositories.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {data.repositories.map((r) => (
                <li key={r.repository}>
                  <span className="font-semibold wrap-anywhere">{r.repository}</span>{' '}
                  <span className="text-[0.85rem] text-muted">
                    {r.branches} branch(es), {r.open_pull_requests} open pull request(s)
                    {r.latest_build ? `, latest build ${r.latest_build}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="cc-quality">
          <h2 id="cc-quality">Quality and release</h2>
          <p className="m-0">
            {data.qa.regression_recommendations} regression recommendation(s).{' '}
            <Link to={link('/qa/regression')}>Regression</Link>
          </p>
          <p className="m-0">
            Release readiness:{' '}
            {data.readiness ? (
              <Link to={link(`/qa/readiness/${encodeURIComponent(data.readiness.release_candidate_id)}`)}>
                {labelize(data.readiness.status)}
              </Link>
            ) : (
              <span className="text-muted">no release candidate</span>
            )}
          </p>
          <h3 className="mt-3 text-[0.95rem]">Milestones</h3>
          {data.milestones.length === 0 ? (
            <p className="text-muted">No milestones.</p>
          ) : (
            <ul className="m-0 pl-5">
              {data.milestones.map((m, i) => (
                <li key={i} className="wrap-anywhere">
                  {recordLabel(m)}
                  {str(m.status) ? <span className="text-muted"> ({labelize(String(m.status))})</span> : null}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="cc-tasks">
          <h2 id="cc-tasks">Tasks in progress</h2>
          {data.tasks.items.length === 0 ? (
            <p className="text-muted">No tasks in progress.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {data.tasks.items.map((t, i) => {
                const id = str(t.task_id);
                return (
                  <li key={id ?? i} className="wrap-anywhere">
                    {id ? (
                      <Link to={link(`/tasks/${encodeURIComponent(id)}`)}>
                        {str(t.key) ? `${String(t.key)} — ` : ''}
                        {recordLabel(t)}
                      </Link>
                    ) : (
                      recordLabel(t)
                    )}
                    {str(t.status) ? (
                      <span className="text-muted"> ({labelize(String(t.status))})</span>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="card min-w-0" aria-labelledby="cc-activity">
          <h2 id="cc-activity">Recent activity</h2>
          {data.activity.length === 0 ? (
            <EmptyState title="No recent activity" />
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.9rem]">
              {data.activity.map((a, i) => (
                <li key={i} className="wrap-anywhere">
                  {str(a.at) || str(a.occurred_at) ? (
                    <span className="text-muted">{formatDateTime(String(a.at ?? a.occurred_at))} — </span>
                  ) : null}
                  {recordLabel(a)}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </>
  );
}
