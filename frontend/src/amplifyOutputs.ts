/**
 * Reads the configuration Amplify writes to frontend/amplify_outputs.json during the backend
 * build (`ampx pipeline-deploy --outputs-out-dir frontend`). The file is git-ignored; it exists
 * in Amplify builds and after `npx ampx sandbox`.
 */
export interface AmplifyOutputs {
  auth?: { aws_region?: string; user_pool_id?: string; user_pool_client_id?: string };
  custom?: { pml?: { api_url?: string; report_url?: string; realtime_url?: string } };
}

export interface OutputsConfig {
  apiUrl?: string;
  reportApiUrl?: string;
  realtimeUrl?: string;
  region?: string;
  userPoolId?: string;
  userPoolClientId?: string;
}

export function configFromOutputs(outputs: AmplifyOutputs | undefined): OutputsConfig {
  if (!outputs) return {};
  return {
    apiUrl: outputs.custom?.pml?.api_url,
    reportApiUrl: outputs.custom?.pml?.report_url,
    realtimeUrl: outputs.custom?.pml?.realtime_url,
    region: outputs.auth?.aws_region,
    userPoolId: outputs.auth?.user_pool_id,
    userPoolClientId: outputs.auth?.user_pool_client_id,
  };
}

// Must be a statically analyzable import: Vite resolves the glob at build time and yields {}
// when the file is absent, so a fresh clone (or the mock/e2e builds) still compiles.
const modules = import.meta.glob<{ default: AmplifyOutputs }>('../amplify_outputs.json', { eager: true });

export const amplifyOutputs: AmplifyOutputs | undefined = Object.values(modules)[0]?.default;
