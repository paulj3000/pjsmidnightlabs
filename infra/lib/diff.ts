/**
 * Template diff guard (pure functions): compares the synthesized templates of two commits stack by stack and
 * classifies every change as create / update / replace-risk / delete. Fails on anything that could delete or
 * replace a stateful production resource (owner brief sections 11 and 18).
 */
import type { CfnTemplate } from './synth';

/**
 * Stateful resource types: deleting one, changing its type or changing a property that forces replacement fails.
 * Values: properties whose change makes CloudFormation replace the resource (create new, delete old).
 */
export const STATEFUL_REPLACEMENT_PROPS: Record<string, string[]> = {
  'AWS::DynamoDB::Table': ['TableName', 'KeySchema', 'LocalSecondaryIndexes'],
  'AWS::DynamoDB::GlobalTable': ['TableName', 'KeySchema', 'LocalSecondaryIndexes'],
  'AWS::S3::Bucket': ['BucketName'],
  'AWS::Cognito::UserPool': [
    'UserPoolName',
    'AliasAttributes',
    'UsernameAttributes',
    'UsernameConfiguration',
    'Schema',
  ],
  'AWS::Cognito::UserPoolClient': ['UserPoolId', 'GenerateSecret'],
  'AWS::Cognito::IdentityPool': [],
  'AWS::Cognito::UserPoolGroup': ['UserPoolId', 'GroupName'],
  'AWS::SQS::Queue': ['QueueName', 'FifoQueue'],
  'AWS::SecretsManager::Secret': ['Name'],
  'AWS::KMS::Key': ['KeySpec', 'KeyUsage', 'MultiRegion'],
  'AWS::Logs::LogGroup': ['LogGroupName'],
  'AWS::ApiGatewayV2::Api': ['ProtocolType'],
  'AWS::ApiGatewayV2::Stage': ['ApiId', 'StageName'],
  'AWS::ApiGatewayV2::DomainName': ['DomainName'],
  // A nested stack resource: deleting it deletes every resource in that stack.
  'AWS::CloudFormation::Stack': [],
};

/** Replacement-triggering properties of non-stateful types: reported as replace-risk, not failed. */
export const OTHER_REPLACEMENT_PROPS: Record<string, string[]> = {
  'AWS::Lambda::Function': ['FunctionName'],
  'AWS::IAM::Role': ['RoleName', 'Path'],
  'AWS::IAM::ManagedPolicy': ['ManagedPolicyName', 'Path'],
  'AWS::SNS::Topic': ['TopicName', 'FifoTopic'],
  'AWS::Events::Rule': ['Name', 'EventBusName'],
  'AWS::CloudWatch::Alarm': ['AlarmName'],
  'AWS::Lambda::EventSourceMapping': ['EventSourceArn', 'FunctionName'],
  'AWS::ApiGatewayV2::Route': ['ApiId'],
  'AWS::ApiGatewayV2::Integration': ['ApiId'],
  'AWS::ApiGatewayV2::Authorizer': ['ApiId'],
  'AWS::Lambda::Permission': ['FunctionName', 'Principal', 'SourceArn', 'Action'],
  'AWS::SQS::QueuePolicy': [],
};

export type ChangeKind = 'create' | 'update' | 'replace-risk' | 'delete';

export interface ResourceChange {
  stack: string;
  logicalId: string;
  type: string;
  kind: ChangeKind;
  /** Changed top-level keys ("Properties.X", "DependsOn", "DeletionPolicy", ...). */
  changed: string[];
  stateful: boolean;
  /** Why this change fails the guard (undefined = allowed). */
  failure?: string;
  /** Set when infra/diff-allowlist.json allows a failing change. */
  allowlisted?: string;
}

export interface SectionChange {
  stack: string;
  section: 'Outputs' | 'Parameters';
  name: string;
  kind: 'create' | 'update' | 'delete';
}

export interface StackDiff {
  stack: string;
  status: 'new' | 'deleted' | 'changed' | 'unchanged';
  resources: ResourceChange[];
  sections: SectionChange[];
}

export interface AllowlistEntry {
  stack: string;
  logicalId: string;
  reason: string;
}

const isStateful = (type: string): boolean => type in STATEFUL_REPLACEMENT_PROPS;

/** Canonical JSON (sorted keys) for comparisons. */
export function canonical(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(canonical).join(',')}]`;
  if (v && typeof v === 'object') {
    return `{${Object.keys(v as object)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${canonical((v as Record<string, unknown>)[k])}`)
      .join(',')}}`;
  }
  return JSON.stringify(v);
}

type Res = NonNullable<CfnTemplate['Resources']>[string];

function changedKeys(a: Res, b: Res): string[] {
  const out: string[] = [];
  const pa = (a.Properties ?? {}) as Record<string, unknown>;
  const pb = (b.Properties ?? {}) as Record<string, unknown>;
  for (const k of [...new Set([...Object.keys(pa), ...Object.keys(pb)])].sort()) {
    if (canonical(pa[k]) !== canonical(pb[k])) out.push(`Properties.${k}`);
  }
  // Metadata (CDK paths, asset hints) never changes deployed resources.
  for (const k of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
    if (k === 'Properties' || k === 'Metadata' || k === 'Type') continue;
    if (canonical(a[k]) !== canonical(b[k])) out.push(k);
  }
  return out;
}

export function diffStack(
  stack: string,
  base: CfnTemplate | undefined,
  head: CfnTemplate | undefined,
  allowlist: AllowlistEntry[] = [],
): StackDiff {
  const br = base?.Resources ?? {};
  const hr = head?.Resources ?? {};
  const resources: ResourceChange[] = [];
  for (const id of [...new Set([...Object.keys(br), ...Object.keys(hr)])].sort()) {
    const a = br[id];
    const b = hr[id];
    let change: ResourceChange | undefined;
    if (!a && b) {
      change = { stack, logicalId: id, type: b.Type, kind: 'create', changed: [], stateful: isStateful(b.Type) };
    } else if (a && !b) {
      const stateful = isStateful(a.Type);
      change = {
        stack,
        logicalId: id,
        type: a.Type,
        kind: 'delete',
        changed: [],
        stateful,
        failure: stateful ? `deletes stateful ${a.Type}` : undefined,
      };
    } else if (a && b && a.Type !== b.Type) {
      const stateful = isStateful(a.Type) || isStateful(b.Type);
      change = {
        stack,
        logicalId: id,
        type: `${a.Type} -> ${b.Type}`,
        kind: 'replace-risk',
        changed: ['Type'],
        stateful,
        failure: stateful ? `changes the type of stateful ${a.Type} (replacement)` : undefined,
      };
    } else if (a && b) {
      const changed = changedKeys(a, b);
      if (!changed.length) continue;
      const stateful = isStateful(a.Type);
      const replaceProps = (STATEFUL_REPLACEMENT_PROPS[a.Type] ?? OTHER_REPLACEMENT_PROPS[a.Type] ?? []).map(
        (p) => `Properties.${p}`,
      );
      const risky = changed.filter((k) => replaceProps.includes(k));
      // Relaxing retention (Retain -> Delete) on stateful data is also a data-loss risk.
      const policyRisk =
        stateful &&
        ((a.DeletionPolicy === 'Retain' && b.DeletionPolicy !== 'Retain') ||
          (a.UpdateReplacePolicy === 'Retain' && b.UpdateReplacePolicy !== 'Retain'));
      change = {
        stack,
        logicalId: id,
        type: a.Type,
        kind: risky.length ? 'replace-risk' : 'update',
        changed,
        stateful,
        failure:
          stateful && risky.length
            ? `changes replacement-triggering ${risky.join(', ')} of stateful ${a.Type}`
            : policyRisk
              ? `removes the Retain deletion/replace policy of stateful ${a.Type}`
              : undefined,
      };
    }
    if (!change) continue;
    if (change.failure) {
      const allow = allowlist.find((e) => e.stack === stack && e.logicalId === id);
      if (allow) change.allowlisted = allow.reason;
    }
    resources.push(change);
  }
  const sections: SectionChange[] = [];
  for (const section of ['Parameters', 'Outputs'] as const) {
    const sa = (base?.[section] ?? {}) as Record<string, unknown>;
    const sb = (head?.[section] ?? {}) as Record<string, unknown>;
    for (const name of [...new Set([...Object.keys(sa), ...Object.keys(sb)])].sort()) {
      if (!(name in sa)) sections.push({ stack, section, name, kind: 'create' });
      else if (!(name in sb)) sections.push({ stack, section, name, kind: 'delete' });
      else if (canonical(sa[name]) !== canonical(sb[name])) sections.push({ stack, section, name, kind: 'update' });
    }
  }
  const status = !base ? 'new' : !head ? 'deleted' : resources.length || sections.length ? 'changed' : 'unchanged';
  return { stack, status, resources, sections };
}

export function guardFailures(diffs: StackDiff[]): ResourceChange[] {
  return diffs.flatMap((d) => d.resources.filter((r) => r.failure && !r.allowlisted));
}

export function renderDiffMarkdown(title: string, diffs: StackDiff[], scenario: string): string {
  const L: string[] = [];
  const fails = guardFailures(diffs);
  L.push(`### ${title} — scenario \`${scenario}\``, '');
  L.push(`Guard: **${fails.length ? 'FAIL' : 'PASS'}**`, '');
  for (const f of fails) L.push(`- FAIL ${f.stack}/${f.logicalId} (${f.type}): ${f.failure}`);
  if (fails.length) L.push('');
  L.push('| Stack | Status | Create | Update | Replace-risk | Delete | Outputs +/~/- | Parameters +/~/- |');
  L.push('| --- | --- | ---: | ---: | ---: | ---: | --- | --- |');
  for (const d of diffs) {
    const n = (k: ChangeKind) => d.resources.filter((r) => r.kind === k).length;
    const s = (sec: 'Outputs' | 'Parameters') =>
      ['create', 'update', 'delete']
        .map((k) => d.sections.filter((x) => x.section === sec && x.kind === k).length)
        .join('/');
    L.push(
      `| ${d.stack} | ${d.status} | ${n('create')} | ${n('update')} | ${n('replace-risk')} | ${n('delete')} | ${s('Outputs')} | ${s('Parameters')} |`,
    );
  }
  L.push('');
  for (const d of diffs) {
    if (!d.resources.length && !d.sections.length) continue;
    L.push(`#### Stack \`${d.stack}\` (${d.status})`, '');
    for (const kind of ['delete', 'replace-risk', 'update', 'create'] as ChangeKind[]) {
      const rs = d.resources.filter((r) => r.kind === kind);
      if (!rs.length) continue;
      L.push(`${kind} (${rs.length}):`, '');
      for (const r of rs) {
        const extra = r.changed.length ? ` — ${r.changed.join(', ')}` : '';
        const flag = r.failure ? ` **${r.allowlisted ? `ALLOWLISTED: ${r.allowlisted}` : `FAIL: ${r.failure}`}**` : '';
        L.push(`- \`${r.logicalId}\` ${r.type}${r.stateful ? ' (stateful)' : ''}${extra}${flag}`);
      }
      L.push('');
    }
    if (d.sections.length) {
      L.push('outputs/parameters:', '');
      for (const x of d.sections) L.push(`- ${x.kind} ${x.section.slice(0, -1).toLowerCase()} \`${x.name}\``);
      L.push('');
    }
  }
  return L.join('\n');
}
