/** Fired after a notification is dismissed so the header inbox refreshes its count immediately. */
export const NOTIFICATIONS_CHANGED = 'pml:notifications-changed';

export function notifyNotificationsChanged(): void {
  window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
}
