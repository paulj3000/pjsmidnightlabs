/** History timeline and comments of one task. Everything is rendered as plain text. */
import { useId, useState, type FormEvent } from 'react';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useCursorPager } from '../../hooks/useCursorPager';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { TaskComment, TaskHistoryEntry } from '../../types/work';
import { formatDateTime, labelize, relativeTime } from '../../utils/format';
import { statusLabel } from '../../utils/taskLabels';
import { ExternalLink } from '../Platform';
import { Pager } from '../Pager';
import { Loading } from '../States';
import { TaskActionError } from './TaskError';

const PAGE = 25;

function text(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'string') return value;
  return JSON.stringify(value);
}

function describe(h: TaskHistoryEntry): string {
  switch (h.type) {
    case 'created':
      return 'Created the task';
    case 'transition':
    case 'override':
      return `Changed status from ${statusLabel(h.from ?? '—')} to ${statusLabel(h.to ?? '—')}`;
    case 'update':
      return `Updated ${Object.keys(h.changes ?? {})
        .map((k) => labelize(k).toLowerCase())
        .join(', ')}`;
    case 'link':
      return 'Updated links';
    case 'sync':
      return 'Synchronized with an external system';
    case 'comment':
      return 'Commented';
    default:
      return labelize(String(h.type));
  }
}

export function TaskHistory({
  projectId,
  taskId,
  version,
}: {
  projectId: string;
  taskId: string;
  version: number;
}) {
  const api = useApi();
  const id = useId();
  const pager = useCursorPager(`${projectId}|${taskId}|${version}`);
  const { data, error, loading } = useLoader(
    (signal) => api.work.listTaskHistory(projectId, taskId, { limit: PAGE, cursor: pager.cursor }, signal),
    `${projectId}|${taskId}|${version}|${pager.cursor ?? ''}`,
  );
  const items = data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>History</h2>
      {loading && <Loading label="Loading history…" />}
      {error && !data && <p className="text-bad">History could not be loaded: {errorMessage(error)}</p>}
      {data && items.length === 0 && <p className="text-muted">No history yet.</p>}
      {items.length > 0 && (
        <ol className="m-0 flex list-none flex-col gap-2 border-l-2 border-line p-0 pl-3">
          {items.map((h) => (
            <li key={h.history_id} data-testid="history-entry">
              <div className="flex flex-wrap items-center gap-2">
                <strong className="wrap-anywhere">{describe(h)}</strong>
                {(h.override || h.type === 'override') && <span className="badge badge-warn">Override</span>}
                {h.actor_type !== 'user' && (
                  <span className="badge badge-outline-muted">{labelize(h.actor_type)}</span>
                )}
              </div>
              <div className="text-[0.82rem] text-muted wrap-anywhere">
                {h.actor} · <span title={formatDateTime(h.at)}>{relativeTime(h.at)}</span>
              </div>
              {h.reason && (
                <div className="text-[0.88rem] whitespace-pre-wrap wrap-anywhere">Reason: {h.reason}</div>
              )}
              {h.type === 'update' && h.changes && (
                <ul className="mt-1 text-[0.85rem]">
                  {Object.entries(h.changes).map(([field, c]) => (
                    <li key={field} className="wrap-anywhere">
                      {labelize(field)}: {text(c.from)} → {text(c.to)}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ol>
      )}
      {data && (pager.page > 1 || data.pagination?.next_cursor) && (
        <Pager
          page={pager.page}
          hasNext={!!data.pagination?.next_cursor}
          onPrev={pager.prev}
          onNext={() => pager.next(data.pagination?.next_cursor)}
        />
      )}
    </section>
  );
}

export function TaskComments({ projectId, taskId }: { projectId: string; taskId: string }) {
  const api = useApi();
  const id = useId();
  const [nonce, setNonce] = useState(0);
  const pager = useCursorPager(`${projectId}|${taskId}`);
  const { data, error, loading } = useLoader(
    (signal) => api.work.listComments(projectId, taskId, { limit: PAGE, cursor: pager.cursor }, signal),
    `${projectId}|${taskId}|${pager.cursor ?? ''}|${nonce}`,
  );
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [postError, setPostError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!body.trim()) return;
    setBusy(true);
    setPostError(null);
    try {
      await api.work.addComment(projectId, taskId, { body: body.trim() });
      setBody('');
      setNonce((n) => n + 1);
    } catch (err) {
      setPostError(err);
    } finally {
      setBusy(false);
    }
  }

  const items: TaskComment[] = data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Comments</h2>
      {loading && <Loading label="Loading comments…" />}
      {error && !data && <p className="text-bad">Comments could not be loaded: {errorMessage(error)}</p>}
      {data && items.length === 0 && <p className="text-muted">No comments yet.</p>}
      {items.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
          {items.map((c) => (
            <li key={c.comment_id} className="rounded-control border border-line p-2" data-testid="comment">
              <div className="text-[0.82rem] text-muted wrap-anywhere">
                {c.author} · <span title={formatDateTime(c.created_at)}>{relativeTime(c.created_at)}</span>
              </div>
              <div className="whitespace-pre-wrap wrap-anywhere">{c.body}</div>
              {c.attachments?.length > 0 && (
                <ul className="mt-1 text-[0.85rem]">
                  {c.attachments.map((a, i) => (
                    <li key={`${a.name}-${i}`} className="wrap-anywhere">
                      <ExternalLink href={a.url}>{a.name}</ExternalLink>
                      {a.evidence_id && <span className="text-muted"> (evidence {a.evidence_id})</span>}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
      {data && (pager.page > 1 || data.pagination?.next_cursor) && (
        <Pager
          page={pager.page}
          hasNext={!!data.pagination?.next_cursor}
          onPrev={pager.prev}
          onNext={() => pager.next(data.pagination?.next_cursor)}
        />
      )}
      <form onSubmit={submit} className="mt-3">
        <div className="field">
          <label htmlFor={`${id}-body`}>Add a comment</label>
          <textarea
            id={`${id}-body`}
            rows={3}
            maxLength={10000}
            value={body}
            onChange={(e) => setBody(e.target.value)}
          />
        </div>
        <button type="submit" className="btn btn-secondary" disabled={busy || !body.trim()}>
          Post comment
        </button>
      </form>
      <TaskActionError error={postError} />
    </section>
  );
}
