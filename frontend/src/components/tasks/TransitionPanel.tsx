/**
 * Status change for one task. Lists every transition the API reported (allowed ones selectable, the
 * others with the reason they are unavailable). An override is offered only when the API says one is
 * possible (project policy allows dependency or WIP-limit overrides); it always requires a reason and is
 * audited.
 */
import { useId, useState, type FormEvent } from 'react';
import { useApi } from '../../services/ApiContext';
import type { AllowedTransition, TaskDetail } from '../../types/work';
import { TASK_STATUS_LABELS } from '../../utils/taskLabels';
import { TaskActionError } from './TaskError';

export function TransitionPanel({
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
  const [to, setTo] = useState('');
  const [reason, setReason] = useState('');
  const [override, setOverride] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState('');

  const transitions = task.allowed_transitions ?? [];
  const selectable = transitions.filter((t) => t.allowed || t.override_possible);
  const chosen: AllowedTransition | undefined = transitions.find((t) => t.to === to);
  const needsOverride = !!chosen && !chosen.allowed && !!chosen.override_possible;
  const reasonRequired = needsOverride || to === 'blocked';
  const canSubmit =
    !!chosen && !busy && (!needsOverride || override) && (!reasonRequired || reason.trim().length > 0);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!chosen || !canSubmit) return;
    setBusy(true);
    setError(null);
    setDone('');
    try {
      const updated = await api.work.transitionTask(projectId, task.task_id, {
        to: chosen.to,
        reason: reason.trim() || undefined,
        override: needsOverride ? true : undefined,
        expected_version: task.version,
      });
      setTo('');
      setReason('');
      setOverride(false);
      setDone(`Status changed to ${TASK_STATUS_LABELS[updated.status] ?? updated.status}.`);
      onChanged(updated);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const unavailable = transitions.filter((t) => !t.allowed);

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Change status</h2>
      {transitions.length === 0 ? (
        <p className="text-muted">No status changes are available from {TASK_STATUS_LABELS[task.status]}.</p>
      ) : (
        <form onSubmit={submit} className="max-w-[640px]">
          <div className="field">
            <label htmlFor={`${id}-to`}>New status</label>
            <select
              id={`${id}-to`}
              value={to}
              onChange={(e) => {
                setTo(e.target.value);
                setOverride(false);
              }}
            >
              <option value="">Choose a status…</option>
              {transitions.map((t) => (
                <option
                  key={t.to}
                  value={t.to}
                  disabled={!selectable.includes(t)}
                  title={t.reason ?? undefined}
                >
                  {TASK_STATUS_LABELS[t.to] ?? t.to}
                  {!t.allowed ? (t.override_possible ? ' (override required)' : ' (unavailable)') : ''}
                </option>
              ))}
            </select>
          </div>
          {chosen?.reason && (
            <p className={chosen.allowed ? 'text-muted' : 'text-warn'} data-testid="transition-reason">
              {chosen.reason}
            </p>
          )}
          {chosen?.wip_limited && (
            <p className="text-[0.88rem] text-muted" data-testid="transition-wip">
              {chosen.override_possible
                ? 'This move would exceed a work-in-progress limit. You can override it with a reason; the override is recorded in the task history and the audit log.'
                : 'This move would exceed a work-in-progress limit and this project does not allow WIP overrides. Finish or move other work first, or ask a project owner to raise the limit.'}
            </p>
          )}
          {needsOverride && (
            <label className="mb-2 flex items-start gap-2">
              <input type="checkbox" checked={override} onChange={(e) => setOverride(e.target.checked)} />
              <span>
                Override this check. Overrides are allowed by this project’s policy, need a reason and are
                recorded in the audit log.
              </span>
            </label>
          )}
          <div className="field">
            <label htmlFor={`${id}-reason`}>Reason{reasonRequired ? ' (required)' : ' (optional)'}</label>
            <textarea
              id={`${id}-reason`}
              rows={2}
              maxLength={2000}
              value={reason}
              required={reasonRequired}
              aria-invalid={reasonRequired && !reason.trim() ? true : undefined}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={!canSubmit}>
            {needsOverride ? 'Override and change status' : 'Change status'}
          </button>
        </form>
      )}
      <TaskActionError error={error} onReload={onReload} />
      <p role="status" aria-live="polite" className={done ? 'text-good' : 'sr-only'}>
        {done}
      </p>
      {unavailable.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-[0.88rem]">Why some statuses are unavailable</summary>
          <ul className="mt-2 text-[0.88rem]">
            {unavailable.map((t) => (
              <li key={t.to}>
                <strong>{TASK_STATUS_LABELS[t.to] ?? t.to}:</strong>{' '}
                <span className="wrap-anywhere">{t.reason || 'Not allowed by the workflow.'}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
