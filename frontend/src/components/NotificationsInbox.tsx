import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router';
import { useApi } from '../services/ApiContext';
import { useRealtime } from '../services/realtime';
import { NOTIFICATIONS_CHANGED } from '../utils/notifications';

const REFRESH_MS = 60_000;

/** Inbox button in the top bar (like github.com): links to /notifications with a count pill. */
export function NotificationsInbox() {
  const api = useApi();
  const [count, setCount] = useState<number | null>(null);
  const realtime = useRealtime();

  const load = useCallback(
    (signal?: AbortSignal) => {
      api
        .listNotifications(signal)
        .then((res) => setCount(res.unread_count ?? res.count))
        .catch(() => {
          /* the inbox is best-effort; the /notifications page shows errors */
        });
    },
    [api],
  );

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    const timer = window.setInterval(() => load(), REFRESH_MS);
    const onChange = () => load();
    window.addEventListener(NOTIFICATIONS_CHANGED, onChange);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      window.removeEventListener(NOTIFICATIONS_CHANGED, onChange);
    };
  }, [load]);

  useEffect(() => {
    if (!realtime) return;
    return realtime.subscribe((hint) => {
      if (hint.topics.includes('notifications')) load();
    });
  }, [realtime, load]);

  const label = count ? `Notifications (${count} unread)` : 'Notifications';
  return (
    <Link
      to="/notifications"
      aria-label={label}
      title={label}
      className="relative inline-flex size-9 items-center justify-center rounded-control border border-line-strong text-ink no-underline! hover:bg-hover"
    >
      <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16" fill="currentColor">
        <path d="M2.8 2.06A1.75 1.75 0 0 1 4.41 1h7.18c.7 0 1.33.42 1.61 1.06l2.74 6.12c.04.1.06.2.06.31v4.76A1.75 1.75 0 0 1 14.25 15H1.75A1.75 1.75 0 0 1 0 13.25V8.49c0-.11.02-.21.06-.31Zm1.61.44a.25.25 0 0 0-.23.15L1.88 7.75h3.37a.75.75 0 0 1 .7.48 2.24 2.24 0 0 0 4.1 0 .75.75 0 0 1 .7-.48h3.37l-2.3-5.1a.25.25 0 0 0-.23-.15ZM1.5 9.25v4c0 .14.11.25.25.25h12.5a.25.25 0 0 0 .25-.25v-4h-3.21a3.74 3.74 0 0 1-6.58 0Z" />
      </svg>
      {count ? (
        <span
          data-testid="notification-count"
          className="absolute -top-1.5 -right-1.5 min-w-[1.15rem] rounded-full bg-accent px-1 text-center text-[0.7rem] leading-[1.15rem] font-semibold text-black"
        >
          {count > 99 ? '99+' : count}
        </span>
      ) : null}
    </Link>
  );
}
