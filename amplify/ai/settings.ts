import type { PmlSettings } from '../pml/settings';

/**
 * Settings of the `ai` stack (shared AI Engine, v0.5.2 foundation / v0.6 engine), read from the same build environment
 * as PmlSettings. Everything defaults to off: with the defaults the stack deploys an API that reports "AI disabled",
 * a queue nobody polls (the worker's event source mapping is created disabled) and no Bedrock permission. Even with
 * PML_AI_ENABLED=true no paid call happens until an account enables AI, allows a provider, configures its credential
 * (or Bedrock is enabled here) and sets budgets.
 */
export interface AiSettings {
  /** PML_AI_ENABLED: enables the worker's SQS event source mapping (default false: no idle polling). */
  enabled: boolean;
  /** PML_AI_BEDROCK_ENABLED: grants scoped Bedrock invoke permissions (default false: no Bedrock permission). */
  bedrockEnabled: boolean;
  /**
   * PML_AI_BEDROCK_REGION: Region of the bedrock-runtime endpoint (source Region of the `us.` inference profiles).
   * Empty = the stack's Region. Only US Regions, so `us.` profiles keep data in the US.
   */
  bedrockRegion: string;
  /**
   * Credential boundary: provider credentials live in Secrets Manager under `pjsmidnightlabs/<env>/ai/`. The AI roles
   * can read secrets under this prefix and nothing else; pml roles cannot read it.
   */
  secretPrefix: string;
  /** Stage-wide throttle of the AI HTTP API (requests per second / burst). */
  apiThrottleRateLimit: number;
  apiThrottleBurstLimit: number;
  /** Maximum concurrent worker invocations from the queue (SQS event source maximum concurrency, min 2). */
  workerMaxConcurrency: number;
  /** CloudWatch namespace the AI functions may publish custom metrics to (permissions are conditioned on it). */
  metricNamespace: string;
  /**
   * PML_AI_SCHEDULED_REPORTS_ENABLED (v0.6 AI Project Manager): allows accounts to opt in to scheduled AI reports.
   * Default false. The schedule rule and the scheduler function exist only when this AND PML_AI_ENABLED are true;
   * otherwise the stack contains no schedule resources at all. Each account must still enable its own report
   * schedule and scheduled AI, and every scheduled run is budgeted like any other AI run.
   */
  scheduledReportsEnabled: boolean;
}

type Env = Record<string, string | undefined>;

function flag(env: Env, name: string): boolean {
  const raw = env[name]?.trim().toLowerCase();
  if (!raw || raw === 'false' || raw === '0') return false;
  if (raw === 'true' || raw === '1') return true;
  throw new Error(`${name} must be "true" or "false" (got "${env[name]}").`);
}

function int(env: Env, name: string, fallback: number, min: number, max: number): number {
  const raw = env[name]?.trim();
  if (!raw) return fallback;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new Error(`${name} must be an integer between ${min} and ${max} (got "${raw}").`);
  }
  return value;
}

const BEDROCK_SOURCE_REGIONS = ['us-east-1', 'us-east-2', 'us-west-1', 'us-west-2'];

function bedrockRegion(env: Env): string {
  const raw = env.PML_AI_BEDROCK_REGION?.trim() ?? '';
  if (raw && !BEDROCK_SOURCE_REGIONS.includes(raw)) {
    throw new Error(`PML_AI_BEDROCK_REGION must be one of ${BEDROCK_SOURCE_REGIONS.join(', ')} (got "${raw}").`);
  }
  return raw;
}

export function loadAiSettings(pml: PmlSettings, env: Env = process.env): AiSettings {
  const enabled = flag(env, 'PML_AI_ENABLED');
  const bedrockEnabled = flag(env, 'PML_AI_BEDROCK_ENABLED');
  return {
    enabled,
    bedrockEnabled,
    bedrockRegion: bedrockRegion(env),
    // Same per-environment root as the integration secrets (pjsmidnightlabs/<env>), so environments never share keys.
    secretPrefix: `${pml.integrationSecretPrefix}/ai/`,
    apiThrottleRateLimit: int(env, 'PML_AI_API_THROTTLE_RATE_LIMIT', 10, 1, 10_000),
    apiThrottleBurstLimit: int(env, 'PML_AI_API_THROTTLE_BURST_LIMIT', 20, 1, 5000),
    workerMaxConcurrency: int(env, 'PML_AI_WORKER_MAX_CONCURRENCY', 2, 2, 50),
    metricNamespace: 'PML/AI',
    scheduledReportsEnabled: flag(env, 'PML_AI_SCHEDULED_REPORTS_ENABLED'),
  };
}
