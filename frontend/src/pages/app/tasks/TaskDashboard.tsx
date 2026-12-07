import { Link, useSearchParams } from 'react-router';
import { StatTile } from '../../../components/Platform';
import { RefreshBar } from '../../../components/RefreshBar';
import { ErrorState, Loading } from '../../../components/States';
import { MilestoneStatusBadge, Percent } from '../../../components/tasks/TaskBadges';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { WorkOverview } from '../../../types/work';
import { OPEN_STATUSES, percentText, taskLink, taskListLink } from '../../../utils/taskLabels';
import { useQaProject } from '../qa/useQaProject';

export default function TaskDashboard() {
  useDocumentTitle('Tasks');
  const [params, setParams] = useSearchParams();
  const all = params.get('scope') === 'all';
  const setScope = (value: 'project' | 'all') =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value === 'all') next.set('scope', 'all');
        else next.delete('scope');
        return next;
      },
      { replace: true },
    );
  return (
    <TaskPage
      title="Tasks"
      description="Development work across its lifecycle. Every number links to the tasks behind it."
      actions={
        <fieldset className="flex items-center gap-3 text-[0.88rem]">
          <legend className="sr-only">Dashboard scope</legend>
          <label className="flex items-center gap-1">
            <input type="radio" name="scope" checked={!all} onChange={() => setScope('project')} />
            This project
          </label>
          <label className="flex items-center gap-1">
            <input type="radio" name="scope" checked={all} onChange={() => setScope('all')} />
            All projects
          </label>
        </fieldset>
      }
    >
      <Overview all={all} />
    </TaskPage>
  );
}

function Overview({ all }: { all: boolean }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const state = useAutoRefresh<WorkOverview>(
    (signal) => (all ? api.work.getAccountOverview(signal) : api.work.getOverview(projectId, signal)),
    all ? 'all' : projectId,
  );
  const { data, error, loading } = state;
  if (loading) return <Loading label="Loading task overview…" />;
  if (error && !data)
    return <ErrorState title="Could not load the task overview" message={errorMessage(error)} />;
  if (!data) return null;

  const scope = all ? null : projectId;
  const list = (filters: Parameters<typeof taskListLink>[1]) => taskListLink(scope, filters);
  const coverage = data.requirements.coverage_percent;

  return (
    <>
      <div className="mb-3">
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      <section aria-labelledby="task-counts-heading">
        <h2 id="task-counts-heading" className="sr-only">
          Task counts
        </h2>
        <div className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-[0.9rem]">
          <StatTile label="Open tasks" value={data.open} to={list({ status: OPEN_STATUSES.join(',') })} />
          <StatTile
            label="Ready for development"
            value={data.ready_for_development}
            to={list({ status: 'ready_for_development' })}
          />
          <StatTile label="Assigned" value={data.assigned} to={list({ status: 'assigned' })} />
          <StatTile
            label="In development"
            value={data.in_development}
            to={list({ status: 'in_development' })}
          />
          {/* The account-wide list filters by status only, so "blocked" uses the status there. */}
          <StatTile
            label="Blocked"
            value={data.blocked}
            tone={data.blocked ? 'warn' : undefined}
            to={all ? list({ status: 'blocked' }) : list({ blocked: 'true' })}
          />
          <StatTile
            label="Awaiting code review"
            value={data.code_review}
            to={list({ status: 'code_review' })}
          />
          <StatTile label="Awaiting QA" value={data.ready_for_qa} to={list({ status: 'ready_for_qa' })} />
          <StatTile
            label="QA failed"
            value={data.qa_failed}
            tone={data.qa_failed ? 'bad' : undefined}
            to={list({ status: 'qa_failed' })}
          />
          <StatTile label="Verified" value={data.verified} to={list({ status: 'verified' })} />
          <StatTile
            label="Sync failures"
            value={data.sync_failures}
            tone={data.sync_failures ? 'bad' : undefined}
            hint="External synchronization"
            to={scope ? taskLink('/integrations/conflicts', scope) : '/integrations/conflicts'}
          />
          <StatTile
            label="Requirements coverage"
            value={percentText(coverage)}
            hint={`${data.requirements.with_tasks} of ${data.requirements.total} have tasks · ${data.requirements.verified} verified`}
            to={scope ? taskLink('/requirements/traceability', scope) : '/requirements'}
          />
        </div>
      </section>

      <section className="card" aria-labelledby="milestone-progress-heading">
        <h2 id="milestone-progress-heading">Milestone progress</h2>
        {data.milestones.length === 0 ? (
          <p className="text-muted">
            No milestones yet.{' '}
            {scope && <Link to={taskLink('/tasks/milestones', scope)}>Create a milestone</Link>}
          </p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-3 p-0">
            {data.milestones.map((m) => {
              const pid = (m as { project_id?: string }).project_id ?? scope ?? '';
              return (
                <li
                  key={m.milestone_id}
                  className="rounded-control border border-line p-3"
                  data-testid="dashboard-milestone"
                >
                  <div className="mb-2 flex flex-wrap items-center gap-2">
                    <span className="text-[0.8rem] text-muted">{m.key}</span>
                    <Link
                      to={taskLink(`/tasks/milestones/${encodeURIComponent(m.milestone_id)}`, pid)}
                      className="font-semibold wrap-anywhere"
                    >
                      {m.name}
                    </Link>
                    <MilestoneStatusBadge status={m.status} />
                    {m.target_date && (
                      <span className="text-[0.85rem] text-muted">Target {m.target_date}</span>
                    )}
                  </div>
                  <div className="grid grid-cols-2 gap-4 sm:max-w-[420px]">
                    <Percent label="Development" value={m.progress.development_percent} />
                    <Percent label="Verification" value={m.progress.verification_percent} />
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </>
  );
}
