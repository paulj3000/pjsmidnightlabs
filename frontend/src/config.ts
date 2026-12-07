export interface AppConfig {
  apiUrl: string;
  reportApiUrl: string;
  region: string;
  userPoolId: string;
  userPoolClientId: string;
  authMode: 'cognito' | 'mock';
  refreshIntervalMs: number;
}

const env = import.meta.env;

function trimSlash(value: string | undefined): string {
  return (value ?? '').trim().replace(/\/+$/, '');
}

export const config: AppConfig = {
  apiUrl: trimSlash(env.VITE_API_URL),
  reportApiUrl:
    trimSlash(env.VITE_REPORT_API_URL) ||
    (trimSlash(env.VITE_API_URL) ? `${trimSlash(env.VITE_API_URL)}/v1/report` : ''),
  region: (env.VITE_AWS_REGION ?? '').trim(),
  userPoolId: (env.VITE_COGNITO_USER_POOL_ID ?? '').trim(),
  userPoolClientId: (env.VITE_COGNITO_USER_POOL_CLIENT_ID ?? '').trim(),
  authMode: env.VITE_AUTH_MODE === 'mock' && env.MODE !== 'production' ? 'mock' : 'cognito',
  refreshIntervalMs: 60_000,
};

/** Human-readable configuration problems (shown instead of the app when misconfigured). */
export function configProblems(c: AppConfig = config): string[] {
  const problems: string[] = [];
  if (!c.apiUrl) problems.push('VITE_API_URL is not set.');
  if (c.authMode === 'cognito') {
    if (!c.region) problems.push('VITE_AWS_REGION is not set.');
    if (!c.userPoolId) problems.push('VITE_COGNITO_USER_POOL_ID is not set.');
    if (!c.userPoolClientId) problems.push('VITE_COGNITO_USER_POOL_CLIENT_ID is not set.');
  }
  return problems;
}
