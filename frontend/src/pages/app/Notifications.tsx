import { useState } from 'react';
import { PageHeader, WarningList } from '../../components/Platform';
import { ErrorState, Loading } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { errorMessage } from '../../services/apiClient';
import { useApi } from '../../services/ApiContext';
import type { Notification } from '../../types/platform';
import { notifyNotificationsChanged } from '../../utils/notifications';

/** Everything that needs attention (failing checks, blocked agents, stale branches, …) with Dismiss. */
export default function Notifications() {
  useDocumentTitle('Notifications');
  const api = useApi();
  const state = useAutoRefresh((signal) => api.listNotifications(signal), 'notifications');
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [dismissError, setDismissError] = useState<string | null>(null);
  const items = (state.data?.items ?? []).filter((n) => !hidden.has(n.notification_id));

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
      <section className="card" aria-labelledby="notifications-heading">
        <h2 id="notifications-heading">Inbox{state.data ? ` (${items.length})` : ''}</h2>
        {state.loading ? (
          <Loading />
        ) : state.error && !state.data ? (
          <ErrorState message={errorMessage(state.error)} />
        ) : (
          <WarningList
            warnings={items}
            empty="You're all caught up. Nothing needs attention."
            onDismiss={(w) => void dismiss(w as Notification)}
          />
        )}
        {state.data && state.data.dismissed_count + hidden.size > 0 && (
          <p className="mt-3 text-[0.85rem] text-muted">
            {state.data.dismissed_count + hidden.size} dismissed item(s) hidden.
          </p>
        )}
      </section>
    </div>
  );
}
