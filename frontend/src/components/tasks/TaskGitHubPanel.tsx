/**
 * GitHub activity of a task: items the user linked, and items detected (read-only) because their title,
 * branch or message mentions the task key. Detected items are only linked when the user chooses to.
 * The issue draft is a read-only fallback the user can copy or open as a new GitHub issue.
 */
import { useId, useState } from 'react';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { CommitRef, GitHubIssueDraft, RepoRef, TaskDetail } from '../../types/work';
import { CopyButton } from '../CopyButton';
import { ExternalLink, ShortSha } from '../Platform';
import { Loading } from '../States';
import { TaskActionError } from './TaskError';

export function TaskGitHubPanel({
  task,
  projectId,
  onChanged,
  onReload,
}: {
  task: TaskDetail;
  projectId: string;
  onChanged: (task: TaskDetail) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const id = useId();
  const gh = useLoader(
    (signal) => api.work.getTaskGitHub(projectId, task.task_id, signal),
    `${projectId}|${task.task_id}|${task.version}`,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function link(patch: { pull_requests?: RepoRef[]; commits?: CommitRef[] }) {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.work.updateTask(projectId, task.task_id, {
        ...patch,
        expected_version: task.version,
      });
      onChanged(updated);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const data = gh.data;
  const linkedPrs = new Set(task.pull_requests.map((p) => `${p.repository}#${p.number}`));
  const linkedCommits = new Set(task.commits.map((c) => `${c.repository}@${c.sha}`));

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>GitHub activity</h2>
      <p className="text-[0.88rem] text-muted">
        GitHub activity never verifies or completes a task. Detected items are shown for review and linked
        only when you choose to.
      </p>
      {gh.loading && <Loading label="Loading GitHub activity…" />}
      {gh.error && <p className="text-bad">GitHub activity could not be loaded: {errorMessage(gh.error)}</p>}
      {data && (
        <>
          {!data.repositories_synced && (
            <p className="text-warn">The project’s repositories have not been synchronized yet.</p>
          )}
          <h3 className="text-[1rem]">Linked</h3>
          {data.linked.pull_requests.length + data.linked.commits.length + data.linked.issues.length === 0 ? (
            <p className="text-muted">Nothing linked yet.</p>
          ) : (
            <ul className="text-[0.9rem]" data-testid="github-linked">
              {data.linked.pull_requests.map((p) => (
                <li key={`pr-${p.repository}-${p.number}`} className="wrap-anywhere">
                  Pull request{' '}
                  <ExternalLink href={p.url}>
                    {p.repository}#{p.number}
                  </ExternalLink>
                  {p.title && ` · ${p.title}`}
                  {p.merged ? ' · merged' : p.state ? ` · ${p.state}` : ''}
                </li>
              ))}
              {data.linked.commits.map((c) => (
                <li key={`c-${c.repository}-${c.sha}`} className="wrap-anywhere">
                  Commit <ShortSha sha={c.sha} /> in {c.repository}
                  {c.message && ` · ${c.message.split('\n')[0]}`}
                </li>
              ))}
              {data.linked.issues.map((i) => (
                <li key={`i-${i.repository}-${i.number}`} className="wrap-anywhere">
                  Issue{' '}
                  <ExternalLink href={i.url}>
                    {i.repository}#{i.number}
                  </ExternalLink>
                  {i.title && ` · ${i.title}`}
                  {i.state && ` · ${i.state}`}
                </li>
              ))}
            </ul>
          )}
          <h3 className="mt-3 text-[1rem]">Detected (not linked)</h3>
          {data.detected.pull_requests.length +
            data.detected.commits.length +
            data.detected.branches.length ===
          0 ? (
            <p className="text-muted">Nothing mentions {task.key} yet.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.9rem]" data-testid="github-detected">
              {data.detected.pull_requests.map((p) => {
                const key = `${p.repository}#${p.number}`;
                return (
                  <li key={`dpr-${key}`} className="flex flex-wrap items-center gap-2">
                    <span className="wrap-anywhere">
                      Pull request <ExternalLink href={p.url}>{key}</ExternalLink>
                      {p.title && ` · ${p.title}`}
                    </span>
                    {linkedPrs.has(key) ? (
                      <span className="badge badge-good">Linked</span>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={busy}
                        aria-label={`Link pull request ${key}`}
                        onClick={() =>
                          void link({
                            pull_requests: [
                              ...task.pull_requests,
                              { repository: p.repository, number: p.number },
                            ],
                          })
                        }
                      >
                        Link
                      </button>
                    )}
                  </li>
                );
              })}
              {data.detected.commits.map((c) => {
                const key = `${c.repository}@${c.sha}`;
                return (
                  <li key={`dc-${key}`} className="flex flex-wrap items-center gap-2">
                    <span className="wrap-anywhere">
                      Commit <ShortSha sha={c.sha} /> in {c.repository}
                      {c.message && ` · ${c.message.split('\n')[0]}`}
                    </span>
                    {linkedCommits.has(key) ? (
                      <span className="badge badge-good">Linked</span>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={busy}
                        aria-label={`Link commit ${c.sha.slice(0, 7)}`}
                        onClick={() =>
                          void link({ commits: [...task.commits, { repository: c.repository, sha: c.sha }] })
                        }
                      >
                        Link
                      </button>
                    )}
                  </li>
                );
              })}
              {data.detected.branches.map((b) => (
                <li key={`db-${b.repository}-${b.name}`} className="wrap-anywhere">
                  Branch <code>{b.name}</code> in {b.repository}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <TaskActionError error={error} onReload={onReload} />
      <IssueDraft projectId={projectId} taskId={task.task_id} />
    </section>
  );
}

function IssueDraft({ projectId, taskId }: { projectId: string; taskId: string }) {
  const api = useApi();
  const id = useId();
  const [draft, setDraft] = useState<GitHubIssueDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function load() {
    setBusy(true);
    setError(null);
    try {
      setDraft(await api.work.getTaskIssueDraft(projectId, taskId));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-4 border-t border-line pt-3">
      <h3 className="text-[1rem]">GitHub issue draft</h3>
      {!draft ? (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy}
          onClick={() => void load()}
        >
          Prepare issue draft
        </button>
      ) : (
        <div data-testid="issue-draft">
          <div className="field">
            <label htmlFor={`${id}-title`}>Title</label>
            <div className="flex gap-2">
              <input id={`${id}-title`} readOnly value={draft.title} className="flex-1" />
              <CopyButton text={draft.title} label="Copy title" />
            </div>
          </div>
          <div className="field">
            <label htmlFor={`${id}-body`}>Body</label>
            <textarea id={`${id}-body`} readOnly rows={8} value={draft.body} />
            <CopyButton text={draft.body} label="Copy body" />
          </div>
          {draft.labels.length > 0 && <p className="text-[0.88rem]">Labels: {draft.labels.join(', ')}</p>}
          {draft.new_issue_url && /^https:\/\//i.test(draft.new_issue_url) ? (
            <ExternalLink href={draft.new_issue_url}>
              Open a new issue{draft.repository ? ` in ${draft.repository}` : ''}
            </ExternalLink>
          ) : (
            <p className="text-muted">Set a repository on the task to open the issue on GitHub directly.</p>
          )}
        </div>
      )}
      <TaskActionError error={error} />
    </div>
  );
}
