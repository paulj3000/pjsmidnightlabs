/**
 * Capacity measurement and evaluation of synthesized CloudFormation templates (pure functions, no I/O).
 * Used by scripts/infra_capacity.ts (CI gate, reports) and amplify/capacity/*.test.ts.
 */
import type { CfnTemplate, SynthesizedStack } from './synth';

// ---------------------------------------------------------------- configuration types

export interface LimitDef {
  value: number;
  /** fixed: cannot be raised; adjustable: can be raised per API / per account (set account_override when raised). */
  kind: 'fixed' | 'adjustable';
  /** Raised quota granted for this account (adjustable limits only); null = AWS default applies. */
  account_override?: number | null;
  unit?: string;
  description: string;
  source: string;
  retrieved: string;
  verification: 'verified' | 'unverified';
  note?: string;
}

export interface LimitsFile {
  limits: Record<string, LimitDef>;
}

export interface Thresholds {
  warn: number;
  high: number;
  block: number;
}

export interface BaselineException {
  stack: string;
  /** Metric key, e.g. "resources" or "routes". */
  metric: string;
  /** API name for API metrics (e.g. "HttpApi"). */
  api?: string;
  /** Highest allowed value: the value when the exception was recorded. Growth beyond it fails. */
  max: number;
  reason: string;
  owner_decision_ref: string;
  /** Release from which the exception no longer applies (e.g. "v0.6"). */
  expires: string;
}

export interface BaselineFile {
  /** Release these settings belong to; exceptions whose `expires` <= release are expired. */
  release: string;
  exceptions: BaselineException[];
}

export type Status = 'ok' | 'warn' | 'high' | 'block' | 'baseline_exception';

export interface Item {
  scope: 'stack' | 'api' | 'lambda' | 'hierarchy';
  stack: string;
  /** API name, function name or "" */
  subject: string;
  metric: string;
  value: number;
  limitKey: string;
  limit: number;
  limitKind: 'fixed' | 'adjustable';
  percent: number;
  remaining: number;
  status: Status;
  /** Reasons this item fails the gate (empty = passes). */
  failures: string[];
  baseline?: { max: number; expires: string };
}

// ---------------------------------------------------------------- measurement

/** Strip CDK's 8-hex-digit logical-id hash suffix ("PmlHttpApi3258DEFE" -> "PmlHttpApi"). */
export function stripHash(logicalId: string): string {
  return logicalId.replace(/[0-9A-F]{8}$/, '');
}

function refId(value: unknown): string | undefined {
  if (value && typeof value === 'object' && 'Ref' in (value as Record<string, unknown>)) {
    return String((value as { Ref: unknown }).Ref);
  }
  return undefined;
}

export interface ApiMeasure {
  stack: string;
  /** Logical id without hash and without the construct prefix of its owner ("HttpApi", "RealtimeApi", "AiHttpApi"). */
  name: string;
  logicalId: string;
  protocol: 'HTTP' | 'WEBSOCKET';
  routes: number;
  integrations: number;
  authorizers: number;
  stages: number;
  accessLogFormatBytes: number;
}

/** Construct prefixes owning the APIs (construct ids 'Pml' and 'Ai'); stripped so names match baseline entries. */
const OWNER_PREFIXES = ['Pml', 'Ai'];

export function apiName(logicalId: string): string {
  const base = stripHash(logicalId);
  for (const p of OWNER_PREFIXES) {
    if (base.startsWith(p) && base.length > p.length && /[A-Z]/.test(base[p.length])) return base.slice(p.length);
  }
  return base;
}

export function measureApis(stack: string, template: CfnTemplate): ApiMeasure[] {
  const resources = template.Resources ?? {};
  const apis = new Map<string, ApiMeasure>();
  for (const [id, r] of Object.entries(resources)) {
    if (r.Type !== 'AWS::ApiGatewayV2::Api') continue;
    apis.set(id, {
      stack,
      name: apiName(id),
      logicalId: id,
      protocol: (r.Properties?.ProtocolType as 'HTTP' | 'WEBSOCKET') ?? 'HTTP',
      routes: 0,
      integrations: 0,
      authorizers: 0,
      stages: 0,
      accessLogFormatBytes: 0,
    });
  }
  const counter: Record<string, keyof ApiMeasure> = {
    'AWS::ApiGatewayV2::Route': 'routes',
    'AWS::ApiGatewayV2::Integration': 'integrations',
    'AWS::ApiGatewayV2::Authorizer': 'authorizers',
    'AWS::ApiGatewayV2::Stage': 'stages',
  };
  for (const r of Object.values(resources)) {
    const key = counter[r.Type];
    if (!key) continue;
    const api = apis.get(refId(r.Properties?.ApiId) ?? '');
    if (!api) continue; // an API imported from another stack would be counted where it is defined
    (api[key] as number) += 1;
    if (r.Type === 'AWS::ApiGatewayV2::Stage') {
      const fmt = (r.Properties?.AccessLogSettings as { Format?: unknown } | undefined)?.Format;
      if (typeof fmt === 'string')
        api.accessLogFormatBytes = Math.max(api.accessLogFormatBytes, Buffer.byteLength(fmt));
    }
  }
  return [...apis.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/** Placeholder length for a value CloudFormation resolves at deploy time (Ref/GetAtt/ImportValue/Sub). */
export const TOKEN_ESTIMATE_BYTES = 128;

/** Deploy-time size estimate of a template value: literals as-is, intrinsics as TOKEN_ESTIMATE_BYTES, joins summed. */
export function estimateValueBytes(value: unknown): number {
  if (typeof value === 'string') return Buffer.byteLength(value);
  if (typeof value === 'number' || typeof value === 'boolean') return String(value).length;
  if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>;
    if (Array.isArray(obj['Fn::Join'])) {
      const [sep, parts] = obj['Fn::Join'] as [string, unknown[]];
      if (Array.isArray(parts)) {
        return (
          parts.reduce<number>((n, p) => n + estimateValueBytes(p), 0) + sep.length * Math.max(0, parts.length - 1)
        );
      }
    }
    return TOKEN_ESTIMATE_BYTES;
  }
  return 0;
}

export interface LambdaEnvMeasure {
  stack: string;
  /** Logical id without hash. */
  name: string;
  variables: number;
  /** Estimated aggregate bytes of keys + values (deploy-time values estimated, see estimateValueBytes). */
  bytes: number;
}

export function measureLambdaEnvironments(stack: string, template: CfnTemplate): LambdaEnvMeasure[] {
  const out: LambdaEnvMeasure[] = [];
  for (const [id, r] of Object.entries(template.Resources ?? {})) {
    if (r.Type !== 'AWS::Lambda::Function') continue;
    const vars = ((r.Properties?.Environment as { Variables?: Record<string, unknown> } | undefined)?.Variables ??
      {}) as Record<string, unknown>;
    const bytes = Object.entries(vars).reduce((n, [k, v]) => n + Buffer.byteLength(k) + estimateValueBytes(v), 0);
    out.push({ stack, name: stripHash(id), variables: Object.keys(vars).length, bytes });
  }
  return out.sort((a, b) => b.bytes - a.bytes || a.name.localeCompare(b.name));
}

export interface StackMeasure {
  stack: string;
  resources: number;
  outputs: number;
  parameters: number;
  mappings: number;
  templateBytes: number;
  maxLogicalIdLength: number;
  maxOutputNameLength: number;
  maxParameterNameLength: number;
}

export function measureStack(s: SynthesizedStack): StackMeasure {
  const t = s.template;
  const keys = (o?: Record<string, unknown>) => Object.keys(o ?? {});
  const maxLen = (k: string[]) => k.reduce((m, x) => Math.max(m, x.length), 0);
  return {
    stack: s.name,
    resources: keys(t.Resources).length,
    outputs: keys(t.Outputs).length,
    parameters: keys(t.Parameters).length,
    mappings: keys(t.Mappings).length,
    templateBytes: s.bytes,
    maxLogicalIdLength: maxLen(keys(t.Resources)),
    maxOutputNameLength: maxLen(keys(t.Outputs)),
    maxParameterNameLength: maxLen(keys(t.Parameters)),
  };
}

// ---------------------------------------------------------------- evaluation

export function effectiveLimit(def: LimitDef): number {
  return def.kind === 'adjustable' && typeof def.account_override === 'number' ? def.account_override : def.value;
}

/** "v0.6" -> [0, 6]; compares release labels. */
export function compareRelease(a: string, b: string): number {
  const pa = a.replace(/^v/, '').split('.').map(Number);
  const pb = b.replace(/^v/, '').split('.').map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] ?? 0) - (pb[i] ?? 0);
    if (d) return d;
  }
  return 0;
}

export function findException(
  baseline: BaselineFile,
  stack: string,
  metric: string,
  subject: string,
): BaselineException | undefined {
  return baseline.exceptions.find((e) => e.stack === stack && e.metric === metric && (e.api ?? '') === (subject ?? ''));
}

export function evaluateItem(
  base: Omit<Item, 'limit' | 'limitKind' | 'percent' | 'remaining' | 'status' | 'failures' | 'baseline'>,
  limits: LimitsFile,
  thresholds: Thresholds,
  baseline: BaselineFile,
  /**
   * gate: thresholds set the status and the block threshold fails (unless a baseline exception covers it);
   * status: thresholds set the status only; limit: no thresholds. The AWS limit itself always fails.
   */
  mode: 'gate' | 'status' | 'limit' = 'gate',
): Item {
  const def = limits.limits[base.limitKey];
  if (!def) throw new Error(`unknown limit ${base.limitKey}`);
  const limit = effectiveLimit(def);
  const percent = Math.round((base.value / limit) * 1000) / 10;
  const failures: string[] = [];
  let status: Status = 'ok';
  if (mode !== 'limit') {
    if (percent >= thresholds.block) status = 'block';
    else if (percent >= thresholds.high) status = 'high';
    else if (percent >= thresholds.warn) status = 'warn';
  }
  let applied: Item['baseline'];
  if (status === 'block' && mode === 'gate') {
    const ex = findException(baseline, base.stack, base.metric, base.subject);
    const expired = ex ? compareRelease(baseline.release, ex.expires) >= 0 : false;
    if (ex && !expired) {
      applied = { max: ex.max, expires: ex.expires };
      if (base.value <= ex.max) status = 'baseline_exception';
      else
        failures.push(
          `grew beyond its baseline exception (${base.value} > ${ex.max}); growth is blocked above ${thresholds.block}%`,
        );
    } else if (ex && expired) {
      failures.push(
        `baseline exception expired at ${ex.expires}; ${percent}% is at or above the ${thresholds.block}% block threshold`,
      );
    } else {
      failures.push(
        `${percent}% is at or above the ${thresholds.block}% block threshold and has no baseline exception`,
      );
    }
  }
  if (base.value > limit) {
    failures.push(`exceeds the ${def.kind} AWS limit (${base.value} > ${limit})`);
  }
  return {
    ...base,
    limit,
    limitKind: def.kind,
    percent,
    remaining: limit - base.value,
    status,
    failures,
    ...(applied ? { baseline: applied } : {}),
  };
}

export interface ScenarioEvaluation {
  name: string;
  description: string;
  items: Item[];
  apis: ApiMeasure[];
  stacks: StackMeasure[];
  lambdas: LambdaEnvMeasure[];
}

/** Every check for one synthesized backend. `stacks` excludes nothing: root, auth, pml, ai, ... */
export function evaluateScenario(
  name: string,
  description: string,
  stacks: SynthesizedStack[],
  limits: LimitsFile,
  thresholds: Thresholds,
  baseline: BaselineFile,
): ScenarioEvaluation {
  const items: Item[] = [];
  const stackMeasures = stacks.map(measureStack).sort((a, b) => a.stack.localeCompare(b.stack));
  const ev = (b: Parameters<typeof evaluateItem>[0], mode: 'gate' | 'status' | 'limit' = 'gate') =>
    items.push(evaluateItem(b, limits, thresholds, baseline, mode));
  for (const m of stackMeasures) {
    const base = { scope: 'stack' as const, stack: m.stack, subject: '' };
    ev({ ...base, metric: 'resources', value: m.resources, limitKey: 'cfn.resources_per_template' });
    ev({ ...base, metric: 'outputs', value: m.outputs, limitKey: 'cfn.outputs_per_template' });
    ev({ ...base, metric: 'parameters', value: m.parameters, limitKey: 'cfn.parameters_per_template' });
    ev({ ...base, metric: 'mappings', value: m.mappings, limitKey: 'cfn.mappings_per_template' });
    ev({ ...base, metric: 'template_bytes', value: m.templateBytes, limitKey: 'cfn.template_body_bytes_s3' });
    ev(
      { ...base, metric: 'max_logical_id_length', value: m.maxLogicalIdLength, limitKey: 'cfn.resource_name_length' },
      'limit',
    );
    ev(
      { ...base, metric: 'max_output_name_length', value: m.maxOutputNameLength, limitKey: 'cfn.output_name_length' },
      'limit',
    );
    ev(
      {
        ...base,
        metric: 'max_parameter_name_length',
        value: m.maxParameterNameLength,
        limitKey: 'cfn.parameter_name_length',
      },
      'limit',
    );
  }
  const total = stackMeasures.reduce((n, m) => n + m.resources, 0);
  ev({
    scope: 'hierarchy',
    stack: 'all',
    subject: '',
    metric: 'resources_per_operation',
    value: total,
    limitKey: 'cfn.nested_stack_resources_per_operation',
  });
  const apis = stacks.flatMap((s) => measureApis(s.name, s.template));
  for (const a of apis) {
    const p = a.protocol === 'WEBSOCKET' ? 'apigw.websocket' : 'apigw.http';
    const base = { scope: 'api' as const, stack: a.stack, subject: a.name };
    ev({ ...base, metric: 'routes', value: a.routes, limitKey: `${p}.routes_per_api` });
    ev({ ...base, metric: 'integrations', value: a.integrations, limitKey: `${p}.integrations_per_api` });
    ev({ ...base, metric: 'authorizers', value: a.authorizers, limitKey: `${p}.authorizers_per_api` });
    ev({ ...base, metric: 'stages', value: a.stages, limitKey: `${p}.stages_per_api` });
    ev(
      {
        ...base,
        metric: 'access_log_format_bytes',
        value: a.accessLogFormatBytes,
        limitKey: 'apigw.access_log_template_bytes',
      },
      'limit',
    );
  }
  const lambdas = stacks
    .flatMap((s) => measureLambdaEnvironments(s.name, s.template))
    .sort((a, b) => b.bytes - a.bytes || a.name.localeCompare(b.name));
  for (const l of lambdas) {
    ev(
      {
        scope: 'lambda',
        stack: l.stack,
        subject: l.name,
        metric: 'environment_bytes',
        value: l.bytes,
        limitKey: 'lambda.environment_bytes',
      },
      // Environment size is reported against the thresholds, but only the fixed 4 KB limit itself fails.
      'status',
    );
  }
  return { name, description, items, apis, stacks: stackMeasures, lambdas };
}

export function failuresOf(evals: ScenarioEvaluation[]): string[] {
  return evals.flatMap((e) =>
    e.items.flatMap((i) =>
      i.failures.map((f) => `[${e.name}] ${i.stack}${i.subject ? `/${i.subject}` : ''} ${i.metric}=${i.value}: ${f}`),
    ),
  );
}
