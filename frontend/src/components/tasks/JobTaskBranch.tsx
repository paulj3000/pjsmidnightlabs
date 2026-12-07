/**
 * Orchestrator job detail ↔ task branch (v0.5.1): shows which of the task's associated branches this job
 * works on, and the branch warnings that concern the job (another active job on the same worktree, a
 * branch that differs from the approved execution configuration, uncommitted changes left behind…).
 */
import { Link } from 'react-router';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import { BranchWarnings } from './TaskBranchesPanel';

export interface JobBranchRef {
  job_id: string;
  project_id: string;
  task_id: string;
  repository?: string | null;
  base_branch?: string | null;
  target_branch?: string | null;
  status: string;
}

export function JobTaskBranch({ job }: { job: JobBranchRef }) {
  const api = useApi();
  const view = useLoader(
    (signal) => api.work.getTaskBranches(job.project_id, job.task_id, signal),
    `job-branches:${job.project_id}:${job.task_id}:${job.status}`,
  );
  const data = view.data;
  const repo = (job.repository ?? '').toLowerCase();
  const entry = data?.items.find(
    (e) =>
      e.job_ids.includes(job.job_id) ||
      (e.repository.toLowerCase() === repo && e.branch === job.target_branch),
  );
  const warnings = (data?.warnings ?? []).filter((w) => w.job_ids.includes(job.job_id));
  const taskHref = `/tasks/${encodeURIComponent(job.task_id)}?project=${encodeURIComponent(job.project_id)}`;
  return (
    <section className="card" aria-labelledby="job-task-branch" data-testid="job-task-branch">
      <h2 id="job-task-branch">Task branch</h2>
      {view.error && !data && (
        <p className="text-muted">Task branch associations are unavailable right now.</p>
      )}
      {data && (
        <>
          <BranchWarnings warnings={warnings} testId="job-branch-warnings" />
          {entry ? (
            <p className="m-0 text-[0.9rem]">
              This job works on <code className="wrap-anywhere">{entry.branch}</code> in {entry.repository}
              {entry.base_branch ? ` (from ${entry.base_branch})` : ''}, associated with{' '}
              <Link to={taskHref}>{data.key}</Link>
              {entry.worktree_id ? (
                <>
                  {' '}
                  · worktree <code>{entry.worktree_id}</code>
                </>
              ) : null}
              .
            </p>
          ) : (
            <p className="m-0 text-[0.9rem] text-muted">
              {job.target_branch
                ? `The job's target branch ${job.target_branch} is not associated with ${data.key}.`
                : `The job has no target branch; ${data.key} has ${data.items.length} associated branch(es).`}{' '}
              <Link to={taskHref}>Manage the task’s branches</Link>
            </p>
          )}
        </>
      )}
    </section>
  );
}
