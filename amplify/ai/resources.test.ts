import { App, NestedStack, Stack } from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import { describe, expect, it } from 'vitest';
import { PmlResources } from '../pml/resources';
import { loadSettings } from '../pml/settings';
import { AI_ROUTES, AiResources } from './resources';
import { loadAiSettings } from './settings';

/**
 * Same shape as amplify/backend.ts: a root stack with auth, pml and ai nested stacks, wired the same way
 * (ai receives the user pool/client, platform + accounts tables and, with an alarm e-mail, pml's alarm topic).
 */
function synth(env: Record<string, string>) {
  const app = new App();
  const root = new Stack(app, 'Root', { env: { account: '123456789012', region: 'us-west-1' } });
  const authStack = new NestedStack(root, 'auth');
  const userPool = new cognito.UserPool(authStack, 'UserPool');
  const userPoolClient = userPool.addClient('Client');
  const settings = loadSettings(env);
  const pmlStack = new NestedStack(root, 'pml');
  const pml = new PmlResources(pmlStack, 'Pml', { settings, userPool, userPoolClient });
  const aiStack = new NestedStack(root, 'ai');
  const ai = new AiResources(aiStack, 'Ai', {
    settings,
    ai: loadAiSettings(settings, env),
    userPool,
    userPoolClient,
    platformTable: pml.platformTable,
    accountsTable: pml.accountsTable,
    agentsTable: pml.agentsTable,
    alarmTopic: settings.alarmEmail ? pml.alarmTopic : undefined,
  });
  return {
    root: Template.fromStack(root),
    auth: Template.fromStack(authStack),
    pml: Template.fromStack(pmlStack),
    ai: Template.fromStack(aiStack),
    construct: ai,
    stacks: { authStack, pmlStack, aiStack },
  };
}

const PROD = { AWS_BRANCH: 'main', AWS_APP_ID: 'd1963zeeaondu0', PML_ALARM_EMAIL: 'ops@example.com' };
const PROD_NO_ALARM = { AWS_BRANCH: 'main', AWS_APP_ID: 'd1963zeeaondu0' };
const DEV = { AWS_BRANCH: 'feature/x', AWS_APP_ID: 'd1963zeeaondu0' };
const BEDROCK = { ...PROD, PML_AI_ENABLED: 'true', PML_AI_BEDROCK_ENABLED: 'true' };

type Statement = { Effect: string; Action: string | string[]; Resource: unknown; Condition?: unknown };
const arr = <T>(v: T | T[]): T[] => (Array.isArray(v) ? v : [v]);
const statementsOf = (t: Template, type: string, key = 'PolicyDocument'): Statement[] =>
  Object.values(t.findResources(type)).flatMap((r) => (r.Properties[key]?.Statement ?? []) as Statement[]);
const actions = (st: Statement[]) => st.flatMap((s) => arr(s.Action));
const json = (v: unknown) => JSON.stringify(v);

describe('AI settings', () => {
  it('defaults every AI feature to off and derives the credential boundary per environment', () => {
    const prod = loadAiSettings(loadSettings(PROD), PROD);
    expect(prod).toMatchObject({ enabled: false, bedrockEnabled: false, secretPrefix: 'pjsmidnightlabs/prod/ai/' });
    expect(loadAiSettings(loadSettings(DEV), DEV).secretPrefix).toBe('pjsmidnightlabs/feature-x/ai/');
    expect(loadAiSettings(loadSettings(BEDROCK), BEDROCK)).toMatchObject({ enabled: true, bedrockEnabled: true });
    expect(prod.bedrockRegion).toBe('');
    expect(loadAiSettings(loadSettings(PROD), { ...PROD, PML_AI_BEDROCK_REGION: 'us-west-2' }).bedrockRegion).toBe(
      'us-west-2',
    );
  });

  it('rejects ambiguous flags and out-of-range limits', () => {
    const s = loadSettings({});
    expect(() => loadAiSettings(s, { PML_AI_ENABLED: 'yes please' })).toThrow(/PML_AI_ENABLED/);
    expect(() => loadAiSettings(s, { PML_AI_BEDROCK_ENABLED: 'maybe' })).toThrow(/PML_AI_BEDROCK_ENABLED/);
    expect(() => loadAiSettings(s, { PML_AI_WORKER_MAX_CONCURRENCY: '1' })).toThrow(/PML_AI_WORKER_MAX_CONCURRENCY/);
    expect(() => loadAiSettings(s, { PML_AI_API_THROTTLE_RATE_LIMIT: '0' })).toThrow(/PML_AI_API_THROTTLE_RATE_LIMIT/);
    expect(() => loadAiSettings(s, { PML_AI_BEDROCK_REGION: 'eu-west-1' })).toThrow(/PML_AI_BEDROCK_REGION/);
  });
});

describe('AiResources (production, defaults)', () => {
  const t = synth(PROD);

  it('keeps every AI resource in the ai stack and none in pml', () => {
    const handlers = (tpl: Template) =>
      Object.values(tpl.findResources('AWS::Lambda::Function')).map((r) => r.Properties.Handler as string);
    expect(handlers(t.ai).sort()).toEqual(['ai_api.handler.handler', 'ai_api.worker.handler']);
    expect(handlers(t.pml).some((h) => h.startsWith('ai_api.'))).toBe(false);
    t.ai.resourceCountIs('AWS::ApiGatewayV2::Api', 1);
    t.ai.resourceCountIs('AWS::SQS::Queue', 2);
    t.ai.resourceCountIs('AWS::DynamoDB::Table', 0);
    t.ai.resourceCountIs('AWS::S3::Bucket', 0);
    t.ai.resourceCountIs('AWS::SecretsManager::Secret', 0);
    expect(json(t.pml.toJSON())).not.toMatch(/pjsmidnightlabs-ai-|ai_api\.|AiHttpApi|AiRequests/);
  });

  it('lets ai depend on auth and pml while pml never references ai, without cycles', () => {
    const root = t.root.toJSON() as {
      Resources: Record<string, { Type: string; Properties?: unknown; DependsOn?: unknown }>;
    };
    const nested = Object.entries(root.Resources).filter(([, r]) => r.Type === 'AWS::CloudFormation::Stack');
    const ids = nested.map(([id]) => id);
    const idOf = (prefix: string) => ids.find((id) => id.startsWith(prefix))!;
    const deps = new Map<string, Set<string>>();
    for (const [id, r] of nested) {
      const text = json(r.Properties) + json(r.DependsOn ?? []);
      deps.set(id, new Set(ids.filter((other) => other !== id && text.includes(`"${other}"`))));
    }
    expect([...deps.get(idOf('ai'))!].sort()).toEqual([idOf('auth'), idOf('pml')].sort());
    expect(deps.get(idOf('pml'))!.has(idOf('ai'))).toBe(false);
    expect(deps.get(idOf('auth'))!.size).toBe(0);
    // Acyclic: repeatedly remove nodes without dependencies.
    const pending = new Map([...deps].map(([k, v]) => [k, new Set(v)]));
    while (pending.size) {
      const free = [...pending].filter(([, v]) => v.size === 0).map(([k]) => k);
      expect(free.length, 'nested stack dependency cycle').toBeGreaterThan(0);
      for (const f of free) {
        pending.delete(f);
        for (const v of pending.values()) v.delete(f);
      }
    }
    // pml's template has no parameter fed by ai, and the CDK dependency graph agrees.
    expect(Object.keys((t.pml.toJSON() as { Parameters?: object }).Parameters ?? {}).join()).not.toMatch(/ai/i);
    expect(t.stacks.pmlStack.dependencies).not.toContain(t.stacks.aiStack);
  });

  it('protects the AI API with a JWT authorizer on the shared user pool and client', () => {
    const auths = Object.values(t.ai.findResources('AWS::ApiGatewayV2::Authorizer'));
    expect(auths).toHaveLength(1);
    const a = auths[0].Properties;
    expect(a.AuthorizerType).toBe('JWT');
    expect(a.IdentitySource).toEqual(['$request.header.Authorization']);
    // Issuer and audience come from the auth stack (nested-stack parameters), not a new pool.
    expect(json(a.JwtConfiguration.Issuer)).toMatch(/cognito-idp\.us-west-1\.amazonaws\.com/);
    expect(json(a.JwtConfiguration.Issuer)).toMatch(/authUserPool/);
    expect(json(a.JwtConfiguration.Audience)).toMatch(/authUserPoolClient/);
    t.ai.resourceCountIs('AWS::Cognito::UserPool', 0);
    const routes = Object.values(t.ai.findResources('AWS::ApiGatewayV2::Route')).map((r) => r.Properties);
    expect(routes.map((r) => r.RouteKey).sort()).toEqual(AI_ROUTES.map(([m, p]) => `${m} ${p}`).sort());
    const authOf = Object.fromEntries(routes.map((r) => [r.RouteKey, r.AuthorizationType]));
    // Every account-scoped route is behind the JWT authorizer; only the data-free liveness probe is public.
    expect(authOf['GET /v1/ai/health']).toBe('NONE');
    for (const [key, type] of Object.entries(authOf)) if (key !== 'GET /v1/ai/health') expect(type, key).toBe('JWT');
    // v0.5.2 + v0.6 engine (24) + PML03 recommendations/policy/command (13) + PML02 report schedule (2)
    // + v0.7 PML05 code review (12) + v0.7 PML04 AI QA (3)
    expect(routes).toHaveLength(54);
    expect(routes.some((r) => /ANY|proxy\+/.test(r.RouteKey))).toBe(false);
    for (const r of routes.filter((x) => x.AuthorizationType === 'JWT')) expect(r.AuthorizerId).toBeDefined();
  });

  it('uses exactly the CORS policy of the core API', () => {
    const cors = (tpl: Template) =>
      Object.values(tpl.findResources('AWS::ApiGatewayV2::Api'))
        .filter((r) => r.Properties.ProtocolType === 'HTTP')
        .map((r) => r.Properties.CorsConfiguration);
    expect(cors(t.ai)).toEqual(cors(t.pml));
    expect(cors(t.ai)[0].AllowCredentials).toBe(false);
  });

  it('logs access with request ids, throttles the stage and keeps logs for the pml retention', () => {
    const stage = Object.values(t.ai.findResources('AWS::ApiGatewayV2::Stage'))[0].Properties;
    expect(stage.AccessLogSettings.Format).toContain('$context.requestId');
    expect(stage.DefaultRouteSettings).toMatchObject({ ThrottlingRateLimit: 10, ThrottlingBurstLimit: 20 });
    const retention = (tpl: Template) =>
      new Set(Object.values(tpl.findResources('AWS::Logs::LogGroup')).map((r) => r.Properties.RetentionInDays));
    expect(retention(t.ai)).toEqual(retention(t.pml));
  });

  it('creates the worker event source mapping disabled (no idle polling) with partial batch failures', () => {
    t.ai.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
      Enabled: false,
      FunctionResponseTypes: ['ReportBatchItemFailures'],
      ScalingConfig: { MaximumConcurrency: 2 },
    });
    expect(synth({ ...PROD, PML_AI_ENABLED: 'true' }).ai.findResources('AWS::Lambda::EventSourceMapping')).toSatisfy(
      (r: Record<string, { Properties: { Enabled: boolean } }>) => Object.values(r)[0].Properties.Enabled === true,
    );
  });

  it('gives the worker room for slow model calls and keeps the queue visibility at 6x its timeout', () => {
    const fns = Object.values(t.ai.findResources('AWS::Lambda::Function')).map((r) => r.Properties);
    const worker = fns.find((f) => f.Handler === 'ai_api.worker.handler')!;
    expect(worker.Timeout).toBe(600);
    expect(worker.Timeout).toBeLessThanOrEqual(900);
    const queue = Object.values(t.ai.findResources('AWS::SQS::Queue'))
      .map((r) => r.Properties)
      .find((q) => q.RedrivePolicy)!;
    expect(queue.VisibilityTimeout).toBe(worker.Timeout * 6);
  });

  it('runs both functions on python3.13 / arm64 without provisioned concurrency or VPC', () => {
    for (const r of Object.values(t.ai.findResources('AWS::Lambda::Function'))) {
      expect(r.Properties).toMatchObject({ Runtime: 'python3.13', Architectures: ['arm64'] });
      expect(r.Properties.VpcConfig).toBeUndefined();
    }
    t.ai.resourceCountIs('AWS::Lambda::Version', 0);
    t.ai.resourceCountIs('AWS::Lambda::Alias', 0);
    t.ai.resourceCountIs('AWS::EC2::NatGateway', 0);
  });

  it('encrypts both queues, enforces TLS and redrives to the dead-letter queue', () => {
    const queues = Object.values(t.ai.findResources('AWS::SQS::Queue')).map((r) => r.Properties);
    for (const q of queues) expect(q.SqsManagedSseEnabled).toBe(true);
    expect(queues.map((q) => q.QueueName).sort()).toEqual([
      'pjsmidnightlabs-ai-requests',
      'pjsmidnightlabs-ai-requests-dlq',
    ]);
    expect(queues.find((q) => q.RedrivePolicy)?.RedrivePolicy.maxReceiveCount).toBe(3);
    const policies = statementsOf(t.ai, 'AWS::SQS::QueuePolicy');
    expect(
      policies.filter((s) => s.Effect === 'Deny' && json(s.Condition).includes('aws:SecureTransport')),
    ).toHaveLength(2);
  });

  it('grants least privilege per function (tables, queue, secrets) and no wildcard actions', () => {
    const st = statementsOf(t.ai, 'AWS::IAM::Policy');
    for (const a of actions(st)) expect(a).not.toMatch(/(^\*$|:\*$)/);
    expect(actions(st)).not.toContain('dynamodb:Scan');
    expect(actions(st)).not.toContain('dynamodb:BatchWriteItem');
    expect(actions(st).some((a) => /^(bedrock|cloudwatch|s3|iam|sts|kms):/.test(a))).toBe(false);
    for (const s of st) expect(json(s.Resource)).not.toBe('"*"');
    const policies = Object.values(t.ai.findResources('AWS::IAM::Policy'));
    const policyOf = (fn: string) => policies.find((p) => json(p.Properties.Roles).includes(fn))!;
    const stmts = (fn: string) => policyOf(fn).Properties.PolicyDocument.Statement as Statement[];
    const tableActions = (fn: string, table: string) =>
      stmts(fn)
        .filter((x) => json(x.Resource).includes(table))
        .flatMap((x) => arr(x.Action))
        .sort();
    expect(tableActions('AiApiFunction', 'PlatformTable')).toEqual(
      ['dynamodb:DeleteItem', 'dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:Query', 'dynamodb:UpdateItem'].sort(),
    );
    expect(tableActions('AiApiFunction', 'AccountsTable')).toEqual(['dynamodb:GetItem']);
    // v0.6 Recommendation Center: approved agent assignments re-check the reporting agent (GetItem by account).
    expect(tableActions('AiApiFunction', 'AgentsTable')).toEqual(['dynamodb:GetItem']);
    expect(tableActions('AiWorkerFunction', 'PlatformTable')).toEqual(
      [
        'dynamodb:BatchGetItem',
        'dynamodb:DeleteItem',
        'dynamodb:GetItem',
        'dynamodb:PutItem',
        'dynamodb:Query',
        'dynamodb:UpdateItem',
      ].sort(),
    );
    // The context service reads the agents table (GetItem by account) and nothing else outside the platform table.
    expect(tableActions('AiWorkerFunction', 'AgentsTable')).toEqual(['dynamodb:GetItem']);
    expect(tableActions('AiWorkerFunction', 'AccountsTable')).toEqual([]);
    for (const fn of ['AiApiFunction', 'AiWorkerFunction']) {
      expect(json(stmts(fn))).not.toMatch(/ApiKeysTable|MessagesTable/);
    }
    // The API function only sends to the AI queue; the worker only consumes it (event source).
    const sqsApi = stmts('AiApiFunction').filter((x) => arr(x.Action).some((a) => a.startsWith('sqs:')));
    expect(actions(sqsApi)).toEqual(['sqs:SendMessage']);
    expect(json(sqsApi[0].Resource)).toMatch(/AiRequestsQueue/);
    expect(json(sqsApi[0].Resource)).not.toMatch(/DeadLetter/);
    const sqsWorker = stmts('AiWorkerFunction').filter((x) => arr(x.Action).some((a) => a.startsWith('sqs:')));
    expect(sqsWorker).toHaveLength(1);
    expect(actions(sqsWorker)).not.toContain('sqs:SendMessage');
    expect(json(sqsWorker[0].Resource)).toMatch(/AiRequestsQueue/);
    expect(json(sqsWorker[0].Resource)).not.toMatch(/DeadLetter/);
    // Secrets: the API writes and never reads values; the worker only reads. Both only under the AI prefix.
    const secretsOf = (fn: string) => stmts(fn).filter((x) => arr(x.Action).some((a) => a.startsWith('secretsmanager:')));
    expect(actions(secretsOf('AiApiFunction')).sort()).toEqual(
      [
        'secretsmanager:CreateSecret',
        'secretsmanager:DeleteSecret',
        'secretsmanager:DescribeSecret',
        'secretsmanager:PutSecretValue',
      ].sort(),
    );
    expect(actions(secretsOf('AiWorkerFunction'))).toEqual(['secretsmanager:GetSecretValue']);
    for (const fn of ['AiApiFunction', 'AiWorkerFunction']) {
      const res = json(secretsOf(fn).map((x) => x.Resource));
      expect(res).toContain(':secret:pjsmidnightlabs/prod/ai/*');
      expect(res).not.toMatch(/secret:\*|secret:pjsmidnightlabs\/prod\/\*/);
    }
  });

  it('applies the permissions boundary to both AI roles and keeps it within the AI resources', () => {
    const roles = Object.values(t.ai.findResources('AWS::IAM::Role'));
    expect(roles).toHaveLength(2);
    for (const r of roles) expect(json(r.Properties.PermissionsBoundary)).toMatch(/AiPermissionsBoundary/);
    const boundary = statementsOf(t.ai, 'AWS::IAM::ManagedPolicy');
    expect(boundary.every((s) => s.Effect === 'Allow')).toBe(true);
    for (const a of actions(boundary)) expect(a).not.toMatch(/(^\*$|:\*$)/);
    expect(actions(boundary).some((a) => a.startsWith('bedrock:'))).toBe(false);
    expect(json(boundary)).not.toMatch(/iam:|sts:|s3:/);
    // Credential boundary: secrets only under pjsmidnightlabs/<env>/ai/; the one "*" resource is PutMetricData
    // (no resource-level permissions), conditioned on the PML/AI namespace.
    const secrets = boundary.filter((s) => arr(s.Action).some((a) => a.startsWith('secretsmanager:')));
    expect(secrets).toHaveLength(1);
    expect(arr(secrets[0].Action).sort()).toEqual(
      [
        'secretsmanager:CreateSecret',
        'secretsmanager:DeleteSecret',
        'secretsmanager:DescribeSecret',
        'secretsmanager:GetSecretValue',
        'secretsmanager:PutSecretValue',
      ].sort(),
    );
    expect(actions(boundary)).not.toContain('secretsmanager:ListSecrets');
    expect(json(secrets[0].Resource)).toContain(':secret:pjsmidnightlabs/prod/ai/*');
    for (const s of boundary.filter((x) => json(x.Resource) === '"*"')) {
      expect(arr(s.Action)).toEqual(['cloudwatch:PutMetricData']);
      expect(s.Condition).toEqual({ StringEquals: { 'cloudwatch:namespace': 'PML/AI' } });
    }
    const dynamo = boundary.filter((s) => arr(s.Action).some((a) => a.startsWith('dynamodb:')));
    expect(json(dynamo)).not.toMatch(/ApiKeysTable|MessagesTable/);
    expect(actions(dynamo)).not.toContain('dynamodb:Scan');
    expect(json(dynamo.find((s) => json(s.Resource).includes('AccountsTable'))!.Action)).toBe('"dynamodb:GetItem"');
    expect(json(dynamo.find((s) => json(s.Resource).includes('AgentsTable'))!.Action)).toBe('"dynamodb:GetItem"');
  });

  it('grants Bedrock invoke only when enabled: us. profiles of the source Region + US destination models', () => {
    const b = synth(BEDROCK).ai;
    const st = statementsOf(b, 'AWS::IAM::Policy').filter((s) => arr(s.Action).some((a) => a.startsWith('bedrock:')));
    expect(st).toHaveLength(1);
    expect(arr(st[0].Action).sort()).toEqual(['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream']);
    const resources = json(st[0].Resource);
    expect(resources).toContain('bedrock:us-west-1:123456789012:inference-profile/us.*');
    for (const region of ['us-east-1', 'us-east-2', 'us-west-1', 'us-west-2']) {
      expect(resources).toContain(`bedrock:${region}::foundation-model/*`);
    }
    // No global (region-less) model ARN, no global./other geo profiles, no non-US Region.
    expect(resources).not.toMatch(/bedrock:::|inference-profile\/\*|inference-profile\/global|eu-|ap-/);
    expect(json(statementsOf(b, 'AWS::IAM::ManagedPolicy'))).toContain('bedrock:InvokeModel');
    // The worker holds it, the API function does not.
    const holders = Object.values(b.findResources('AWS::IAM::Policy')).filter((p) =>
      json(p.Properties.PolicyDocument).includes('bedrock:'),
    );
    expect(holders).toHaveLength(1);
    expect(json(holders[0].Properties.Roles)).toMatch(/AiWorkerFunction/);
    const other = synth({ ...BEDROCK, PML_AI_BEDROCK_REGION: 'us-west-2' }).ai;
    const profile = json(statementsOf(other, 'AWS::IAM::Policy').filter((s) => json(s.Action).includes('bedrock:')));
    expect(profile).toContain('bedrock:us-west-2:123456789012:inference-profile/us.*');
  });

  it('passes the AI configuration (never a secret value) to the functions', () => {
    const fns = Object.values(t.ai.findResources('AWS::Lambda::Function')).map((r) => r.Properties);
    const api = fns.find((f) => f.Handler === 'ai_api.handler.handler')!.Environment.Variables;
    const worker = fns.find((f) => f.Handler === 'ai_api.worker.handler')!.Environment.Variables;
    expect(Object.keys(api).sort()).toEqual(
      [
        'ACCOUNTS_TABLE',
        'AGENTS_TABLE',
        'COGNITO_CLIENT_ID',
        'COGNITO_ISSUER',
        'PLATFORM_TABLE',
        'PML_AI_BEDROCK_ENABLED',
        'PML_AI_ENABLED',
        'PML_AI_QUEUE_URL',
        'PML_AI_SCHEDULED_REPORTS_ENABLED',
        'PML_AI_SECRET_PREFIX',
        'PML_ENVIRONMENT',
      ].sort(),
    );
    expect(Object.keys(worker).sort()).toEqual(
      [
        'AGENTS_TABLE',
        'PLATFORM_TABLE',
        'PML_AI_BEDROCK_ENABLED',
        'PML_AI_BEDROCK_REGION',
        'PML_AI_ENABLED',
        'PML_AI_SCHEDULED_REPORTS_ENABLED',
        'PML_AI_SECRET_PREFIX',
        'PML_ENVIRONMENT',
      ].sort(),
    );
    expect(worker.PML_AI_BEDROCK_REGION).toBe('us-west-1');
    expect(api).toMatchObject({
      PML_AI_SCHEDULED_REPORTS_ENABLED: 'false',
      PML_AI_ENABLED: 'false',
      PML_AI_BEDROCK_ENABLED: 'false',
      PML_ENVIRONMENT: 'prod',
      PML_AI_SECRET_PREFIX: 'pjsmidnightlabs/prod/ai/',
    });
    // Same issuer format as the pml dashboard function.
    expect(json(api.COGNITO_ISSUER)).toMatch(/https:\/\/cognito-idp\.us-west-1\.amazonaws\.com\//);
    expect(json(fns)).not.toMatch(/SECRET_VALUE|API_KEY|sk-|password/i);
  });

  it('alarms (DLQ, 5xx, function errors) on the pml alarm topic when an alarm e-mail is set, and not otherwise', () => {
    const names = Object.values(t.ai.findResources('AWS::CloudWatch::Alarm')).map((r) => r.Properties.AlarmName);
    expect(names.sort()).toEqual(
      [
        'pjsmidnightlabs-prod-ai-api-5xx',
        'pjsmidnightlabs-prod-ai-api-errors',
        'pjsmidnightlabs-prod-ai-dlq-not-empty',
        'pjsmidnightlabs-prod-ai-queue-oldest-message',
        'pjsmidnightlabs-prod-ai-worker-errors',
        'pjsmidnightlabs-prod-ai-worker-throttles',
      ].sort(),
    );
    t.ai.resourceCountIs('AWS::SNS::Topic', 0);
    const quiet = synth(PROD_NO_ALARM);
    quiet.ai.resourceCountIs('AWS::CloudWatch::Alarm', 0);
    expect(json(quiet.pml.toJSON())).not.toMatch(/AlarmTopic\w*Ref"\s*:\s*{\s*"Value/);
  });
});

describe('AiResources environment isolation', () => {
  const prod = synth(PROD).ai;
  const dev = synth({ ...DEV, PML_LOG_RETENTION_DAYS: '14' }).ai;

  it('uses fixed, prefixed names and retained logs in production only', () => {
    const names = (t: Template, type: string, key: string) =>
      Object.values(t.findResources(type))
        .map((r) => r.Properties[key])
        .filter(Boolean)
        .sort();
    expect(names(prod, 'AWS::Lambda::Function', 'FunctionName')).toEqual([
      'pjsmidnightlabs-prod-ai-api',
      'pjsmidnightlabs-prod-ai-worker',
    ]);
    expect(names(prod, 'AWS::ApiGatewayV2::Api', 'Name')).toEqual(['pjsmidnightlabs-prod-ai']);
    expect(names(dev, 'AWS::Lambda::Function', 'FunctionName')).toEqual([]);
    expect(names(dev, 'AWS::SQS::Queue', 'QueueName')).toEqual([]);
    for (const r of Object.values(prod.findResources('AWS::Logs::LogGroup'))) expect(r.DeletionPolicy).toBe('Retain');
    for (const r of Object.values(dev.findResources('AWS::Logs::LogGroup'))) {
      expect(r.DeletionPolicy).toBe('Delete');
      expect(r.Properties.RetentionInDays).toBe(14);
    }
  });

  it('scopes the credential boundary to the environment', () => {
    expect(json(statementsOf(dev, 'AWS::IAM::ManagedPolicy'))).toContain(':secret:pjsmidnightlabs/feature-x/ai/*');
    expect(json(dev.toJSON())).not.toContain('pjsmidnightlabs/prod/');
    dev.resourceCountIs('AWS::CloudWatch::Alarm', 0);
  });
});

describe('Scheduled AI reports (v0.6, opt-in)', () => {
  const SCHEDULED = { ...PROD, PML_AI_ENABLED: 'true', PML_AI_SCHEDULED_REPORTS_ENABLED: 'true' };
  const handlers = (tpl: Template) =>
    Object.values(tpl.findResources('AWS::Lambda::Function')).map((r) => r.Properties.Handler as string);

  it('defaults the platform flag to off and rejects ambiguous values', () => {
    expect(loadAiSettings(loadSettings(PROD), PROD).scheduledReportsEnabled).toBe(false);
    expect(loadAiSettings(loadSettings(SCHEDULED), SCHEDULED).scheduledReportsEnabled).toBe(true);
    expect(() => loadAiSettings(loadSettings({}), { PML_AI_SCHEDULED_REPORTS_ENABLED: 'sure' })).toThrow(
      /PML_AI_SCHEDULED_REPORTS_ENABLED/,
    );
  });

  it.each([
    ['flag off', PROD],
    ['flag on but AI off', { ...PROD, PML_AI_SCHEDULED_REPORTS_ENABLED: 'true' }],
    ['AI on, flag off', { ...PROD, PML_AI_ENABLED: 'true' }],
  ])('creates no schedule resources when %s', (_name, env) => {
    const tpl = synth(env).ai;
    tpl.resourceCountIs('AWS::Events::Rule', 0);
    expect(handlers(tpl)).not.toContain('ai_api.pm_scheduler.handler');
    expect(json(tpl.toJSON())).not.toMatch(/ReportScheduler|AiReportSchedule/);
  });

  it('adds an hourly rule and a bounded scheduler function with least privilege when both flags are on', () => {
    const s = synth(SCHEDULED);
    const tpl = s.ai;
    tpl.resourceCountIs('AWS::Events::Rule', 1);
    tpl.hasResourceProperties('AWS::Events::Rule', { ScheduleExpression: 'rate(1 hour)', State: 'ENABLED' });
    expect(handlers(tpl).sort()).toEqual(['ai_api.handler.handler', 'ai_api.pm_scheduler.handler', 'ai_api.worker.handler']);
    const fn = Object.values(tpl.findResources('AWS::Lambda::Function')).find(
      (r) => r.Properties.Handler === 'ai_api.pm_scheduler.handler',
    )!.Properties;
    expect(fn.Timeout).toBe(60);
    expect(fn.FunctionName).toBe('pjsmidnightlabs-prod-ai-report-scheduler');
    expect(fn.Environment.Variables).toMatchObject({ PML_AI_ENABLED: 'true', PML_AI_SCHEDULED_REPORTS_ENABLED: 'true' });
    expect(Object.keys(fn.Environment.Variables)).toContain('PML_AI_QUEUE_URL');
    expect(json(fn.Environment.Variables)).not.toMatch(/ACCOUNTS_TABLE|AGENTS_TABLE|COGNITO/);
    // Retries off: a failed tick is simply repeated an hour later (each period is claimed once).
    tpl.hasResourceProperties('AWS::Events::Rule', { Targets: [{ RetryPolicy: { MaximumRetryAttempts: 0 } }] });
    const policies = Object.values(tpl.findResources('AWS::IAM::Policy'));
    const policy = policies.find((p) => json(p.Properties.Roles).includes('AiReportSchedulerFunction'))!;
    const st = policy.Properties.PolicyDocument.Statement as Statement[];
    expect(actions(st).filter((a) => a.startsWith('dynamodb:')).sort()).toEqual(
      ['dynamodb:DeleteItem', 'dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:Query', 'dynamodb:UpdateItem'].sort(),
    );
    expect(json(st)).not.toMatch(/AccountsTable|AgentsTable|ApiKeysTable|MessagesTable/);
    expect(actions(st).filter((a) => a.startsWith('sqs:'))).toEqual(['sqs:SendMessage']);
    expect(actions(st).some((a) => /^(secretsmanager|bedrock|iam|sts|s3):/.test(a))).toBe(false);
    expect(actions(st)).not.toContain('dynamodb:Scan');
    // The permissions boundary covers the scheduler role too; still nothing in pml.
    const roles = Object.values(tpl.findResources('AWS::IAM::Role'));
    expect(roles).toHaveLength(3);
    for (const r of roles) expect(json(r.Properties.PermissionsBoundary)).toMatch(/AiPermissionsBoundary/);
    expect(json(s.pml.toJSON())).not.toMatch(/pm_scheduler|ReportSchedule/);
    // With an alarm e-mail the scheduler has its own error alarm.
    const names = Object.values(tpl.findResources('AWS::CloudWatch::Alarm')).map((r) => r.Properties.AlarmName);
    expect(names).toContain('pjsmidnightlabs-prod-ai-report-scheduler-errors');
  });
});
