import { describe, expect, it } from 'vitest';
import { configFromOutputs } from './amplifyOutputs';
import { buildConfig, configProblems } from './config';

const OUTPUTS = {
  auth: { aws_region: 'us-west-1', user_pool_id: 'us-west-1_Pool', user_pool_client_id: 'client123' },
  custom: {
    pml: { api_url: 'https://abc.execute-api.us-west-1.amazonaws.com', report_url: 'https://abc/v1/report' },
  },
};
const env = (vars: Partial<ImportMetaEnv>) => ({ MODE: 'production', ...vars }) as ImportMetaEnv;

describe('buildConfig', () => {
  it('reads everything from amplify_outputs.json', () => {
    const c = buildConfig(env({}), configFromOutputs(OUTPUTS));
    expect(c).toMatchObject({
      apiUrl: 'https://abc.execute-api.us-west-1.amazonaws.com',
      reportApiUrl: 'https://abc/v1/report',
      region: 'us-west-1',
      userPoolId: 'us-west-1_Pool',
      userPoolClientId: 'client123',
      authMode: 'cognito',
    });
    expect(configProblems(c)).toEqual([]);
  });

  it('prefers outputs over VITE_* variables and falls back to them when absent', () => {
    expect(buildConfig(env({ VITE_API_URL: 'https://other' }), configFromOutputs(OUTPUTS)).apiUrl).toBe(
      'https://abc.execute-api.us-west-1.amazonaws.com',
    );
    const c = buildConfig(env({ VITE_API_URL: 'https://local/' }), configFromOutputs(undefined));
    expect(c.apiUrl).toBe('https://local');
    expect(c.reportApiUrl).toBe('https://local/v1/report');
  });

  it('reports missing configuration and never enables mock auth in production', () => {
    const c = buildConfig(env({ VITE_AUTH_MODE: 'mock' }), {});
    expect(c.authMode).toBe('cognito');
    expect(configProblems(c)).toHaveLength(4);
  });
});
