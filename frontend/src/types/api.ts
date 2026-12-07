export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };

export interface ApiErrorBody {
  success: false;
  error: { code: string; message: string; details?: { field: string; issue: string }[] };
  request_id?: string;
}

export interface Pagination {
  limit: number;
  next_cursor: string | null;
  total?: number;
  search_scope?: 'server' | null;
  scan_complete?: boolean;
}

export interface Preferences {
  freshness_minutes: number;
  timezone: string;
  date_format: 'locale' | 'iso';
  /** Minutes without a report or heartbeat before an agent is shown as late. */
  heartbeat_warning_minutes: number;
  /** Minutes without a report or heartbeat before an agent is shown as offline. */
  heartbeat_offline_minutes: number;
}

export interface UsageLimits {
  rate_limit_per_minute: number;
  daily_message_quota: number;
  max_agents: number;
  max_api_keys: number;
}

export interface Account {
  account_id: string;
  display_name: string | null;
  email: string | null;
  status: string;
  created_at: string | null;
  updated_at: string | null;
  preferences: Preferences;
  usage_limits: UsageLimits;
  agent_count: number;
}

export interface Agent {
  agent_id: string;
  agent_name: string;
  first_reported_at: string | null;
  last_reported_at: string | null;
  latest_message: string | null;
  latest_message_id: string | null;
  latest_data: JsonObject | null;
  latest_status: string | null;
  latest_project: string | null;
  message_count: number;
  freshness?: 'recent' | 'stale';
  // v0.2 (see types/platform.ts PlatformAgent); optional so older fixtures stay valid.
  agent_status?: string | null;
  effective_status?: string;
  connectivity?: 'online' | 'late' | 'offline' | 'unknown';
  assignment?: string | null;
  git?: {
    repository?: string;
    branch?: string;
    commit_sha?: string;
    pull_request?: number;
    issue?: number;
  } | null;
}

export interface Message {
  message_id: string;
  agent_id: string;
  agent_name: string;
  api_key_id: string | null;
  received_at: string;
  processed_at: string | null;
  message: string;
  data: JsonObject | null;
  project: string | null;
  status: string | null;
  source: string;
}

export interface DashboardSummary {
  generated_at: string;
  freshness_minutes: number;
  totals: {
    agents: number;
    recently_reporting: number;
    not_recently_reporting: number;
    messages_today: number;
    messages_today_capped: boolean;
    messages_last_24h: number;
    messages_last_24h_capped: boolean;
    active_api_keys: number;
  };
  today_start: string;
  recent_messages: Message[];
  agents: Agent[];
  agents_truncated: boolean;
}

export type ApiKeyStatus = 'active' | 'revoked' | 'expired';

export interface ApiKey {
  key_id: string;
  name: string;
  prefix: string;
  status: ApiKeyStatus;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  rotated_from: string | null;
  rotated_to: string | null;
}

export interface CreatedApiKey extends ApiKey {
  api_key: string;
  previous_key?: ApiKey;
}

export interface AgentListResponse {
  items: Agent[];
  facets: { projects: string[]; statuses: string[]; effective_statuses?: string[] | null };
}
