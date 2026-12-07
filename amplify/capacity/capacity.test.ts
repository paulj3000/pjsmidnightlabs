import { describe, expect, it } from 'vitest';
import type { BaselineFile, LimitsFile, Thresholds } from '../../infra/lib/capacity';
import {
  apiName,
  compareRelease,
  effectiveLimit,
  estimateValueBytes,
  evaluateItem,
  evaluateScenario,
  failuresOf,
  measureApis,
  measureLambdaEnvironments,
} from '../../infra/lib/capacity';
import { diffStack, guardFailures } from '../../infra/lib/diff';
import type { CfnTemplate, SynthesizedStack } from '../../infra/lib/synth';
import { loadConfig } from '../../infra/lib/run';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const T: Thresholds = { warn: 70, high: 80, block: 90 };
const LIMITS: LimitsFile = {
  limits: {
    fixed500: { value: 500, kind: 'fixed', description: '', source: '', retrieved: '', verification: 'verified' },
    adj300: {
      value: 300,
      kind: 'adjustable',
      account_override: null,
      description: '',
      source: '',
      retrieved: '',
      verification: 'verified',
    },
  },
};
const BASE: BaselineFile = {
  release: 'v0.5.2',
  exceptions: [
    { stack: 'pml', metric: 'resources', max: 470, reason: 'r', owner_decision_ref: 'o', expires: 'v0.6' },
    { stack: 'pml', metric: 'routes', api: 'HttpApi', max: 271, reason: 'r', owner_decision_ref: 'o', expires: 'v0.6' },
  ],
};
const item = (stack: string, metric: string, value: number, limitKey = 'fixed500', subject = '') =>
  evaluateItem({ scope: 'stack', stack, subject, metric, value, limitKey }, LIMITS, T, BASE);

describe('capacity thresholds', () => {
  it('classifies ok / warn / high / block by percent of the limit', () => {
    expect(item('ai', 'resources', 349).status).toBe('ok');
    expect(item('ai', 'resources', 350).status).toBe('warn');
    expect(item('ai', 'resources', 400).status).toBe('high');
    const blocked = item('ai', 'resources', 450);
    expect(blocked.status).toBe('block');
    expect(blocked.failures[0]).toMatch(/no baseline exception/);
    expect(blocked).toMatchObject({ percent: 90, remaining: 50, limitKind: 'fixed' });
  });

  it('allows over-threshold baseline items up to their recorded value and fails any growth', () => {
    const at = item('pml', 'resources', 470);
    expect(at.status).toBe('baseline_exception');
    expect(at.failures).toEqual([]);
    expect(item('pml', 'resources', 461).failures).toEqual([]);
    expect(item('pml', 'resources', 471).failures[0]).toMatch(/grew beyond its baseline exception \(471 > 470\)/);
    // The exception is per stack and metric (and API): it never covers another stack.
    expect(item('ai', 'resources', 470).failures[0]).toMatch(/no baseline exception/);
    expect(item('pml', 'routes', 271, 'adj300', 'HttpApi').failures).toEqual([]);
    expect(item('pml', 'routes', 272, 'adj300', 'HttpApi').failures).toHaveLength(1);
    expect(item('pml', 'routes', 271, 'adj300', 'OtherApi').failures).toHaveLength(1);
  });

  it('stops applying baseline exceptions at their expiry release', () => {
    const expired = evaluateItem(
      { scope: 'stack', stack: 'pml', subject: '', metric: 'resources', value: 461, limitKey: 'fixed500' },
      LIMITS,
      T,
      { ...BASE, release: 'v0.6' },
    );
    expect(expired.failures[0]).toMatch(/expired at v0.6/);
    expect(compareRelease('v0.5.2', 'v0.6')).toBeLessThan(0);
    expect(compareRelease('v0.6.0', 'v0.6')).toBe(0);
  });

  it('always fails when an AWS limit is exceeded, even under a baseline exception', () => {
    const big: BaselineFile = { ...BASE, exceptions: [{ ...BASE.exceptions[0], max: 600 }] };
    const over = evaluateItem(
      { scope: 'stack', stack: 'pml', subject: '', metric: 'resources', value: 501, limitKey: 'fixed500' },
      LIMITS,
      T,
      big,
    );
    expect(over.failures.some((f) => /exceeds the fixed AWS limit \(501 > 500\)/.test(f))).toBe(true);
  });

  it('uses the account override of adjustable limits, never of fixed ones', () => {
    expect(effectiveLimit({ ...LIMITS.limits.adj300, account_override: 400 })).toBe(400);
    expect(effectiveLimit({ ...LIMITS.limits.fixed500, account_override: 900 })).toBe(500);
    const raised: LimitsFile = {
      limits: { ...LIMITS.limits, adj300: { ...LIMITS.limits.adj300, account_override: 400 } },
    };
    const r = evaluateItem(
      { scope: 'api', stack: 'ai', subject: 'X', metric: 'routes', value: 290, limitKey: 'adj300' },
      raised,
      T,
      BASE,
    );
    expect(r).toMatchObject({ limit: 400, status: 'warn', failures: [] });
  });

  it('reads thresholds and limits from configuration, with verified official sources', () => {
    const cfg = loadConfig(REPO);
    expect(cfg.thresholds).toMatchObject({ warn: 70, high: 80, block: 90 });
    const l = cfg.limits.limits;
    expect(l['cfn.resources_per_template']).toMatchObject({ value: 500, kind: 'fixed' });
    expect(l['apigw.http.routes_per_api']).toMatchObject({ value: 300, kind: 'adjustable', account_override: null });
    expect(l['apigw.http.integrations_per_api']).toMatchObject({ value: 300, kind: 'fixed' });
    expect(l['lambda.environment_bytes']).toMatchObject({ value: 4096, kind: 'fixed' });
    for (const def of Object.values(l)) {
      expect(def.source).toMatch(/^https:\/\/docs\.aws\.amazon\.com\//);
      expect(def.retrieved).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      if (def.kind === 'adjustable') expect(def).toHaveProperty('account_override');
    }
    for (const e of cfg.baseline.exceptions) {
      expect(e.stack).toBe('pml');
      expect(e.expires).toBe('v0.6');
      expect(e.reason.length).toBeGreaterThan(20);
    }
  });
});

describe('capacity measurement', () => {
  const tpl: CfnTemplate = {
    Resources: {
      PmlHttpApi3258DEFE: { Type: 'AWS::ApiGatewayV2::Api', Properties: { ProtocolType: 'HTTP' } },
      R1: { Type: 'AWS::ApiGatewayV2::Route', Properties: { ApiId: { Ref: 'PmlHttpApi3258DEFE' } } },
      R2: { Type: 'AWS::ApiGatewayV2::Route', Properties: { ApiId: { Ref: 'PmlHttpApi3258DEFE' } } },
      I1: { Type: 'AWS::ApiGatewayV2::Integration', Properties: { ApiId: { Ref: 'PmlHttpApi3258DEFE' } } },
      A1: { Type: 'AWS::ApiGatewayV2::Authorizer', Properties: { ApiId: { Ref: 'PmlHttpApi3258DEFE' } } },
      Fn: {
        Type: 'AWS::Lambda::Function',
        Properties: {
          Environment: { Variables: { A: 'xyz', B: { Ref: 'Q' }, C: { 'Fn::Join': ['', ['ab', { Ref: 'X' }]] } } },
        },
      },
    },
  };

  it('counts routes, integrations and authorizers per API', () => {
    expect(measureApis('pml', tpl)).toEqual([
      expect.objectContaining({ name: 'HttpApi', routes: 2, integrations: 1, authorizers: 1, protocol: 'HTTP' }),
    ]);
    expect(apiName('AiAiHttpApiABCDEF12')).toBe('AiHttpApi');
    expect(apiName('PmlRealtimeApiE81EDCD6')).toBe('RealtimeApi');
  });

  it('estimates Lambda environment size with deploy-time values at 128 bytes', () => {
    expect(estimateValueBytes({ Ref: 'X' })).toBe(128);
    expect(estimateValueBytes({ 'Fn::Join': ['', ['ab', { Ref: 'X' }]] })).toBe(130);
    expect(measureLambdaEnvironments('pml', tpl)[0]).toMatchObject({ variables: 3, bytes: 1 + 3 + 1 + 128 + 1 + 130 });
  });

  it('fails the scenario when a Lambda environment exceeds 4 KB, but only warns near it', () => {
    const limits = loadConfig(REPO).limits;
    const env = (n: number): SynthesizedStack => ({
      name: 'x',
      logicalId: '',
      bytes: 10,
      template: {
        Resources: {
          F: { Type: 'AWS::Lambda::Function', Properties: { Environment: { Variables: { K: 'v'.repeat(n) } } } },
        },
      },
    });
    expect(failuresOf([evaluateScenario('s', '', [env(3900)], limits, T, BASE)])).toEqual([]);
    expect(failuresOf([evaluateScenario('s', '', [env(4200)], limits, T, BASE)])[0]).toMatch(
      /environment_bytes=4201: exceeds the fixed AWS limit/,
    );
  });
});

describe('template diff guard', () => {
  const table = (props: Record<string, unknown> = {}) => ({
    Type: 'AWS::DynamoDB::Table',
    Properties: { TableName: 'pml-platform', KeySchema: [{ AttributeName: 'pk', KeyType: 'HASH' }], ...props },
    DeletionPolicy: 'Retain',
  });
  const base: CfnTemplate = {
    Resources: { T: table(), F: { Type: 'AWS::Lambda::Function', Properties: { Code: 'a' } } },
  };

  it('passes additive changes and in-place updates', () => {
    const head: CfnTemplate = {
      Resources: {
        ...base.Resources,
        F: { Type: 'AWS::Lambda::Function', Properties: { Code: 'b' } },
        N: { Type: 'AWS::SQS::Queue' },
      },
      Outputs: { New: { Value: 'x' } },
    };
    const d = diffStack('pml', base, head);
    expect(guardFailures([d])).toEqual([]);
    expect(d.resources.map((r) => `${r.kind}:${r.logicalId}`)).toEqual(['update:F', 'create:N']);
    expect(d.sections).toEqual([{ stack: 'pml', section: 'Outputs', name: 'New', kind: 'create' }]);
  });

  it('fails stateful deletions, type changes, replacement-triggering changes and dropped Retain policies', () => {
    expect(guardFailures([diffStack('pml', base, { Resources: { F: base.Resources!.F } })])[0].failure).toMatch(
      /deletes stateful/,
    );
    expect(
      guardFailures([
        diffStack('pml', base, {
          Resources: { ...base.Resources, T: { ...table(), Type: 'AWS::DynamoDB::GlobalTable' } },
        }),
      ])[0].failure,
    ).toMatch(/changes the type/);
    expect(
      guardFailures([
        diffStack('pml', base, { Resources: { ...base.Resources, T: table({ TableName: 'renamed' }) } }),
      ])[0].failure,
    ).toMatch(/replacement-triggering Properties.TableName/);
    expect(
      guardFailures([
        diffStack('pml', base, { Resources: { ...base.Resources, T: { ...table(), DeletionPolicy: 'Delete' } } }),
      ])[0].failure,
    ).toMatch(/Retain/);
    // In-place property changes of stateful resources are reported but allowed.
    const ttl = diffStack('pml', base, { Resources: { ...base.Resources, T: table({ TimeToLiveSpecification: {} }) } });
    expect(guardFailures([ttl])).toEqual([]);
    expect(ttl.resources[0]).toMatchObject({ kind: 'update', stateful: true });
  });

  it('honours the allowlist only for the listed resource', () => {
    const head: CfnTemplate = { Resources: { F: base.Resources!.F } };
    const d = diffStack('pml', base, head, [{ stack: 'pml', logicalId: 'T', reason: 'owner approved' }]);
    expect(guardFailures([d])).toEqual([]);
    expect(d.resources[0].allowlisted).toBe('owner approved');
    expect(guardFailures([diffStack('pml', base, head, [{ stack: 'ai', logicalId: 'T', reason: 'x' }])])).toHaveLength(
      1,
    );
  });

  it('treats a whole new stack as creates and a removed nested stack as a stateful deletion', () => {
    expect(diffStack('ai', undefined, base).status).toBe('new');
    const root = { Resources: { pml90F951FF: { Type: 'AWS::CloudFormation::Stack', Properties: {} } } };
    expect(guardFailures([diffStack('root', root, { Resources: {} })])).toHaveLength(1);
  });
});
