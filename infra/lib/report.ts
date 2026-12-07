/**
 * Capacity report rendering: report.json (machine), report.md (human) and backend/readiness/infra_capacity.json
 * (the subset the readiness page shows to platform operators). Deterministic for a given input and `meta`.
 */
import type { Item, ScenarioEvaluation, Status, Thresholds } from './capacity';
import { failuresOf } from './capacity';

export interface Scenario {
  name: string;
  description: string;
  env: Record<string, string>;
}

/** Synthesis scenarios. Env values are example placeholders (no real account data); only their names are reported. */
export const SCENARIOS: Scenario[] = [
  {
    name: 'production',
    description:
      'Production branch (main) with an alarm e-mail; optional features at their defaults (AI off, SES email off).',
    env: { AWS_BRANCH: 'main', AWS_APP_ID: 'd1963zeeaondu0', PML_ALARM_EMAIL: 'ops@example.com' },
  },
  {
    name: 'worst_case',
    description:
      'Production with every optional feature on: SES email notifications, AI enabled, Bedrock permissions, scheduled AI reports.',
    env: {
      AWS_BRANCH: 'main',
      AWS_APP_ID: 'd1963zeeaondu0',
      PML_ALARM_EMAIL: 'ops@example.com',
      PML_EMAIL_SENDER: 'notifications@example.com',
      PML_EMAIL_IDENTITY_ARN: 'arn:aws:ses:us-west-1:123456789012:identity/example.com',
      PML_AI_ENABLED: 'true',
      PML_AI_BEDROCK_ENABLED: 'true',
      PML_AI_SCHEDULED_REPORTS_ENABLED: 'true',
    },
  },
];

/** The scenario shown on the readiness page. */
export const READINESS_SCENARIO = 'production';

export interface Meta {
  generated_at: string;
  git_sha: string | null;
}

const STATUS_RANK: Record<Status, number> = { ok: 0, warn: 1, high: 2, baseline_exception: 3, block: 4 };

function itemJson(i: Item): Record<string, unknown> {
  return {
    scope: i.scope,
    stack: i.stack,
    ...(i.subject ? { subject: i.subject } : {}),
    metric: i.metric,
    value: i.value,
    limit: i.limit,
    limit_key: i.limitKey,
    limit_kind: i.limitKind,
    percent: i.percent,
    remaining: i.remaining,
    status: i.status,
    ...(i.baseline ? { baseline: i.baseline } : {}),
    ...(i.failures.length ? { failures: i.failures } : {}),
  };
}

export function buildReport(
  meta: Meta,
  evals: ScenarioEvaluation[],
  thresholds: Thresholds,
  release: string,
): Record<string, unknown> {
  const failures = failuresOf(evals);
  return {
    schema: 1,
    source: 'synthesized',
    generated_at: meta.generated_at,
    git_sha: meta.git_sha,
    note: 'Counts come from synthesizing amplify/backend.ts (the templates Amplify deploys), not from AWS. Deployed counts can differ if the deployed commit or build settings differ.',
    release,
    thresholds: { warn: thresholds.warn, high: thresholds.high, block: thresholds.block },
    status: failures.length ? 'fail' : 'pass',
    failures,
    scenarios: evals.map((e) => {
      const scen = SCENARIOS.find((s) => s.name === e.name);
      return {
        name: e.name,
        description: e.description,
        build_settings: scen ? Object.keys(scen.env).sort() : [],
        stacks: e.stacks.map((m) => ({
          stack: m.stack,
          resources: m.resources,
          outputs: m.outputs,
          parameters: m.parameters,
          mappings: m.mappings,
          template_bytes: m.templateBytes,
        })),
        apis: e.apis.map((a) => ({
          stack: a.stack,
          name: a.name,
          protocol: a.protocol,
          routes: a.routes,
          integrations: a.integrations,
          authorizers: a.authorizers,
          stages: a.stages,
        })),
        lambda_environments: e.lambdas.map((l) => ({
          stack: l.stack,
          name: l.name,
          variables: l.variables,
          bytes: l.bytes,
        })),
        items: e.items.map(itemJson),
      };
    }),
  };
}

function find(e: ScenarioEvaluation, stack: string, subject: string, metric: string): Item | undefined {
  return e.items.find((i) => i.stack === stack && i.subject === subject && i.metric === metric);
}

/** Subset for backend/readiness (schema read by backend/readiness/service.py): no ARNs, URLs or account ids. */
export function buildReadiness(
  meta: Meta,
  evals: ScenarioEvaluation[],
  thresholds: Thresholds,
): Record<string, unknown> {
  const e = evals.find((x) => x.name === READINESS_SCENARIO) ?? evals[0];
  const worst = evals.find((x) => x.name !== e.name);
  return {
    schema: 1,
    source: 'synthesized',
    generated_at: meta.generated_at,
    git_sha: meta.git_sha,
    scenario: e.name,
    thresholds: { warn: thresholds.warn, high: thresholds.high, block: thresholds.block },
    stacks: e.stacks
      .filter((m) => m.stack !== 'root')
      .map((m) => {
        const i = find(e, m.stack, '', 'resources')!;
        return { name: m.stack, resources: i.value, limit: i.limit, percent: i.percent, status: i.status };
      }),
    apis: e.apis.map((a) => {
      const r = find(e, a.stack, a.name, 'routes')!;
      return {
        stack: a.stack,
        name: a.name,
        routes: a.routes,
        route_limit: r.limit,
        integrations: a.integrations,
        authorizers: a.authorizers,
        percent: r.percent,
        status: r.status,
        limit_adjustable: r.limitKind === 'adjustable',
      };
    }),
    lambda_env: e.items
      .filter((i) => i.scope === 'lambda' && STATUS_RANK[i.status] > 0)
      .map((i) => ({
        stack: i.stack,
        name: i.subject,
        bytes: i.value,
        limit: i.limit,
        percent: i.percent,
        status: i.status,
      })),
    ...(worst
      ? {
          worst_case: {
            scenario: worst.name,
            stacks: worst.stacks
              .filter((m) => m.stack !== 'root')
              .map((m) => {
                const i = find(worst, m.stack, '', 'resources')!;
                return { name: m.stack, resources: i.value, limit: i.limit, percent: i.percent, status: i.status };
              }),
          },
        }
      : {}),
  };
}

const ICON: Record<Status, string> = {
  ok: 'ok',
  warn: 'WARN',
  high: 'HIGH',
  block: 'BLOCK',
  baseline_exception: 'BASELINE',
};

export function buildMarkdown(
  meta: Meta,
  evals: ScenarioEvaluation[],
  thresholds: Thresholds,
  release: string,
): string {
  const failures = failuresOf(evals);
  const L: string[] = [];
  L.push('# Infrastructure capacity report', '');
  L.push(
    `Generated ${meta.generated_at} from commit ${meta.git_sha ?? 'unknown'} by \`npm run infra:capacity -- --write\`. ` +
      'Source: **synthesized** templates of `amplify/backend.ts` (what Amplify deploys), not measured from AWS.',
    '',
  );
  L.push(
    `Release ${release}. Thresholds: warn ${thresholds.warn}%, high ${thresholds.high}%, block ${thresholds.block}% ` +
      '(`infra/capacity/thresholds.json`). Limits and sources: `infra/capacity/limits.json`. ' +
      'Baseline exceptions: `infra/capacity/baseline.json`.',
    '',
  );
  L.push(`**Gate: ${failures.length ? 'FAIL' : 'PASS'}**`, '');
  for (const f of failures) L.push(`- ${f}`);
  if (failures.length) L.push('');
  for (const e of evals) {
    L.push(`## Scenario \`${e.name}\``, '', e.description, '');
    L.push('### CloudFormation templates', '');
    L.push(
      '| Stack | Resources | % of limit | Remaining | Status | Outputs | Parameters | Mappings | Template bytes |',
    );
    L.push('| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |');
    for (const m of e.stacks) {
      const r = find(e, m.stack, '', 'resources')!;
      const b = r.baseline ? ` (baseline max ${r.baseline.max}, expires ${r.baseline.expires})` : '';
      L.push(
        `| ${m.stack} | ${m.resources} / ${r.limit} | ${r.percent}% | ${r.remaining} | ${ICON[r.status]}${b} | ` +
          `${m.outputs} / 200 | ${m.parameters} / 200 | ${m.mappings} / 200 | ${m.templateBytes} |`,
      );
    }
    const h = e.items.find((i) => i.scope === 'hierarchy')!;
    L.push(
      '',
      `All templates together: ${h.value} resources (${h.percent}% of the ${h.limit} resources one nested-stack operation may touch).`,
      '',
    );
    L.push('### APIs', '');
    L.push('| Stack | API | Protocol | Routes | % | Status | Integrations | Authorizers | Stages | Route limit |');
    L.push('| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | --- |');
    for (const a of e.apis) {
      const r = find(e, a.stack, a.name, 'routes')!;
      const i = find(e, a.stack, a.name, 'integrations')!;
      const au = find(e, a.stack, a.name, 'authorizers')!;
      const b = r.baseline ? ` (baseline max ${r.baseline.max})` : '';
      L.push(
        `| ${a.stack} | ${a.name} | ${a.protocol} | ${a.routes} / ${r.limit} | ${r.percent}% | ${ICON[r.status]}${b} | ` +
          `${a.integrations} / ${i.limit} (${i.limitKind}) | ${a.authorizers} / ${au.limit} | ${a.stages} | ${r.limitKind} |`,
      );
    }
    L.push('', '### Lambda environment size (4 KB fixed limit, largest first)', '');
    L.push('| Stack | Function | Variables | Estimated bytes | % | Status |');
    L.push('| --- | --- | ---: | ---: | ---: | --- |');
    for (const l of e.lambdas.slice(0, 6)) {
      const it = find(e, l.stack, l.name, 'environment_bytes')!;
      L.push(`| ${l.stack} | ${l.name} | ${l.variables} | ${l.bytes} | ${it.percent}% | ${ICON[it.status]} |`);
    }
    L.push('', 'Deploy-time values (table names, queue URLs, ARNs) are estimated at 128 bytes each.', '');
  }
  return L.join('\n');
}
