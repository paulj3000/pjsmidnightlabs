/**
 * Central service configuration (v0.5.2): every backend base URL the frontend talks to.
 *
 * Precedence for each URL: amplify_outputs.json `custom.services.*` > `custom.pml.*` (backward
 * compatibility) > `VITE_*` variables (local development, mock mode, E2E). Values derived from the
 * core API URL keep the pre-v0.5.2 behaviour when a deployment does not publish them separately.
 * All APIs share the same Cognito session; no AWS credentials or secrets are ever configured here.
 */
import { amplifyOutputs, configFromOutputs, type OutputsConfig } from '../amplifyOutputs';

export interface ServiceConfig {
  /** Core dashboard/REST API (custom.services.core_api_url / custom.pml.api_url / VITE_API_URL). */
  coreApiUrl: string;
  /** Agent reporting endpoint (API-key auth). */
  reportingUrl: string;
  /** GitHub App webhook endpoint. */
  integrationsWebhookUrl: string;
  /** CI QA report upload endpoint (API-key auth). */
  qaReportUrl: string;
  /** Orchestrator host API (host credentials); the core API today. */
  orchestratorApiUrl: string;
  /** Live updates (wss://…); empty means polling only. */
  realtimeUrl: string;
  /** AI API; undefined when this deployment does not publish one ("not configured"). */
  aiApiUrl?: string;
}

function trimSlash(value: string | undefined): string {
  return (value ?? '').trim().replace(/\/+$/, '');
}

export function buildServiceConfig(env: ImportMetaEnv, outputs: OutputsConfig): ServiceConfig {
  const coreApiUrl = trimSlash(outputs.apiUrl) || trimSlash(env.VITE_API_URL);
  const fromCore = (path: string) => (coreApiUrl ? `${coreApiUrl}${path}` : '');
  const aiApiUrl = trimSlash(outputs.aiApiUrl) || trimSlash(env.VITE_AI_API_URL);
  return {
    coreApiUrl,
    reportingUrl:
      trimSlash(outputs.reportApiUrl) || trimSlash(env.VITE_REPORT_API_URL) || fromCore('/v1/report'),
    integrationsWebhookUrl: trimSlash(outputs.integrationsWebhookUrl) || fromCore('/v1/github/webhook'),
    qaReportUrl: trimSlash(outputs.qaReportUrl) || fromCore('/v1/qa/reports'),
    orchestratorApiUrl: trimSlash(outputs.orchestratorApiUrl) || coreApiUrl,
    realtimeUrl: trimSlash(outputs.realtimeUrl) || trimSlash(env.VITE_REALTIME_URL),
    ...(aiApiUrl ? { aiApiUrl } : {}),
  };
}

let cached: ServiceConfig | undefined;

/** The service configuration of this build (amplify_outputs.json, then VITE_* fallbacks). */
export function getServiceConfig(): ServiceConfig {
  cached ??= buildServiceConfig(import.meta.env, configFromOutputs(amplifyOutputs));
  return cached;
}
