/**
 * Branch → task associations of a project (v0.5.1), with the jobs on each branch and the computed branch
 * warnings. Used by the project's Branches tab (GitHub view) and, in summary form, by the project overview.
 * Failures are shown quietly so the surrounding GitHub data stays usable.
 */
import { useId } from 'react';
import { Link } from 'react-router';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import type { BranchWarningCode, ProjectBranchesView } from '../../types/branches';
import { taskLink } from '../../utils/taskLabels';
import { BranchWarnings } from './TaskBranchesPanel';

// eslint-disable-next-line react-refresh/only-export-components
export const BRANCH_WARNING_LABELS: Record<BranchWarningCode, string> = {
  branch_multiple_agents: 'Several agents on one branch',
  worktree_multiple_active_jobs: 'Several active jobs on one worktree',
  development_task_without_branch: 'Tasks in development without a branch',
  job_uncommitted_changes: 'Completed jobs with uncommitted changes',
  branch_conflicts_with_execution: 'Task branch differs from an approved job',
};

/** `repository|branch` (repository lower-cased) → tasks, for annotating GitHub branch tables. */
// eslint-disable-next-line react-refresh/only-export-components
export function branchTaskIndex(view: ProjectBranchesView | undefined) {
  const out = new Map<string, ProjectBranchesView['items'][number]>();
  for (const row of view?.items ?? []) out.set(`${row.repository.toLowerCase()}|${row.branch}`, row);
  return out;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useProjectBranches(projectId: string) {
  const api = useApi();
  return useLoader((signal) => api.work.getProjectBranches(projectId, signal), `branches|${projectId}`);
}

export function ProjectBranchesPanel({ projectId }: { projectId: string }) {
  const id = useId();
  const state = useProjectBranches(projectId);
  const data = state.data;
  return (
    <section className="card" aria-labelledby={`${id}-h`} data-testid="project-task-branches">
      <h2 id={`${id}-h`}>Task branches</h2>
      {state.loading && <p className="text-muted">Loading task branches…</p>}
      {state.error && !data && (
        <p className="text-muted">Task branch associations are unavailable right now.</p>
      )}
      {data && (
        <>
          <BranchWarnings warnings={data.warnings} testId="project-branch-warnings" />
          {data.items.length === 0 ? (
            <p className="text-muted">No task in this project has an associated branch yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="table">
                <thead>
                  <tr>
                    <th>Branch</th>
                    <th>Repository</th>
                    <th>Tasks</th>
                    <th>Jobs</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((row) => (
                    <tr key={`${row.repository}|${row.branch}`}>
                      <td>
                        <code className="wrap-anywhere">{row.branch}</code>
                        {row.base_branches.length > 0 && (
                          <div className="text-[0.8rem] text-muted">from {row.base_branches.join(', ')}</div>
                        )}
                        {row.warnings.length > 0 && (
                          <span
                            className="badge badge-warn"
                            title={row.warnings.map((w) => w.message).join(' ')}
                          >
                            {row.warnings.length} warning(s)
                          </span>
                        )}
                      </td>
                      <td>{row.repository}</td>
                      <td>
                        {row.tasks.map((t, i) => (
                          <span key={t.task_id}>
                            {i > 0 && ', '}
                            <Link to={taskLink(`/tasks/${encodeURIComponent(t.task_id)}`, projectId)}>
                              {t.key}
                            </Link>{' '}
                            <span className="text-muted">({t.status.replace(/_/g, ' ')})</span>
                          </span>
                        ))}
                      </td>
                      <td>
                        {row.jobs.length === 0 ? (
                          <span className="text-muted">—</span>
                        ) : (
                          row.jobs.map((j, i) => (
                            <span key={j.job_id}>
                              {i > 0 && ', '}
                              <Link to={`/orchestrator/jobs/${encodeURIComponent(j.job_id)}`}>
                                {j.status}
                              </Link>
                            </span>
                          ))
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}

/** Compact branch summary for the project overview: counts per warning type and a link to the details. */
export function ProjectBranchSummary({
  projectId,
  branchesHref,
}: {
  projectId: string;
  branchesHref: string;
}) {
  const id = useId();
  const state = useProjectBranches(projectId);
  const data = state.data;
  if (!data) return null;
  const counts = Object.entries(data.warning_counts) as Array<[BranchWarningCode, number]>;
  return (
    <section className="card" aria-labelledby={`${id}-h`} data-testid="project-branch-summary">
      <h2 id={`${id}-h`}>Task branches</h2>
      <p>
        {data.tasks_with_branches} task(s) have associated branches across {data.items.length} branch(es).{' '}
        <Link to={branchesHref}>View branches</Link>
      </p>
      {counts.length === 0 ? (
        <p className="text-muted">No branch warnings.</p>
      ) : (
        <ul className="text-[0.9rem]">
          {counts.map(([code, n]) => (
            <li key={code} className="text-warn">
              {BRANCH_WARNING_LABELS[code] ?? code}: {n}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
