import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync } from 'node:fs';
import * as path from 'node:path';
import { App, Stack } from 'aws-cdk-lib';
import { Match, Template } from 'aws-cdk-lib/assertions';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import { describe, expect, it } from 'vitest';
import { BACKEND_DIR, PmlResources } from './resources';
import { loadSettings } from './settings';

let lastApp: App;

function synth(env: Record<string, string>): Template {
  const app = new App();
  lastApp = app;
  const stack = new Stack(app, 'Test', { env: { account: '123456789012', region: 'us-west-1' } });
  const userPool = new cognito.UserPool(stack, 'Pool');
  const userPoolClient = userPool.addClient('Client');
  new PmlResources(stack, 'Pml', { settings: loadSettings(env), userPool, userPoolClient });
  return Template.fromStack(stack);
}

const PROD = { AWS_BRANCH: 'main', AWS_APP_ID: 'd1963zeeaondu0', PML_ALARM_EMAIL: 'ops@example.com' };
const DEV = { AWS_BRANCH: 'feature/x', AWS_APP_ID: 'd1963zeeaondu0' };

describe('settings', () => {
  it('derives production mode and the Amplify origin from the build environment', () => {
    const s = loadSettings(PROD);
    expect(s.isProduction).toBe(true);
    expect(s.environment).toBe('prod');
    expect(s.allowedOrigins).toEqual([
      'https://main.d1963zeeaondu0.amplifyapp.com',
      'https://pjsmidnightlabs.com',
      'https://www.pjsmidnightlabs.com',
    ]);
  });

  it('treats other branches and sandboxes as non-production and allows localhost', () => {
    expect(loadSettings(DEV).allowedOrigins).toEqual([
      'https://feature-x.d1963zeeaondu0.amplifyapp.com',
      'http://localhost:5173',
    ]);
    expect(loadSettings({}).environment).toBe('sandbox');
  });

  it('adds extra origins and rejects invalid configuration', () => {
    expect(loadSettings({ ...PROD, PML_ALLOWED_ORIGINS: 'https://pjsmidnightlabs.com/' }).allowedOrigins).toContain(
      'https://pjsmidnightlabs.com',
    );
    expect(() => loadSettings({ PML_ALLOWED_ORIGINS: 'not a url' })).toThrow(/invalid origin/);
    expect(() => loadSettings({ PML_MAX_MESSAGE_LENGTH: 'abc' })).toThrow(/PML_MAX_MESSAGE_LENGTH/);
    expect(() => loadSettings({ PML_LOG_RETENTION_DAYS: '8' })).toThrow(/PML_LOG_RETENTION_DAYS/);
    expect(() => loadSettings({ PML_ALARM_EMAIL: 'nope' })).toThrow(/PML_ALARM_EMAIL/);
  });
});

describe('PmlResources (production)', () => {
  const t = synth(PROD);

  it('creates the five tables with the specified names, keys and protection', () => {
    t.resourceCountIs('AWS::DynamoDB::Table', 5);
    const common = {
      BillingMode: 'PAY_PER_REQUEST',
      DeletionProtectionEnabled: true,
      PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
      SSESpecification: { SSEEnabled: true },
    };
    t.hasResource('AWS::DynamoDB::Table', {
      DeletionPolicy: 'Retain',
      Properties: {
        ...common,
        TableName: 'pml-accounts',
        KeySchema: [{ AttributeName: 'pk', KeyType: 'HASH' }],
        TimeToLiveSpecification: { AttributeName: 'expires_at', Enabled: true },
      },
    });
    t.hasResourceProperties('AWS::DynamoDB::Table', {
      ...common,
      TableName: 'pml-api-keys',
      GlobalSecondaryIndexes: [
        Match.objectLike({
          IndexName: 'account-index',
          Projection: { ProjectionType: 'INCLUDE', NonKeyAttributes: Match.not(Match.arrayWith(['key_hash'])) },
        }),
      ],
    });
    t.hasResourceProperties('AWS::DynamoDB::Table', {
      TableName: 'pml-agents',
      KeySchema: [
        { AttributeName: 'account_id', KeyType: 'HASH' },
        { AttributeName: 'agent_id', KeyType: 'RANGE' },
      ],
    });
    t.hasResourceProperties('AWS::DynamoDB::Table', {
      TableName: 'pml-messages',
      GlobalSecondaryIndexes: [Match.objectLike({ IndexName: 'agent-index', Projection: { ProjectionType: 'ALL' } })],
    });
    t.hasResource('AWS::DynamoDB::Table', {
      DeletionPolicy: 'Retain',
      Properties: {
        ...common,
        TableName: 'pml-platform',
        KeySchema: [
          { AttributeName: 'pk', KeyType: 'HASH' },
          { AttributeName: 'sk', KeyType: 'RANGE' },
        ],
        TimeToLiveSpecification: { AttributeName: 'expires_at', Enabled: true },
        GlobalSecondaryIndexes: [
          Match.objectLike({
            IndexName: 'gsi1',
            Projection: { ProjectionType: 'ALL' },
          }),
        ],
      },
    });
  });

  it('keeps GitHub App credentials in a retained Secrets Manager secret with a generated webhook secret', () => {
    t.hasResource('AWS::SecretsManager::Secret', {
      DeletionPolicy: 'Retain',
      Properties: Match.objectLike({
        Name: 'pjsmidnightlabs/prod/github-app',
        GenerateSecretString: Match.objectLike({
          GenerateStringKey: 'webhook_secret',
          ExcludePunctuation: true,
        }),
      }),
    });
    // No credential values in the template: the owner fills them in after registering the App.
    const secret = Object.values(t.findResources('AWS::SecretsManager::Secret'))[0];
    const template = JSON.parse(secret.Properties.GenerateSecretString.SecretStringTemplate as string) as Record<
      string,
      string
    >;
    expect(Object.values(template).every((v) => v === '')).toBe(true);
  });

  it('creates the GitHub queue, dead-letter queue and reconciliation schedule', () => {
    t.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'pjsmidnightlabs-github-events',
      VisibilityTimeout: 720,
      SqsManagedSseEnabled: true,
      RedrivePolicy: Match.objectLike({ maxReceiveCount: 5 }),
    });
    t.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'pjsmidnightlabs-github-events-dlq',
    });
    t.hasResourceProperties('AWS::Events::Rule', {
      ScheduleExpression: 'rate(6 hours)',
    });
    t.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
      BatchSize: 5,
      FunctionResponseTypes: ['ReportBatchItemFailures'],
      ScalingConfig: { MaximumConcurrency: 2 },
    });
  });

  it('gives the webhook receiver no database access', () => {
    const policies = Object.entries(t.findResources('AWS::IAM::Policy'));
    const webhook = policies.find(([id]) => id.startsWith('PmlGitHubWebhookFunctionServiceRoleDefaultPolicy'));
    expect(webhook).toBeDefined();
    const doc = JSON.stringify(webhook![1]);
    expect(doc).not.toContain('dynamodb:');
    expect(doc).toContain('secretsmanager:GetSecretValue');
    expect(doc).toContain('sqs:SendMessage');
  });

  it('creates the queue and dead-letter queue with TLS-only access', () => {
    t.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'pjsmidnightlabs-agent-events',
      VisibilityTimeout: 180,
      SqsManagedSseEnabled: true,
      RedrivePolicy: Match.objectLike({ maxReceiveCount: 5 }),
    });
    t.hasResourceProperties('AWS::SQS::Queue', { QueueName: 'pjsmidnightlabs-agent-events-dlq' });
    t.hasResourceProperties('AWS::SQS::QueuePolicy', {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({ Effect: 'Deny', Condition: { Bool: { 'aws:SecureTransport': 'false' } } }),
        ]),
      },
    });
  });

  it('runs the Python handlers on python3.13 / arm64', () => {
    for (const handler of [
      'ingestion.handler.handler',
      'processor.handler.handler',
      'dashboard.handler.handler',
      'github.webhook.handler',
      'github.processor.handler',
      'github.reconcile.handler',
    ]) {
      t.hasResourceProperties('AWS::Lambda::Function', {
        Handler: handler,
        Runtime: 'python3.13',
        Architectures: ['arm64'],
      });
    }
    t.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
      BatchSize: 10,
      FunctionResponseTypes: ['ReportBatchItemFailures'],
      ScalingConfig: { MaximumConcurrency: 5 },
    });
  });

  it('never grants Scan', () => {
    const policies = JSON.stringify(t.findResources('AWS::IAM::Policy'));
    expect(policies).not.toContain('dynamodb:Scan');
    expect(policies).not.toContain('dynamodb:*');
  });

  it('exposes /v1/report and the GitHub webhook without JWT and every dashboard route behind Cognito', () => {
    const routes = Object.values(t.findResources('AWS::ApiGatewayV2::Route')).map(
      (r) => r.Properties as { RouteKey: string; AuthorizationType: string },
    );
    expect(routes).toHaveLength(40);
    const open = new Set(['POST /v1/report', 'POST /v1/github/webhook']);
    for (const route of routes) {
      expect(route.AuthorizationType).toBe(open.has(route.RouteKey) ? 'NONE' : 'JWT');
    }
    expect(routes.map((r) => r.RouteKey)).toContain('PUT /v1/projects/{projectId}/repositories/{repoId}');
    t.hasResourceProperties('AWS::ApiGatewayV2::Api', {
      CorsConfiguration: Match.objectLike({
        AllowOrigins: [
          'https://main.d1963zeeaondu0.amplifyapp.com',
          'https://pjsmidnightlabs.com',
          'https://www.pjsmidnightlabs.com',
        ],
      }),
    });
    t.hasResourceProperties('AWS::ApiGatewayV2::Stage', {
      StageName: '$default',
      DefaultRouteSettings: { ThrottlingRateLimit: 50, ThrottlingBurstLimit: 100 },
      AccessLogSettings: { Format: Match.not(Match.stringLikeRegexp('header')) },
    });
  });

  it('creates the alarms routed to an SNS topic with the e-mail subscription', () => {
    t.resourceCountIs('AWS::CloudWatch::Alarm', 13);
    t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: 'pjsmidnightlabs-prod-dlq-not-empty' });
    t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: 'pjsmidnightlabs-prod-github-dlq-not-empty' });
    t.hasResourceProperties('AWS::Logs::MetricFilter', {
      FilterPattern: Match.stringLikeRegexp('webhook signature invalid'),
    });
    t.hasResourceProperties('AWS::SNS::Subscription', { Protocol: 'email', Endpoint: 'ops@example.com' });
  });
});

interface TableDef {
  TableName: string;
  KeySchema: unknown[];
  AttributeDefinitions: unknown[];
  GlobalSecondaryIndexes?: Array<{ IndexName: string; KeySchema: unknown[]; Projection: unknown }>;
}

describe('schema parity with backend/shared/schema.py (used by local dev and the moto tests)', () => {
  const python = process.env.PYTHON ?? 'python3';
  const script =
    'import json; from shared.config import get_settings; from shared.schema import table_definitions; ' +
    'print(json.dumps(table_definitions(get_settings())))';
  const expected = JSON.parse(
    execFileSync(python, ['-c', script], { cwd: BACKEND_DIR, encoding: 'utf8' }),
  ) as TableDef[];
  const tables = Object.values(synth(PROD).findResources('AWS::DynamoDB::Table')).map((r) => r.Properties as TableDef);
  const sortAttrs = (a: unknown[]) => [...a].sort((x, y) => JSON.stringify(x).localeCompare(JSON.stringify(y)));

  it.each(expected.map((t) => [t.TableName, t] as const))('%s matches', (_name, want) => {
    const got = tables.find((t) => t.TableName === want.TableName);
    expect(got).toBeDefined();
    expect(got!.KeySchema).toEqual(want.KeySchema);
    expect(sortAttrs(got!.AttributeDefinitions)).toEqual(sortAttrs(want.AttributeDefinitions));
    const gsi = (defs?: TableDef['GlobalSecondaryIndexes']) =>
      (defs ?? []).map((g) => ({ IndexName: g.IndexName, KeySchema: g.KeySchema, Projection: g.Projection }));
    expect(gsi(got!.GlobalSecondaryIndexes)).toEqual(gsi(want.GlobalSecondaryIndexes));
  });
});

describe('Lambda package', () => {
  it('contains the Python handlers but no tests or caches', () => {
    synth(PROD);
    const outdir = lastApp.synth().directory;
    const assets = readdirSync(outdir).filter((d) => d.startsWith('asset.'));
    const code = assets
      .map((d) => path.join(outdir, d))
      .find((d) => existsSync(path.join(d, 'ingestion', 'handler.py')));
    expect(code).toBeDefined();
    const entries = readdirSync(code!, { recursive: true }).map(String);
    expect(entries).toContain(path.join('shared', 'config.py'));
    expect(entries.some((e) => e.startsWith('tests') || e.includes('__pycache__') || e.endsWith('.pyc'))).toBe(false);
  });
});

describe('PmlResources (non-production)', () => {
  const t = synth(DEV);

  it('uses generated names, no deletion protection, and removes data with the branch', () => {
    const tables = Object.values(t.findResources('AWS::DynamoDB::Table'));
    expect(tables).toHaveLength(5);
    for (const table of tables) {
      expect(table.Properties.TableName).toBeUndefined();
      expect(table.Properties.DeletionProtectionEnabled).toBe(false);
      expect(table.DeletionPolicy).toBe('Delete');
    }
    t.resourceCountIs('AWS::SNS::Subscription', 0);
    const secret = Object.values(t.findResources('AWS::SecretsManager::Secret'))[0];
    expect(secret.Properties.Name).toBeUndefined();
    expect(secret.DeletionPolicy).toBe('Delete');
  });
});
