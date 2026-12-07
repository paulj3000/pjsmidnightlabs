import { useState } from 'react';
import { Link } from 'react-router';
import { EmailSettingsPanel } from '../../components/notifications/EmailSettingsPanel';
import { NOTIFICATION_SEVERITIES, NOTIFICATION_TYPES } from '../../components/orchestrator/constants';
import { useOrchestratorOptions } from '../../components/orchestrator/useOrchestratorOptions';
import { ExternalLink, FILTER_ROW, PageHeader } from '../../components/Platform';
import { ErrorState, Loading, Notice } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useQueryParams } from '../../hooks/useQueryParams';
import { errorMessage } from '../../services/apiClient';
import { useApi } from '../../services/ApiContext';
import type { NotificationPreferences } from '../../types/orchestrator';
import type { Notification } from '../../types/platform';
import { formatDateTime, labelize, relativeTime } from '../../utils/format';
import { notifyNotificationsChanged } from '../../utils/notifications';

const ICON: Record<string, string> = { debug: '·', info: 'ℹ', success: '✓', warning: '⚠', error: '✕' };

/**
 * Everything that needs attention (failing checks, blocked agents, stale branches, …) with Dismiss, plus
 * stored v0.5 notifications (jobs, hosts, rules) with read/unread state, filters and preferences.
 */
export default function Notifications() {
  useDocumentTitle('Notifications');
  const api = useApi();
  const [f, setF] = useQueryParams(['status', 'project', 'severity'] as const);
  const filtered = !!(f.status || f.project || f.severity);
  const query = filtered
    ? { status: f.status || undefined, project_id: f.project || undefined, severity: f.severity || undefined }
    : undefined;
  const state = useAutoRefresh(
    (signal) => (query ? api.listNotifications(signal, query) : api.listNotifications(signal)),
    filtered ? `notifications:${JSON.stringify(f)}` : 'notifications',
  );
  const { projects } = useOrchestratorOptions();
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [read, setRead] = useState<Set<string>>(new Set());
  const [dismissError, setDismissError] = useState<string | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const [markingAll, setMarkingAll] = useState(false);
  const items = (state.data?.items ?? [])
    .filter((n) => !hidden.has(n.notification_id))
    .map((n) => (read.has(n.notification_id) ? { ...n, unread: false } : n));
  const unreadStored = items.filter((n) => n.source === 'stored' && n.unread);

  async function dismiss(n: Notification) {
    setDismissError(null);
    setHidden((prev) => new Set(prev).add(n.notification_id));
    try {
      await api.dismissNotification(n.notification_id);
      notifyNotificationsChanged();
    } catch (err) {
      setHidden((prev) => {
        const next = new Set(prev);
        next.delete(n.notification_id);
        return next;
      });
      setDismissError(errorMessage(err));
    }
  }

  async function markRead(n: Notification) {
    setReadError(null);
    setRead((prev) => new Set(prev).add(n.notification_id));
    try {
      await api.orchestrator.markNotificationRead(n.notification_id);
      notifyNotificationsChanged();
    } catch (err) {
      setRead((prev) => {
        const next = new Set(prev);
        next.delete(n.notification_id);
        return next;
      });
      setReadError(errorMessage(err));
    }
  }

  async function markAllRead() {
    setReadError(null);
    setMarkingAll(true);
    try {
      await api.orchestrator.markAllNotificationsRead();
      setRead((prev) => new Set([...prev, ...unreadStored.map((n) => n.notification_id)]));
      notifyNotificationsChanged();
      state.refresh();
    } catch (err) {
      setReadError(errorMessage(err));
    } finally {
      setMarkingAll(false);
    }
  }

  return (
    <div className="mx-auto max-w-[960px]">
      <PageHeader
        title="Notifications"
        description="Items that need attention across your agents, repositories and pull requests. Dismissed items stay hidden while the same condition persists."
      />
      {dismissError && (
        <p className="notice notice-error" role="alert">
          Could not dismiss: {dismissError}
        </p>
      )}
      {readError && (
        <p className="notice notice-error" role="alert">
          Could not mark as read: {readError}
        </p>
      )}
      <section className="card" aria-labelledby="notifications-heading">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="notifications-heading" className="m-0">
            Inbox{state.data ? ` (${items.length})` : ''}
          </h2>
          {unreadStored.length > 0 && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void markAllRead()}
              disabled={markingAll}
            >
              {markingAll ? 'Marking…' : 'Mark all read'}
            </button>
          )}
        </div>
        <div className={`${FILTER_ROW} mt-3`} role="search">
          <select aria-label="Show" value={f.status} onChange={(e) => setF({ status: e.target.value })}>
            <option value="">All notifications</option>
            <option value="unread">Unread only</option>
          </select>
          <select
            aria-label="Filter by project"
            value={f.project}
            onChange={(e) => setF({ project: e.target.value })}
          >
            <option value="">All projects</option>
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by severity"
            value={f.severity}
            onChange={(e) => setF({ severity: e.target.value })}
          >
            <option value="">All severities</option>
            {Object.entries(NOTIFICATION_SEVERITIES).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </div>
        {state.loading ? (
          <Loading />
        ) : state.error && !state.data ? (
          <ErrorState message={errorMessage(state.error)} />
        ) : (
          <NotificationItems
            items={items}
            empty={
              filtered
                ? 'No notifications match these filters.'
                : "You're all caught up. Nothing needs attention."
            }
            onDismiss={(n) => void dismiss(n)}
            onMarkRead={(n) => void markRead(n)}
          />
        )}
        {state.data && state.data.dismissed_count + hidden.size > 0 && (
          <p className="mt-3 text-[0.85rem] text-muted">
            {state.data.dismissed_count + hidden.size} dismissed item(s) hidden.
          </p>
        )}
      </section>
      <PreferencesPanel />
      <EmailSettingsPanel />
    </div>
  );
}

/** In-app paths become router links; https URLs open externally; anything else stays text. */
function NotificationLink({ n }: { n: Notification }) {
  const link = n.link ?? null;
  if (link && /^\/(?!\/)/.test(link)) return <Link to={link}>Open</Link>;
  const url = n.url ?? (link && /^https:\/\//i.test(link) ? link : null);
  if (url && /^https:\/\//i.test(url)) {
    return <ExternalLink href={url}>{n.source === 'stored' ? 'Open' : 'Open on GitHub'}</ExternalLink>;
  }
  return null;
}

function NotificationItems({
  items,
  empty,
  onDismiss,
  onMarkRead,
}: {
  items: Notification[];
  empty: string;
  onDismiss: (n: Notification) => void;
  onMarkRead: (n: Notification) => void;
}) {
  if (items.length === 0) return <p className="text-muted">{empty}</p>;
  return (
    <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Warnings">
      {items.map((n) => {
        const stored = n.source === 'stored';
        const unread = stored && !!n.unread;
        return (
          <li
            key={n.notification_id}
            data-testid="warning"
            data-code={n.code}
            data-unread={unread ? 'true' : undefined}
            className={`flex items-start gap-2 rounded-control border px-3 py-2 warning-${n.severity} ${
              unread ? 'border-accent' : 'border-line'
            }`}
          >
            <span aria-hidden="true" className="w-4 text-center">
              {ICON[n.severity] ?? '·'}
            </span>
            <div className="min-w-0 flex-1">
              <span className={`wrap-anywhere ${unread ? 'font-semibold' : ''}`}>
                {unread && <span className="sr-only">Unread: </span>}
                {n.title ?? n.message}
              </span>
              {stored && n.body && (
                <p className="m-0 text-[0.88rem] whitespace-pre-wrap wrap-anywhere">{n.body}</p>
              )}
              <div className="flex flex-wrap gap-x-3 text-[0.8rem] text-muted">
                <span>{labelize(n.code)}</span>
                {n.notification_severity && stored && <span>{labelize(n.notification_severity)}</span>}
                {n.created_at && (
                  <span title={formatDateTime(n.created_at)}>{relativeTime(n.created_at)}</span>
                )}
                {unread && <span className="badge badge-info">Unread</span>}
                {n.agent_id && <Link to={`/agents/${encodeURIComponent(n.agent_id)}`}>View agent</Link>}
                <NotificationLink n={n} />
              </div>
            </div>
            {unread && (
              <button
                type="button"
                className="btn btn-sm flex-none"
                aria-label={`Mark read: ${n.title ?? n.message}`}
                onClick={() => onMarkRead(n)}
              >
                Mark read
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm flex-none"
              aria-label={`Dismiss: ${n.message}`}
              onClick={() => onDismiss(n)}
            >
              Dismiss
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function PreferencesPanel() {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [prefs, setPrefs] = useState<NotificationPreferences | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);

  function load() {
    setLoadError(null);
    api.orchestrator
      .getNotificationPreferences()
      .then(setPrefs)
      .catch((err: unknown) => setLoadError(err));
  }

  async function save() {
    if (!prefs) return;
    setBusy(true);
    setSaveError(null);
    setSaved(false);
    try {
      setPrefs(await api.orchestrator.updateNotificationPreferences({ ...prefs, email: false }));
      setSaved(true);
      notifyNotificationsChanged();
    } catch (err) {
      setSaveError(err);
    } finally {
      setBusy(false);
    }
  }

  const toggleType = (type: string, muted: boolean) =>
    setPrefs((p) =>
      p
        ? {
            ...p,
            muted_types: muted
              ? [...new Set([...p.muted_types, type])]
              : p.muted_types.filter((t) => t !== type),
          }
        : p,
    );

  return (
    <details
      className="card"
      open={open}
      onToggle={(e) => {
        const isOpen = (e.currentTarget as HTMLDetailsElement).open;
        setOpen(isOpen);
        if (isOpen && !prefs) load();
      }}
    >
      <summary className="cursor-pointer font-semibold">Notification preferences</summary>
      {open && !prefs && !loadError && <Loading label="Loading preferences…" />}
      {loadError ? (
        <Notice kind="error">
          Preferences could not be loaded: {errorMessage(loadError)}{' '}
          <button type="button" className="btn btn-secondary btn-sm" onClick={load}>
            Retry
          </button>
        </Notice>
      ) : null}
      {prefs && (
        <form
          className="mt-3"
          aria-label="Notification preferences"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <div className="field">
            <label htmlFor="pref-min-severity">Minimum severity</label>
            <select
              id="pref-min-severity"
              value={prefs.min_severity}
              onChange={(e) =>
                setPrefs({
                  ...prefs,
                  min_severity: e.target.value as NotificationPreferences['min_severity'],
                })
              }
            >
              {Object.entries(NOTIFICATION_SEVERITIES).map(([v, l]) => (
                <option key={v} value={v}>
                  {l} and above
                </option>
              ))}
            </select>
          </div>
          <fieldset className="mb-3">
            <legend className="font-semibold">Muted types</legend>
            <div className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
              {NOTIFICATION_TYPES.map((t) => (
                <label key={t} className="flex items-center gap-1.5 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={prefs.muted_types.includes(t)}
                    onChange={(e) => toggleType(t, e.target.checked)}
                  />
                  {labelize(t.replace('.', ' '))}
                </label>
              ))}
            </div>
          </fieldset>
          <p className="mb-3 text-[0.85rem] text-muted">
            Email notifications are configured separately, in the Email notifications section below.
          </p>
          {saveError ? <Notice kind="error">Could not save: {errorMessage(saveError)}</Notice> : null}
          {saved && <Notice kind="success">Preferences saved.</Notice>}
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? 'Saving…' : 'Save preferences'}
          </button>
        </form>
      )}
    </details>
  );
}
