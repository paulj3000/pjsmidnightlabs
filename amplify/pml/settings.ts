import { RetentionDays } from 'aws-cdk-lib/aws-logs';

/**
 * Deployment settings, read from the build environment when Amplify synthesizes the backend.
 * Every value has a safe default; override them in Amplify Console > Hosting > Environment variables.
 * None of these are secrets.
 */
export interface PmlSettings {
  /** True for the production branch: fixed resource names, deletion protection, PITR, retained data. */
  isProduction: boolean;
  /** Short environment label used in alarm names and Lambda logs ("prod", a branch name, or "sandbox"). */
  environment: string;
  allowedOrigins: string[];
  alarmEmail?: string;
  logRetention: RetentionDays;
  messageRetentionDays: number;
  maxAgentNameLength: number;
  maxMessageLength: number;
  maxRequestBytes: number;
  maxDataDepth: number;
  defaultRateLimitPerMinute: number;
  defaultDailyMessageQuota: number;
  defaultMaxAgents: number;
  defaultMaxApiKeys: number;
  apiThrottleRateLimit: number;
  apiThrottleBurstLimit: number;
  processorMaxConcurrency: number;
  // v0.2: projects, activity and GitHub integration
  defaultMaxProjects: number;
  maxRepositoriesPerAccount: number;
  activityRetentionDays: number;
  auditRetentionDays: number;
  githubDataRetentionDays: number;
  githubReconcileHours: number;
  githubProcessorMaxConcurrency: number;
  // v0.3: QA Manager
  /** Days before QA evidence and uploaded report objects (`acct/` prefix) expire from the evidence bucket. */
  qaEvidenceRetentionDays: number;
  qaProcessorMaxConcurrency: number;
  // v0.4: Universal Integration Engine (Trello and GitHub Issues sync)
  /**
   * Name prefix of the per-connection integration secrets: `<prefix>/integrations/<account>/<connection>`.
   * Derived from the environment so IAM can scope each deployment to its own secrets.
   */
  integrationSecretPrefix: string;
  integrationProcessorMaxConcurrency: number;
  integrationReconcileHours: number;
  /** Route-level throttle on the public provider webhook (requests per second / burst). */
  integrationWebhookRateLimit: number;
  integrationWebhookBurstLimit: number;
  // v0.5: Remote Orchestrator (host-facing API). Nothing here enables execution: remote execution,
  // automatic dispatch and per-project execution are account/project settings that default to off.
  /** Route-level throttle on each host-facing `/v1/orchestrator/*` route (requests per second / burst). */
  orchestratorApiRateLimit: number;
  orchestratorApiBurstLimit: number;
  // v0.5.1: optional email notifications (Amazon SES). Off unless both sender and identity ARN are set.
  email: EmailSettings;
}

/**
 * Owner SES configuration (docs/notifications/email.md). Configuration, not secrets: the Lambda role sends, no
 * SES credentials exist anywhere. When `configured` is false no email worker, schedule or SES permission is created
 * and no PML_EMAIL_* variable is set, so every account reads `not_configured`.
 */
export interface EmailSettings {
  configured: boolean;
  /** `notifications@example.com` or `Name <notifications@example.com>`; must belong to the verified identity. */
  sender?: string;
  /** ARN of the verified SES identity; the only resource `ses:SendEmail` is granted on. */
  identityArn?: string;
  /** SES region when it differs from the deployment region (taken from the identity ARN for IAM). */
  region?: string;
  configurationSet?: string;
  /** Absolute https base for links in emails, e.g. https://pjsmidnightlabs.com. */
  appBaseUrl?: string;
  hourlyLimit: number;
  dailyLimit: number;
  historyDays: number;
}

type Env = Record<string, string | undefined>;

function int(env: Env, name: string, fallback: number, min: number, max: number): number {
  const raw = env[name]?.trim();
  if (!raw) return fallback;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new Error(`${name} must be an integer between ${min} and ${max} (got "${raw}").`);
  }
  return value;
}

const RETENTION: Record<number, RetentionDays> = {
  7: RetentionDays.ONE_WEEK,
  14: RetentionDays.TWO_WEEKS,
  30: RetentionDays.ONE_MONTH,
  60: RetentionDays.TWO_MONTHS,
  90: RetentionDays.THREE_MONTHS,
  180: RetentionDays.SIX_MONTHS,
  365: RetentionDays.ONE_YEAR,
};

/** Custom domain of the production site (Amplify Hosting domain management). */
export const PRODUCTION_ORIGINS = ['https://pjsmidnightlabs.com', 'https://www.pjsmidnightlabs.com'];

/** Amplify turns a branch like "feature/x" into the subdomain "feature-x". */
export function branchSubdomain(branch: string): string {
  return branch.replace(/[^A-Za-z0-9-]/g, '-');
}

// Same rules as backend/notifications/email.py (EMAIL_RE / IDENTITY_ARN_RE), so a value the backend would treat as
// malformed fails the deployment instead of silently leaving email not configured.
const EMAIL_ADDRESS_RE = /^[^@\s<>"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$/;
const SES_IDENTITY_ARN_RE = /^arn:aws[a-z-]*:ses:[a-z0-9-]+:\d{12}:identity\/[^\s]{3,320}$/;

function loadEmailSettings(env: Env): EmailSettings {
  const sender = env.PML_EMAIL_SENDER?.trim() || undefined;
  const identityArn = env.PML_EMAIL_IDENTITY_ARN?.trim() || undefined;
  const region = env.PML_EMAIL_REGION?.trim() || undefined;
  const configurationSet = env.PML_EMAIL_CONFIGURATION_SET?.trim() || undefined;
  const appBaseUrl = env.PML_APP_BASE_URL?.trim().replace(/\/+$/, '') || undefined;
  if (!!sender !== !!identityArn) {
    throw new Error('PML_EMAIL_SENDER and PML_EMAIL_IDENTITY_ARN must be set together (or both left empty).');
  }
  if (sender) {
    const address = sender.includes('<') ? sender.slice(sender.lastIndexOf('<') + 1).replace(/>$/, '').trim() : sender;
    if (!EMAIL_ADDRESS_RE.test(address)) throw new Error('PML_EMAIL_SENDER is not a valid e-mail address.');
  }
  if (identityArn && !SES_IDENTITY_ARN_RE.test(identityArn)) {
    throw new Error('PML_EMAIL_IDENTITY_ARN must be an SES identity ARN (arn:aws:ses:<region>:<account>:identity/...).');
  }
  if (region && !/^[a-z]{2}(-[a-z]+)+-\d$/.test(region)) {
    throw new Error(`PML_EMAIL_REGION is not an AWS region (got "${region}").`);
  }
  if (region && identityArn && identityArn.split(':')[3] !== region) {
    throw new Error('PML_EMAIL_REGION must be the region of PML_EMAIL_IDENTITY_ARN (SES identities are regional).');
  }
  if (configurationSet && !/^[A-Za-z0-9_-]{1,64}$/.test(configurationSet)) {
    throw new Error('PML_EMAIL_CONFIGURATION_SET must be an SES configuration set name (letters, digits, - and _).');
  }
  if (appBaseUrl && !/^https:\/\/[^/\s]+$/.test(appBaseUrl)) {
    throw new Error('PML_APP_BASE_URL must be an https origin such as https://pjsmidnightlabs.com.');
  }
  return {
    configured: !!(sender && identityArn),
    sender,
    identityArn,
    region,
    configurationSet,
    appBaseUrl,
    hourlyLimit: int(env, 'PML_EMAIL_HOURLY_LIMIT', 20, 1, 1000),
    dailyLimit: int(env, 'PML_EMAIL_DAILY_LIMIT', 100, 1, 10000),
    historyDays: int(env, 'PML_EMAIL_HISTORY_DAYS', 30, 1, 365),
  };
}

export function loadSettings(env: Env = process.env): PmlSettings {
  const branch = env.AWS_BRANCH?.trim();
  const appId = env.AWS_APP_ID?.trim();
  const productionBranch = env.PML_PRODUCTION_BRANCH?.trim() || 'main';
  const isProduction = !!branch && branch === productionBranch;

  const origins = new Set<string>();
  if (branch && appId) origins.add(`https://${branchSubdomain(branch)}.${appId}.amplifyapp.com`);
  // The production site's custom domain (apex and www), so sign-in works on it without extra configuration.
  if (isProduction) PRODUCTION_ORIGINS.forEach((o) => origins.add(o));
  if (!isProduction) origins.add('http://localhost:5173');
  for (const origin of (env.PML_ALLOWED_ORIGINS ?? '').split(',')) {
    const trimmed = origin.trim().replace(/\/+$/, '');
    if (!trimmed) continue;
    if (!/^https?:\/\/[^/\s]+$/.test(trimmed)) {
      throw new Error(`PML_ALLOWED_ORIGINS contains an invalid origin: "${trimmed}"`);
    }
    origins.add(trimmed);
  }

  const retentionDays = int(env, 'PML_LOG_RETENTION_DAYS', 30, 7, 365);
  const logRetention = RETENTION[retentionDays];
  if (!logRetention) throw new Error(`PML_LOG_RETENTION_DAYS must be one of ${Object.keys(RETENTION).join(', ')}.`);

  const alarmEmail = env.PML_ALARM_EMAIL?.trim() || undefined;
  if (alarmEmail && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(alarmEmail)) {
    throw new Error('PML_ALARM_EMAIL is not a valid e-mail address.');
  }

  const environment = isProduction ? 'prod' : branch ? branchSubdomain(branch) : 'sandbox';
  return {
    isProduction,
    environment,
    allowedOrigins: [...origins],
    alarmEmail,
    logRetention,
    messageRetentionDays: int(env, 'PML_MESSAGE_RETENTION_DAYS', 0, 0, 3650),
    maxAgentNameLength: int(env, 'PML_MAX_AGENT_NAME_LENGTH', 128, 1, 1024),
    maxMessageLength: int(env, 'PML_MAX_MESSAGE_LENGTH', 8192, 1, 65536),
    maxRequestBytes: int(env, 'PML_MAX_REQUEST_BYTES', 32768, 1024, 262144),
    maxDataDepth: int(env, 'PML_MAX_DATA_DEPTH', 10, 1, 64),
    defaultRateLimitPerMinute: int(env, 'PML_DEFAULT_RATE_LIMIT_PER_MINUTE', 600, 1, 1_000_000),
    defaultDailyMessageQuota: int(env, 'PML_DEFAULT_DAILY_MESSAGE_QUOTA', 100_000, 1, 100_000_000),
    defaultMaxAgents: int(env, 'PML_DEFAULT_MAX_AGENTS', 1000, 1, 100_000),
    defaultMaxApiKeys: int(env, 'PML_DEFAULT_MAX_API_KEYS', 25, 1, 1000),
    apiThrottleRateLimit: int(env, 'PML_API_THROTTLE_RATE_LIMIT', 50, 1, 10_000),
    apiThrottleBurstLimit: int(env, 'PML_API_THROTTLE_BURST_LIMIT', 100, 1, 5000),
    processorMaxConcurrency: int(env, 'PML_PROCESSOR_MAX_CONCURRENCY', 5, 2, 1000),
    defaultMaxProjects: int(env, 'PML_DEFAULT_MAX_PROJECTS', 200, 1, 10_000),
    maxRepositoriesPerAccount: int(env, 'PML_MAX_REPOSITORIES_PER_ACCOUNT', 100, 1, 2000),
    activityRetentionDays: int(env, 'PML_ACTIVITY_RETENTION_DAYS', 365, 1, 3650),
    auditRetentionDays: int(env, 'PML_AUDIT_RETENTION_DAYS', 730, 30, 3650),
    githubDataRetentionDays: int(env, 'PML_GITHUB_DATA_RETENTION_DAYS', 180, 7, 3650),
    githubReconcileHours: int(env, 'PML_GITHUB_RECONCILE_HOURS', 6, 1, 24),
    githubProcessorMaxConcurrency: int(env, 'PML_GITHUB_PROCESSOR_MAX_CONCURRENCY', 2, 2, 50),
    qaEvidenceRetentionDays: int(env, 'PML_QA_EVIDENCE_RETENTION_DAYS', 365, 1, 3650),
    qaProcessorMaxConcurrency: int(env, 'PML_QA_PROCESSOR_MAX_CONCURRENCY', 2, 2, 50),
    integrationSecretPrefix: `pjsmidnightlabs/${environment}`,
    integrationProcessorMaxConcurrency: int(env, 'PML_INTEGRATION_PROCESSOR_MAX_CONCURRENCY', 2, 2, 50),
    integrationReconcileHours: int(env, 'PML_INTEGRATION_RECONCILE_HOURS', 1, 1, 24),
    integrationWebhookRateLimit: int(env, 'PML_INTEGRATION_WEBHOOK_RATE_LIMIT', 20, 1, 1000),
    integrationWebhookBurstLimit: int(env, 'PML_INTEGRATION_WEBHOOK_BURST_LIMIT', 40, 1, 2000),
    orchestratorApiRateLimit: int(env, 'PML_ORCHESTRATOR_API_RATE_LIMIT', 20, 1, 1000),
    orchestratorApiBurstLimit: int(env, 'PML_ORCHESTRATOR_API_BURST_LIMIT', 40, 1, 2000),
    email: loadEmailSettings(env),
  };
}
