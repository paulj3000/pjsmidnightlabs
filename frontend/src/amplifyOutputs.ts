/**
 * Reads the configuration Amplify writes to frontend/amplify_outputs.json during the backend
 * build (`ampx pipeline-deploy --outputs-out-dir frontend`). The file is git-ignored; it exists
 * in Amplify builds and after `npx ampx sandbox`.
 *
 * v0.5.2: `custom.services` (one URL per domain API) is preferred; `custom.pml.*` is still read
 * for backward compatibility with deployments that predate it.
 */
export interface AmplifyServicesOutputs {
  core_api_url?: string;
  reporting_url?: string;
  integrations_webhook_url?: string;
  qa_report_url?: string;
  orchestrator_api_url?: string;
  realtime_url?: string;
  ai_api_url?: string;
}

export interface AmplifyOutputs {
  auth?: { aws_region?: string; user_pool_id?: string; user_pool_client_id?: string };
  custom?: {
    pml?: { api_url?: string; report_url?: string; realtime_url?: string };
    services?: AmplifyServicesOutputs;
  };
}

export interface OutputsConfig {
  apiUrl?: string;
  reportApiUrl?: string;
  realtimeUrl?: string;
  integrationsWebhookUrl?: string;
  qaReportUrl?: string;
  orchestratorApiUrl?: string;
  aiApiUrl?: string;
  region?: string;
  userPoolId?: string;
  userPoolClientId?: string;
}

/** First non-blank value (custom.services wins over custom.pml). */
function pick(...values: (string | undefined)[]): string | undefined {
  return values.find((v) => typeof v === 'string' && v.trim() !== '');
}

export function configFromOutputs(outputs: AmplifyOutputs | undefined): OutputsConfig {
  if (!outputs) return {};
  const services = outputs.custom?.services ?? {};
  const pml = outputs.custom?.pml ?? {};
  return {
    apiUrl: pick(services.core_api_url, pml.api_url),
    reportApiUrl: pick(services.reporting_url, pml.report_url),
    realtimeUrl: pick(services.realtime_url, pml.realtime_url),
    integrationsWebhookUrl: pick(services.integrations_webhook_url),
    qaReportUrl: pick(services.qa_report_url),
    orchestratorApiUrl: pick(services.orchestrator_api_url),
    aiApiUrl: pick(services.ai_api_url),
    region: outputs.auth?.aws_region,
    userPoolId: outputs.auth?.user_pool_id,
    userPoolClientId: outputs.auth?.user_pool_client_id,
  };
}

// Must be a statically analyzable import: Vite resolves the glob at build time and yields {}
// when the file is absent, so a fresh clone (or the mock/e2e builds) still compiles.
const modules = import.meta.glob<{ default: AmplifyOutputs }>('../amplify_outputs.json', { eager: true });

export const amplifyOutputs: AmplifyOutputs | undefined = Object.values(modules)[0]?.default;
