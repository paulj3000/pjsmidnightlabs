/**
 * Inline confirmation dialog for safety-relevant actions (enabling remote execution, emergency stop,
 * revoking host credentials, deregistering a host). Optionally requires typing an exact phrase and/or a
 * reason before the confirm button is enabled.
 */
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { errorMessage } from '../../services/apiClient';
import { Notice } from '../States';

export interface ConfirmInput {
  reason: string;
  /** The typed phrase (equal to `phrase` when confirmation succeeded). */
  confirm: string;
}

export function ConfirmDialog({
  title,
  children,
  confirmLabel,
  danger = false,
  phrase,
  reasonLabel,
  onConfirm,
  onCancel,
}: {
  title: string;
  /** Explanation of the consequences. */
  children: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  /** When set, the user must type this exact phrase. */
  phrase?: string;
  /** When set, a non-empty reason is required. */
  reasonLabel?: string;
  onConfirm: (input: ConfirmInput) => Promise<unknown>;
  onCancel: () => void;
}) {
  const id = useId();
  const [typed, setTyped] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    headingRef.current?.focus();
  }, []);

  const phraseOk = !phrase || typed === phrase;
  const reasonOk = !reasonLabel || reason.trim().length > 0;

  const submit = async () => {
    if (!phraseOk || !reasonOk) return;
    setBusy(true);
    setError(null);
    try {
      await onConfirm({ reason: reason.trim(), confirm: typed });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      className="card border-line-strong!"
      role="alertdialog"
      aria-modal="false"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-desc`}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && !busy) onCancel();
      }}
    >
      <h2 id={`${id}-title`} ref={headingRef} tabIndex={-1}>
        {title}
      </h2>
      <div id={`${id}-desc`} className="mb-3">
        {children}
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        {reasonLabel && (
          <div className="field">
            <label htmlFor={`${id}-reason`}>{reasonLabel}</label>
            <textarea
              id={`${id}-reason`}
              rows={2}
              maxLength={500}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              required
            />
          </div>
        )}
        {phrase && (
          <div className="field">
            <label htmlFor={`${id}-phrase`}>
              Type <code>{phrase}</code> to confirm
            </label>
            <input
              id={`${id}-phrase`}
              autoComplete="off"
              spellCheck={false}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
            />
          </div>
        )}
        {error ? <Notice kind="error">{errorMessage(error)}</Notice> : null}
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="submit"
            className={danger ? 'btn btn-danger' : 'btn btn-primary'}
            disabled={busy || !phraseOk || !reasonOk}
          >
            {busy ? 'Working…' : confirmLabel}
          </button>
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}
