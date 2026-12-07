// Fails the production build early with a clear message when configuration is missing.
// In Amplify the backend phase writes frontend/amplify_outputs.json; locally the VITE_*
// variables (process environment, .env, .env.production) are an alternative.
import { existsSync, readFileSync } from 'node:fs';

function fileEnv(path) {
  if (!existsSync(path)) return {};
  return Object.fromEntries(
    readFileSync(path, 'utf8')
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith('#') && line.includes('='))
      .map((line) => {
        const idx = line.indexOf('=');
        return [
          line.slice(0, idx).trim(),
          line
            .slice(idx + 1)
            .trim()
            .replace(/^['"]|['"]$/g, ''),
        ];
      }),
  );
}

const env = { ...fileEnv('.env'), ...fileEnv('.env.production'), ...process.env };
let outputs = {};
if (existsSync('amplify_outputs.json')) {
  try {
    outputs = JSON.parse(readFileSync('amplify_outputs.json', 'utf8'));
  } catch {
    console.error('amplify_outputs.json is not valid JSON.');
    process.exit(1);
  }
}

// Same precedence as src/config/services.ts: custom.services > custom.pml > VITE_*.
const services = outputs.custom?.services ?? {};
const pml = outputs.custom?.pml ?? {};
const first = (...candidates) => candidates.find((v) => typeof v === 'string' && v.trim() !== '');
const values = {
  apiUrl: first(services.core_api_url, pml.api_url, env.VITE_API_URL),
  reportUrl: first(services.reporting_url, pml.report_url, env.VITE_REPORT_API_URL),
  region: outputs.auth?.aws_region || env.VITE_AWS_REGION,
  userPoolId: outputs.auth?.user_pool_id || env.VITE_COGNITO_USER_POOL_ID,
  clientId: outputs.auth?.user_pool_client_id || env.VITE_COGNITO_USER_POOL_CLIENT_ID,
};
const labels = {
  apiUrl: 'API URL (custom.services.core_api_url / custom.pml.api_url / VITE_API_URL)',
  reportUrl: 'Reporting URL (custom.services.reporting_url / custom.pml.report_url / VITE_REPORT_API_URL)',
  region: 'AWS region (auth.aws_region / VITE_AWS_REGION)',
  userPoolId: 'Cognito user pool (auth.user_pool_id / VITE_COGNITO_USER_POOL_ID)',
  clientId: 'Cognito app client (auth.user_pool_client_id / VITE_COGNITO_USER_POOL_CLIENT_ID)',
};

const problems = [];
for (const [key, label] of Object.entries(labels)) {
  if (!values[key]) problems.push(`  - ${label} is missing.`);
}
for (const key of ['apiUrl', 'reportUrl']) {
  if (values[key] && !/^https:\/\//.test(values[key]))
    problems.push(`  - ${labels[key]} must start with https:// (got "${values[key]}")`);
}
// Optional (v0.5.2): the AI API. Missing means AI shows as "not configured"; never required.
const aiApiUrl = first(services.ai_api_url, env.VITE_AI_API_URL);
if (aiApiUrl && !/^https:\/\//.test(aiApiUrl))
  problems.push(
    `  - AI API URL (custom.services.ai_api_url / VITE_AI_API_URL) must start with https:// (got "${aiApiUrl}")`,
  );
if (values.userPoolId && values.region && !values.userPoolId.startsWith(`${values.region}_`)) {
  problems.push('  - The Cognito user pool does not belong to the configured region.');
}
if (env.VITE_AUTH_MODE === 'mock')
  problems.push('  - VITE_AUTH_MODE=mock must not be used for production builds.');
for (const name of Object.keys(env)) {
  if (name.startsWith('VITE_') && /SECRET|PASSWORD|PRIVATE|API_KEY$/i.test(name)) {
    problems.push(`  - ${name}: secrets must never be placed in frontend (VITE_) variables.`);
  }
}

if (problems.length) {
  console.error('\nPjs Midnight Labs build configuration error:\n' + problems.join('\n'));
  console.error(
    existsSync('amplify_outputs.json')
      ? '\namplify_outputs.json is incomplete. Check the Backend phase of the Amplify build.\n'
      : '\namplify_outputs.json was not generated. In Amplify, check the Backend phase of the build log\n' +
          '(npx ampx pipeline-deploy). Locally, run `npx ampx sandbox` or set the VITE_* variables.\n',
  );
  process.exit(1);
}
console.log(
  `Build configuration OK (${existsSync('amplify_outputs.json') ? 'amplify_outputs.json' : 'VITE_* variables'}).`,
);
