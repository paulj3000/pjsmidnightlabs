/** Labels and explanations for the Universal Integration Engine pages. */
import type {
  Capability,
  ConnectionStatus,
  FieldOwner,
  StatusSyncPolicy,
  SyncField,
} from '../../types/integrations';

export const CAPABILITY_LABELS: Record<Capability, string> = {
  read: 'Read boards and cards',
  webhooks: 'Receive change notifications (webhooks)',
  create_item: 'Create cards',
  update_item: 'Update linked cards',
  move_item: 'Move cards between allowed lists',
  comment: 'Add comments',
};

export const CONNECTION_STATUS_LABELS: Record<ConnectionStatus, string> = {
  active: 'Active',
  error: 'Error',
  revoked: 'Access revoked',
  disconnected: 'Disconnected',
};

export const OWNER_LABELS: Record<FieldOwner, string> = {
  external: 'External (Trello)',
  midnight_labs: 'Midnight Labs',
  shared: 'Shared',
  none: 'Not synchronized',
};

export const OWNER_EXPLANATIONS: Record<FieldOwner, string> = {
  external:
    'Trello is the source of truth: changes in Trello are imported; Midnight Labs never writes it back.',
  midnight_labs:
    'Midnight Labs is the source of truth: changes are only exported when external writes are enabled.',
  shared:
    'Both sides may change it. A change on both sides since the last sync becomes a conflict for you to resolve; there is no last-write-wins.',
  none: 'The field is not synchronized in either direction.',
};

export const SYNC_FIELD_LABELS: Record<SyncField, string> = {
  title: 'Title',
  description: 'Description',
  status: 'Status (list)',
  due_date: 'Due date',
  labels: 'Labels',
  assignees: 'Members / assignees',
};

export const STATUS_POLICY_LABELS: Record<StatusSyncPolicy, string> = {
  none: 'Do not synchronize status',
  import_only: 'Import status from Trello lists',
  export_verified_only: 'Also move cards to completion lists, only after user verification',
};

export const STATUS_POLICY_EXPLANATIONS: Record<StatusSyncPolicy, string> = {
  none: 'Task status and Trello lists are independent.',
  import_only:
    'Moving a card in Trello updates the mapped task status. Imports can never mark a task verified or completed.',
  export_verified_only:
    'Midnight Labs may move a card into a completion list only when the task was verified or completed by a user, and only if write access with "Move cards" is enabled.',
};

export function plainValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '(empty)';
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map((v) => plainValue(v)).join(', ');
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

/** Trello API keys are short alphanumeric strings; anything else is not put into a link. */
export function trelloAuthorizeUrl(apiKey: string): string | null {
  const key = apiKey.trim();
  if (!/^[A-Za-z0-9]{16,64}$/.test(key)) return null;
  return `https://trello.com/1/authorize?expiration=30days&scope=read&response_type=token&name=PJS%20Midnight%20Labs&key=${encodeURIComponent(key)}`;
}
