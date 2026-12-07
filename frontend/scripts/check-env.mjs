// Fails the production build early with a clear message when configuration is missing.
// Values are read from the process environment (Amplify build settings) or frontend/.env.production.
import { readFileSync, existsSync } from 'node:fs';

const REQUIRED = {
  VITE_API_URL:
    'Dashboard API base URL (SAM output ApiUrl), e.g. https://abc123.execute-api.us-east-1.amazonaws.com',
  VITE_REPORT_API_URL:
    'Reporting endpoint (SAM output ReportUrl), e.g. https://abc123.execute-api.us-east-1.amazonaws.com/v1/report',
  VITE_AWS_REGION: 'AWS region of the stack, e.g. us-east-1',
  VITE_COGNITO_USER_POOL_ID: 'Cognito user pool ID (SAM output UserPoolId), e.g. us-east-1_AbCdEf123',
  VITE_COGNITO_USER_POOL_CLIENT_ID: 'Cognito app client ID (SAM output UserPoolClientId)',
};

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
const problems = [];
for (const [name, description] of Object.entries(REQUIRED)) {
  const value = env[name];
  if (!value) problems.push(`  - ${name} is not set. Expected: ${description}`);
}
for (const name of ['VITE_API_URL', 'VITE_REPORT_API_URL']) {
  const value = env[name];
  if (value && !/^https:\/\//.test(value))
    problems.push(`  - ${name} must start with https:// (got "${value}")`);
}
if (
  env.VITE_COGNITO_USER_POOL_ID &&
  env.VITE_AWS_REGION &&
  !env.VITE_COGNITO_USER_POOL_ID.startsWith(`${env.VITE_AWS_REGION}_`)
) {
  problems.push('  - VITE_COGNITO_USER_POOL_ID does not belong to VITE_AWS_REGION.');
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
    '\nSet these in Amplify Console > App settings > Environment variables (see docs/deployment/amplify.md).\n',
  );
  process.exit(1);
}
console.log('Build configuration OK.');
