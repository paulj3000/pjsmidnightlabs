/**
 * Shared pieces of the integration pages: page frame with section navigation, badges, confirmation
 * dialog and a credential input. Every external value renders as text.
 */
import { useEffect, useId, useRef, type InputHTMLAttributes, type ReactNode } from 'react';
import { NavLink } from 'react-router';
import type { Connection, SyncRun } from '../../types/integrations';
import { labelize } from '../../utils/format';
import { PageHeader } from '../Platform';
import { CONNECTION_STATUS_LABELS } from './integrationLabels';

const SECTIONS: Array<{ to: string; label: string; end?: boolean }> = [
  { to: '/integrations', label: 'Connections', end: true },
  { to: '/integrations/conflicts', label: 'Conflicts' },
  { to: '/integrations/github-issues', label: 'GitHub Issues' },
];

export function IntegrationsPage({
  title,
  description,
  actions,
  breadcrumb,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  breadcrumb?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <>
      <PageHeader title={title} description={description} actions={actions} breadcrumb={breadcrumb} />
      <nav aria-label="Integration sections" className="mb-5 overflow-x-auto border-b border-line">
        <ul className="m-0 flex list-none gap-1 p-0">
          {SECTIONS.map((s) => (
            <li key={s.to}>
              <NavLink
                end={s.end}
                to={s.to}
                className={({ isActive }) =>
                  `block border-b-2 px-3 py-2 whitespace-nowrap no-underline! ${
                    isActive ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
                  }`
                }
              >
                {s.label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      {children}
    </>
  );
}

const STATUS_TONES: Record<Connection['status'], string> = {
  active: 'good',
  error: 'bad',
  revoked: 'bad',
  disconnected: 'neutral',
};

export function ConnectionStatusBadge({ status }: { status: Connection['status'] }) {
  return (
    <span className={`badge badge-${STATUS_TONES[status] ?? 'neutral'}`} title="Connection status">
      {CONNECTION_STATUS_LABELS[status] ?? labelize(status)}
    </span>
  );
}

export function WriteStateBadge({ connection }: { connection: Connection }) {
  if (!connection.write_enabled)
    return (
      <span className="badge badge-neutral" title="External writes">
        Read-only
      </span>
    );
  return (
    <span className="badge badge-warn" title="External writes">
      Write enabled ({connection.write_permissions.length})
    </span>
  );
}

const RUN_TONES: Record<SyncRun['status'], string> = {
  queued: 'neutral',
  running: 'info',
  succeeded: 'good',
  partial: 'warn',
  failed: 'bad',
};

export function SyncRunStatusBadge({ status }: { status: SyncRun['status'] }) {
  return <span className={`badge badge-${RUN_TONES[status] ?? 'neutral'}`}>{labelize(status)}</span>;
}

/**
 * Inline confirmation dialog (alertdialog). Focuses the cancel button when it opens and closes on
 * Escape, so a risky action is never confirmed by an accidental Enter.
 */
export function ConfirmDialog({
  title,
  children,
  confirmLabel,
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const cancelRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    cancelRef.current?.focus();
  }, []);
  return (
    <section
      className="card border-line-strong!"
      role="alertdialog"
      aria-modal="false"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-desc`}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onCancel();
      }}
    >
      <h2 id={`${id}-title`}>{title}</h2>
      <div id={`${id}-desc`}>{children}</div>
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          className={danger ? 'btn btn-danger' : 'btn btn-primary'}
          onClick={onConfirm}
          disabled={busy}
        >
          {confirmLabel}
        </button>
        <button
          type="button"
          className="btn btn-secondary"
          ref={cancelRef}
          onClick={onCancel}
          disabled={busy}
        >
          Cancel
        </button>
      </div>
    </section>
  );
}

/** Password-style credential input: never autofilled, never spell-checked, never echoed back. */
export function SecretField({
  label,
  hint,
  ...props
}: Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> & { label: string; hint?: ReactNode }) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="password"
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="off"
        spellCheck={false}
        aria-describedby={hintId}
        {...props}
      />
      {hint && (
        <small id={hintId} className="text-muted">
          {hint}
        </small>
      )}
    </div>
  );
}
