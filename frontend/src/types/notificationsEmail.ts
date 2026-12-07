/** Optional email notifications (backend/notifications/email.py). Disabled until the owner configures SES. */
export type EmailStatus = 'not_configured' | 'disabled' | 'recipient_missing' | 'enabled';
export type EmailMode = 'immediate' | 'daily_summary';
export type EmailSeverity = 'info' | 'warning' | 'critical';

export interface EmailProjectOverride {
  enabled: boolean;
  min_severity?: EmailSeverity;
  mode?: EmailMode;
}

export interface EmailSettings {
  status: EmailStatus;
  /** Whether the platform owner configured an Amazon SES identity. */
  configured: boolean;
  enabled: boolean;
  min_severity: EmailSeverity;
  types: string[];
  mode: EmailMode;
  projects: Record<string, EmailProjectOverride>;
  version: number;
  sender?: string | null;
  /** The owner's verified account email, captured by the server on save; never typed by the user. */
  recipient?: string | null;
  recipient_masked?: string | null;
  recipient_source?: 'cognito_verified_claim' | 'cognito_signup' | null;
  available_types: Array<{ type: string; label: string }>;
  limits: { per_hour: number; per_day: number };
  history_days: number;
  updated_at?: string | null;
}

export interface EmailSettingsInput {
  enabled?: boolean;
  min_severity?: EmailSeverity;
  types?: string[];
  mode?: EmailMode;
  expected_version?: number;
}

export interface EmailDelivery {
  delivery_id: string;
  at: string;
  kind: 'immediate' | 'daily_summary' | 'test';
  status: 'sent' | 'failed' | 'suppressed' | 'skipped' | 'unknown';
  reason?: string | null;
  subject?: string | null;
  recipient_masked?: string | null;
  type?: string | null;
  severity?: string | null;
  project_id?: string | null;
  notification_id?: string | null;
  message_id?: string | null;
  count?: number | null;
}
