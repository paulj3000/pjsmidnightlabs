import { describe, expect, it } from 'vitest';
import { configFromOutputs, type AmplifyOutputs } from '../amplifyOutputs';
import { buildConfig } from '../config';
import { buildServiceConfig, getServiceConfig } from './services';

const env = (vars: Partial<ImportMetaEnv>) => ({ MODE: 'production', ...vars }) as ImportMetaEnv;

const PML_ONLY: AmplifyOutputs = {
  custom: {
    pml: {
      api_url: 'https://pml.example.com/',
      report_url: 'https://pml.example.com/v1/report',
      realtime_url: 'wss://rt.example.com',
    },
  },
};

const WITH_SERVICES: AmplifyOutputs = {
  custom: {
    pml: PML_ONLY.custom!.pml,
    services: {
      core_api_url: 'https://core.example.com',
      reporting_url: 'https://report.example.com/v1/report',
      integrations_webhook_url: 'https://core.example.com/v1/github/webhook',
      qa_report_url: 'https://core.example.com/v1/qa/reports',
      orchestrator_api_url: 'https://core.example.com',
      realtime_url: 'wss://rt2.example.com',
      ai_api_url: 'https://ai.example.com/',
    },
  },
};

describe('service configuration precedence', () => {
  it('prefers custom.services over custom.pml over VITE_* variables', () => {
    const viteEnv = env({
      VITE_API_URL: 'https://vite.example.com',
      VITE_AI_API_URL: 'https://vite-ai.example.com',
      VITE_REALTIME_URL: 'wss://vite-rt.example.com',
    });
    const s = buildServiceConfig(viteEnv, configFromOutputs(WITH_SERVICES));
    expect(s).toEqual({
      coreApiUrl: 'https://core.example.com',
      reportingUrl: 'https://report.example.com/v1/report',
      integrationsWebhookUrl: 'https://core.example.com/v1/github/webhook',
      qaReportUrl: 'https://core.example.com/v1/qa/reports',
      orchestratorApiUrl: 'https://core.example.com',
      realtimeUrl: 'wss://rt2.example.com',
      aiApiUrl: 'https://ai.example.com',
    });
    const pml = buildServiceConfig(viteEnv, configFromOutputs(PML_ONLY));
    expect(pml.coreApiUrl).toBe('https://pml.example.com');
    expect(pml.realtimeUrl).toBe('wss://rt.example.com');
    // Not published by the pml outputs: the VITE_* fallback applies.
    expect(pml.aiApiUrl).toBe('https://vite-ai.example.com');
    const viteOnly = buildServiceConfig(viteEnv, configFromOutputs(undefined));
    expect(viteOnly.coreApiUrl).toBe('https://vite.example.com');
    expect(viteOnly.realtimeUrl).toBe('wss://vite-rt.example.com');
  });

  it('derives per-domain URLs from the core API exactly as before v0.5.2', () => {
    const s = buildServiceConfig(env({}), configFromOutputs(PML_ONLY));
    expect(s.reportingUrl).toBe('https://pml.example.com/v1/report');
    expect(s.integrationsWebhookUrl).toBe('https://pml.example.com/v1/github/webhook');
    expect(s.qaReportUrl).toBe('https://pml.example.com/v1/qa/reports');
    expect(s.orchestratorApiUrl).toBe('https://pml.example.com');
    const local = buildServiceConfig(env({ VITE_API_URL: 'http://127.0.0.1:8787/' }), {});
    expect(local.reportingUrl).toBe('http://127.0.0.1:8787/v1/report');
  });

  it('treats blank services values as absent', () => {
    const s = buildServiceConfig(
      env({}),
      configFromOutputs({
        custom: { pml: PML_ONLY.custom!.pml, services: { core_api_url: '  ', ai_api_url: '' } },
      }),
    );
    expect(s.coreApiUrl).toBe('https://pml.example.com');
    expect(s.aiApiUrl).toBeUndefined();
  });

  it('handles a missing AI API URL (AI shows as not configured)', () => {
    const s = buildServiceConfig(env({}), configFromOutputs(PML_ONLY));
    expect(s.aiApiUrl).toBeUndefined();
    expect('aiApiUrl' in s).toBe(false);
    expect(buildConfig(env({}), configFromOutputs(PML_ONLY)).services.aiApiUrl).toBeUndefined();
  });

  it('keeps AppConfig URLs in sync with the service configuration', () => {
    const c = buildConfig(env({}), configFromOutputs(WITH_SERVICES));
    expect(c.apiUrl).toBe(c.services.coreApiUrl);
    expect(c.reportApiUrl).toBe(c.services.reportingUrl);
    expect(c.realtimeUrl).toBe(c.services.realtimeUrl);
  });

  it('getServiceConfig returns a stable object for this build', () => {
    expect(getServiceConfig()).toBe(getServiceConfig());
    expect(typeof getServiceConfig().coreApiUrl).toBe('string');
  });
});
