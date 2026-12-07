/**
 * Universal Integration Engine (v0.4). Mirrors docs/work/api-contract.md §10 and backend/integrations/*.
 * Credentials never appear in any of these shapes.
 */
import type { TaskPriority, TaskStatus, TaskType } from './work';

export type Provider = 'trello' | 'github_issues';
export type ConnectionStatus = 'active' | 'error' | 'revoked' | 'disconnected';
export type Capability = 'read' | 'webhooks' | 'create_item' | 'update_item' | 'move_item' | 'comment';
export const WRITE_CAPABILITIES: Capability[] = ['create_item', 'update_item', 'move_item', 'comment'];

export type FieldOwner = 'external' | 'midnight_labs' | 'shared' | 'none';
export type SyncField = 'title' | 'description' | 'status' | 'due_date' | 'labels' | 'assignees';
export type StatusSyncPolicy = 'none' | 'import_only' | 'export_verified_only';

export interface Connection {
  connection_id: string;
  provider: Provider;
  name: string;
  status: ConnectionStatus;
  external_account?: { id: string; username?: string | null } | null;
  capabilities: Capability[];
  write_enabled: boolean;
  write_permissions: Capability[];
  auto_sync: boolean;
  webhooks_enabled: boolean;
  token_expires_at?: string | null;
  last_sync_at?: string | null;
  last_error?: { code: string; message: string; at: string } | null;
  created_at: string;
  created_by?: string | null;
  version: number;
}

export interface TrelloConnectInput {
  name: string;
  api_key: string;
  token: string;
  app_secret?: string;
}

export interface ConnectionUpdate {
  name?: string;
  write_enabled?: boolean;
  write_permissions?: Capability[];
  auto_sync?: boolean;
  expected_version?: number;
}

export interface ExternalContainer {
  external_id: string;
  name: string;
  url?: string | null;
  closed: boolean;
  bound_project_id?: string | null;
}

export interface ContainerDetail extends ExternalContainer {
  lists: Array<{ id: string; name: string; closed: boolean }>;
  labels: Array<{ id: string; name: string; color?: string | null }>;
  members: Array<{ id: string; username?: string | null; full_name?: string | null }>;
  custom_fields: Array<{ id: string; name: string; type: string }>;
}

export interface Binding {
  binding_id: string;
  connection_id: string;
  container_id: string;
  container_name: string;
  project_id: string;
  list_status_map: Record<string, TaskStatus>;
  label_priority_map: Record<string, TaskPriority>;
  label_type_map: Record<string, TaskType>;
  field_ownership: Record<SyncField, FieldOwner>;
  status_sync_policy: StatusSyncPolicy;
  allowed_move_lists: string[];
  completion_lists: string[];
  import_comments: boolean;
  import_members: boolean;
  webhook_id?: string | null;
  last_sync?: SyncRun | null;
  version: number;
}

export type BindingInput = Partial<
  Omit<Binding, 'binding_id' | 'connection_id' | 'container_name' | 'webhook_id' | 'last_sync' | 'version'>
> & { expected_version?: number };

export interface SyncRun {
  sync_id: string;
  connection_id: string;
  binding_id?: string | null;
  type: 'initial' | 'incremental' | 'webhook' | 'manual' | 'reconcile' | 'export';
  status: 'queued' | 'running' | 'succeeded' | 'partial' | 'failed';
  counts: { created: number; updated: number; unchanged: number; conflicts: number; errors: number };
  errors: Array<{ external_id?: string | null; code: string; message: string }>;
  started_at: string;
  finished_at?: string | null;
}

export interface SyncConflict {
  conflict_id: string;
  connection_id: string;
  provider: Provider;
  project_id: string;
  task_id: string;
  task_key?: string | null;
  external_id: string;
  external_url?: string | null;
  field: SyncField;
  midnight_labs_value: unknown;
  external_value: unknown;
  status: 'open' | 'resolved';
  resolution?: 'keep_midnight_labs' | 'keep_external' | 'dismiss' | null;
  detected_at: string;
  resolved_at?: string | null;
  resolved_by?: string | null;
}

export type ExternalAction =
  | 'create_card'
  | 'update_card'
  | 'move_card'
  | 'comment'
  | 'link_pull_request'
  | 'qa_comment';

export interface ExternalActionInput {
  connection_id: string;
  action: ExternalAction;
  binding_id?: string;
  list_id?: string;
  body?: string;
  repository?: string;
  number?: number;
  execution_id?: string;
  note?: string;
}

export interface ExternalActionResult {
  action: ExternalAction;
  external_id: string;
  url?: string | null;
  status: 'done';
}

export interface GitHubIssueRow {
  repo_id: number;
  repository: string;
  number: number;
  title: string;
  state: string;
  labels: string[];
  url?: string | null;
  updated_at?: string | null;
  linked_task?: { task_id: string; key: string; status: TaskStatus } | null;
}

export interface GitHubIssueImportResult {
  created: Array<{ number: number; task_id: string; key: string }>;
  existing: Array<{ number: number; task_id: string; key: string }>;
  skipped: Array<{ number: number; reason: string }>;
}
