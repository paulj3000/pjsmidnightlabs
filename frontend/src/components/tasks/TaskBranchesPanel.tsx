/**
 * Git branches associated with a task (v0.5.1): the target repository and branch, base branch, worktree,
 * execution jobs and the commits/pull requests those jobs reported. Branches come from user edits, from
 * jobs (created for the task or completed on a branch) and from GitHub link detection when the user imports
 * it. Warnings are computed by the API and only advise; nothing is blocked by them.
 */
import { useId, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { BranchWarning, TaskBranchEntry } from '../../types/branches';
import type { TaskDetail } from '../../types/work';
import { Field } from '../Form';
import { ShortSha } from '../Platform';
import { Loading } from '../States';
import { TaskActionError } from './TaskError';

// eslint-disable-next-line react-refresh/only-export-components
export const BRANCH_SOURCE_LABELS: Record<string, string> = {
  user: 'Added by a user',
  job: 'From an execution job',
  github: 'Detected on GitHub',
};

export function BranchWarnings({ warnings, testId }: { warnings: BranchWarning[]; testId?: string }) {
  if (warnings.length === 0) return null;
  return (
    <ul className="m-0 mb-3 flex list-none flex-col gap-1 p-0 text-[0.88rem]" data-testid={testId}>
      {warnings.map((w, i) => (
        <li key={`${w.code}-${i}`} className={w.severity === 'info' ? 'text-muted' : 'text-warn'}>
          <span className={`badge ${w.severity === 'info' ? 'badge-neutral' : 'badge-warn'} mr-1`}>
            {w.severity === 'info' ? 'Note' : 'Warning'}
          </span>
          <span className="wrap-anywhere">{w.message}</span>
        </li>
      ))}
    </ul>
  );
}

export function TaskBranchesPanel({
  task,
  projectId,
  onReload,
}: {
  task: TaskDetail;
  projectId: string;
  onReload: () => void;
}) {
  const api = useApi();
  const id = useId();
  const view = useLoader(
    (signal) => api.work.getTaskBranches(projectId, task.task_id, signal),
    `${projectId}|${task.task_id}|${task.version}`,
  );
  const [repository, setRepository] = useState(task.repository ?? '');
  const [branch, setBranch] = useState(task.target_branch ?? '');
  const [baseBranch, setBaseBranch] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState('');

  async function run(action: () => Promise<unknown>, message: (result: unknown) => string) {
    setBusy(true);
    setError(null);
    setDone('');
    try {
      const result = await action();
      setDone(message(result));
      onReload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  function add(e: FormEvent) {
    e.preventDefault();
    if (!repository.trim() || !branch.trim()) return;
    void run(
      () =>
        api.work.addTaskBranch(projectId, task.task_id, {
          repository: repository.trim(),
          branch: branch.trim(),
          base_branch: baseBranch.trim() || undefined,
          expected_version: task.version,
        }),
      () => {
        setBranch('');
        setBaseBranch('');
        return `Branch ${branch.trim()} associated.`;
      },
    );
  }

  const data = view.data;
  const items = data?.items ?? [];

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Branches</h2>
      <p className="text-[0.88rem] text-muted">
        Branches link this task to its repository, base and development branches, worktrees, execution jobs,
        commits and pull requests. Associations never change the task’s status.
      </p>
      {view.loading && <Loading label="Loading branches…" />}
      {view.error && <p className="text-bad">Branches could not be loaded: {errorMessage(view.error)}</p>}
      {data && (
        <>
          <BranchWarnings warnings={data.warnings} testId="branch-warnings" />
          {items.length === 0 ? (
            <p className="text-muted">No branch is associated with {task.key} yet.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-3 p-0" data-testid="task-branches">
              {items.map((entry) => (
                <BranchItem
                  key={`${entry.repository}|${entry.branch}`}
                  entry={entry}
                  busy={busy}
                  onRemove={() =>
                    void run(
                      () =>
                        api.work.removeTaskBranch(projectId, task.task_id, {
                          repository: entry.repository,
                          branch: entry.branch,
                          expected_version: task.version,
                        }),
                      () => `Branch ${entry.branch} removed from the task.`,
                    )
                  }
                />
              ))}
            </ul>
          )}
        </>
      )}
      <form onSubmit={add} className="mt-3 grid grid-cols-1 gap-x-3 md:grid-cols-3" aria-label="Add a branch">
        <Field
          label="Repository"
          value={repository}
          placeholder="owner/name"
          onChange={(e) => setRepository(e.target.value)}
          required
        />
        <Field label="Branch" value={branch} onChange={(e) => setBranch(e.target.value)} required />
        <Field
          label="Base branch (optional)"
          value={baseBranch}
          onChange={(e) => setBaseBranch(e.target.value)}
        />
        <div className="flex flex-wrap gap-2 md:col-span-3">
          <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
            Add branch
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() =>
              void run(
                () => api.work.syncTaskBranchesFromGitHub(projectId, task.task_id),
                (result) => {
                  const added = (result as { added?: number }).added ?? 0;
                  return added
                    ? `Imported ${added} branch(es) detected on GitHub.`
                    : 'No new branches mention this task on GitHub.';
                },
              )
            }
          >
            Import branches detected on GitHub
          </button>
        </div>
      </form>
      <TaskActionError error={error} onReload={onReload} />
      <p role="status" aria-live="polite" className={done ? 'text-good' : 'sr-only'}>
        {done}
      </p>
    </section>
  );
}

function BranchItem({
  entry,
  busy,
  onRemove,
}: {
  entry: TaskBranchEntry;
  busy: boolean;
  onRemove: () => void;
}) {
  return (
    <li className="rounded-card border border-line p-2 text-[0.9rem]">
      <div className="flex flex-wrap items-center gap-2">
        <code className="wrap-anywhere">{entry.branch}</code>
        <span className="text-muted">in {entry.repository}</span>
        {entry.base_branch && <span className="text-muted">from {entry.base_branch}</span>}
        <span className="badge badge-neutral" title={BRANCH_SOURCE_LABELS[entry.source]}>
          {entry.source}
        </span>
        <button
          type="button"
          className="btn btn-secondary btn-sm ml-auto"
          disabled={busy}
          onClick={onRemove}
          aria-label={`Remove branch ${entry.branch}`}
        >
          Remove
        </button>
      </div>
      {entry.worktree_id && (
        <div className="text-muted">
          Worktree <code>{entry.worktree_id}</code>
        </div>
      )}
      {entry.jobs.length > 0 && (
        <div>
          Jobs:{' '}
          {entry.jobs.map((j, i) => (
            <span key={j.job_id}>
              {i > 0 && ', '}
              <Link to={`/orchestrator/jobs/${encodeURIComponent(j.job_id)}`}>{j.job_id}</Link> ({j.status}
              {j.uncommitted_files ? `, ${j.uncommitted_files} uncommitted file(s)` : ''})
            </span>
          ))}
        </div>
      )}
      {entry.commits.length > 0 && (
        <div>
          Commits:{' '}
          {entry.commits.map((c, i) => (
            <span key={`${c.sha}-${i}`}>
              {i > 0 && ' '}
              <ShortSha sha={c.sha} />
            </span>
          ))}
        </div>
      )}
      {entry.pull_requests.length > 0 && (
        <div>
          Pull requests:{' '}
          {entry.pull_requests.map((p) => `${p.repository ?? ''}#${p.number ?? ''}`).join(', ')}
        </div>
      )}
    </li>
  );
}
