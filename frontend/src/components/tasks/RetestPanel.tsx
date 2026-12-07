/**
 * Retest recommendation for a task linked to defects. Requesting a retest only moves the linked defects
 * to "ready for retest"; it never closes or verifies a defect.
 */
import { useId, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { RetestRecommendation, TaskDetail } from '../../types/work';
import { labelize } from '../../utils/format';
import { taskLink } from '../../utils/taskLabels';
import { Loading } from '../States';
import { TaskActionError } from './TaskError';

export function RetestPanel({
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
  const rec = useLoader(
    (signal) => api.work.getRetestRecommendation(projectId, task.task_id, signal),
    `${projectId}|${task.task_id}|${task.version}`,
  );
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<RetestRecommendation | null>(null);

  async function request(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setResult(await api.work.requestRetest(projectId, task.task_id, { note: note.trim() || undefined }));
      setNote('');
      onReload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const data = result ?? rec.data;
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Defect retest</h2>
      {rec.loading && !result && <Loading label="Checking retest readiness…" />}
      {rec.error && !data && (
        <p className="text-bad">Could not check retest readiness: {errorMessage(rec.error)}</p>
      )}
      {data && (
        <>
          <p className={data.recommend ? 'text-good' : 'text-muted'} data-testid="retest-recommendation">
            {data.recommend
              ? 'A retest of the linked defects is recommended.'
              : 'A retest is not recommended yet.'}
          </p>
          {data.reasons.length > 0 && (
            <ul className="text-[0.9rem]">
              {data.reasons.map((r, i) => (
                <li key={i} className="wrap-anywhere">
                  {r}
                </li>
              ))}
            </ul>
          )}
          {data.defects.length > 0 && (
            <ul className="text-[0.9rem]">
              {data.defects.map((d) => (
                <li key={d.defect_id}>
                  <Link to={taskLink(`/qa/defects/${encodeURIComponent(d.defect_id)}`, projectId)}>
                    {d.key}
                  </Link>{' '}
                  · {labelize(d.status)}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      {!result && (
        <form onSubmit={request} className="mt-2">
          <div className="field">
            <label htmlFor={`${id}-note`}>Note for QA (optional)</label>
            <textarea
              id={`${id}-note`}
              rows={2}
              maxLength={2000}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-secondary" disabled={busy}>
            Request retest
          </button>
          <p className="mt-1 text-[0.82rem] text-muted">
            Moves linked defects to “ready for retest”. Defects are never closed automatically.
          </p>
        </form>
      )}
      {result && <p role="status">Retest requested.</p>}
      <TaskActionError error={error} />
    </section>
  );
}
