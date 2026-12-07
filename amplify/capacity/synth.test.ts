/**
 * Checks against the REAL Amplify synthesis of amplify/backend.ts (the templates Amplify deploys): capacity gate,
 * committed reports up to date, nested-stack boundaries and dependency order, website outputs, operator group.
 * Slower than the other suites (one synthesis per capacity scenario, ~10 s each).
 */
import { mkdtempSync, rmSync } from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { ScenarioEvaluation } from '../../infra/lib/capacity';
import { failuresOf } from '../../infra/lib/capacity';
import { SCENARIOS } from '../../infra/lib/report';
import type { CapacityConfig } from '../../infra/lib/run';
import { READINESS_JSON, loadConfig, renderAll, staleFiles, synthAndEvaluate } from '../../infra/lib/run';
import type { SynthResult } from '../../infra/lib/synth';
import { synthBackend } from '../../infra/lib/synth';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SLOW = 240_000;

describe('capacity gate on the synthesized backend', () => {
  let config: CapacityConfig;
  let evals: ScenarioEvaluation[];
  beforeAll(() => {
    config = loadConfig(REPO);
    evals = synthAndEvaluate(REPO, config);
  }, SLOW);

  it('passes: no AWS limit exceeded, nothing above the block threshold beyond its baseline', () => {
    expect(failuresOf(evals)).toEqual([]);
    for (const e of evals) {
      const pml = e.items.find((i) => i.stack === 'pml' && i.metric === 'resources')!;
      expect(pml.status).toBe('baseline_exception');
      const ai = e.items.find((i) => i.stack === 'ai' && i.metric === 'resources')!;
      expect(ai.status).toBe('ok');
      const dash = e.items.find((i) => i.subject === 'PmlDashboardFunction' && i.metric === 'environment_bytes')!;
      expect(dash.value).toBeLessThanOrEqual(4096);
    }
  });

  it('keeps the committed reports (infra/capacity/report.*, backend/readiness/infra_capacity.json) up to date', () => {
    expect(staleFiles(REPO, evals, config), 'run: npm run infra:capacity -- --write').toEqual([]);
  });

  it('detects a stale report', () => {
    const tmp = mkdtempSync(path.join(os.tmpdir(), 'pml-stale-'));
    try {
      // An empty directory has no committed report: everything is stale.
      expect(staleFiles(tmp, evals, config)).toHaveLength(3);
      // A report rendered from other numbers differs from the fresh one.
      const meta = { generated_at: '2026-01-01T00:00:00.000Z', git_sha: null };
      const fresh = renderAll(meta, evals, config);
      const altered = evals.map((e) => ({ ...e, stacks: e.stacks.map((s) => ({ ...s, resources: s.resources + 1 })) }));
      expect(renderAll(meta, altered, config)).not.toEqual(fresh);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  });

  it('shows platform operators no ARNs, URLs or account ids in the readiness copy', () => {
    const readiness = renderAll({ generated_at: 'x', git_sha: null }, evals, config)[READINESS_JSON];
    expect(readiness).not.toMatch(/arn:|amazonaws|\d{12}|https?:\/\//);
    expect(JSON.parse(readiness)).toMatchObject({ schema: 1, source: 'synthesized', scenario: 'production' });
  });
});

describe('synthesized backend structure (production)', () => {
  let synth: SynthResult;
  let tmp: string;
  beforeAll(() => {
    tmp = mkdtempSync(path.join(os.tmpdir(), 'pml-synth-'));
    synth = synthBackend({ repoDir: REPO, outDir: tmp, env: SCENARIOS[0].env });
  }, SLOW);
  afterAll(() => rmSync(tmp, { recursive: true, force: true }));

  const text = (v: unknown) => JSON.stringify(v);

  it('deploys auth, pml and ai as nested stacks; ai depends on auth and pml, pml never on ai', () => {
    const root = synth.stacks.root.template.Resources!;
    const nested = Object.entries(root).filter(([, r]) => r.Type === 'AWS::CloudFormation::Stack');
    expect(nested.map(([id]) => id.replace(/[0-9A-F]{8}$/, '')).sort()).toEqual(['ai', 'auth', 'pml']);
    const refs = (id: string) =>
      nested
        .map(([o]) => o)
        .filter(
          (o) =>
            o !== id &&
            text(root[id].Properties)
              .concat(text(root[id].DependsOn ?? []))
              .includes(`"${o}"`),
        );
    const id = (n: string) => synth.stacks[n].logicalId;
    expect(refs(id('ai')).sort()).toEqual([id('auth'), id('pml')].sort());
    expect(refs(id('pml'))).toEqual([id('auth')]);
    expect(refs(id('auth'))).toEqual([]);
    expect(Object.keys(synth.stacks.pml.template.Parameters ?? {}).every((p) => /authNestedStack/.test(p))).toBe(true);
    expect(text(synth.stacks.pml.template)).not.toMatch(/ai_api\.|AiHttpApi|pjsmidnightlabs-ai-/);
  });

  it('adds the platform-operators group to the shared user pool (no new pool)', () => {
    const auth = synth.stacks.auth.template.Resources!;
    const groups = Object.values(auth).filter((r) => r.Type === 'AWS::Cognito::UserPoolGroup');
    expect(groups).toHaveLength(1);
    expect(groups[0].Properties).toMatchObject({ GroupName: 'platform-operators' });
    expect(String(groups[0].Properties!.Description)).toMatch(/platform infrastructure details/);
    expect(Object.values(auth).filter((r) => r.Type === 'AWS::Cognito::UserPool')).toHaveLength(1);
  });

  it('keeps custom.pml outputs unchanged and adds custom.services with the AI API URL', () => {
    const custom = synth.stacks.root.template.Outputs!.customOutputs as { Value: { 'Fn::Join': [string, unknown[]] } };
    const literal = custom.Value['Fn::Join'][1].filter((p) => typeof p === 'string').join('<token>');
    expect(literal.startsWith('{"custom":{"pml":{"api_url":"<token>","report_url":"<token>/v1/report",')).toBe(true);
    for (const key of ['api_url', 'report_url', 'github_webhook_url', 'qa_report_url', 'realtime_url']) {
      expect(literal).toContain(`"${key}":`);
    }
    const services = literal.slice(literal.indexOf('"services":'));
    for (const key of [
      'core_api_url',
      'reporting_url',
      'integrations_webhook_url',
      'qa_report_url',
      'orchestrator_api_url',
      'realtime_url',
      'ai_api_url',
    ]) {
      expect(services).toContain(`"${key}":`);
    }
    const aiPart = text(custom.Value).slice(text(custom.Value).indexOf('ai_api_url'));
    expect(aiPart).toMatch(new RegExp(`"${synth.stacks.ai.logicalId}"`));
  });
});
