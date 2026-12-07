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

  it('derives the integration secret prefix per environment and validates integration limits', () => {
    expect(loadSettings(PROD).integrationSecretPrefix).toBe('pjsmidnightlabs/prod');
    expect(loadSettings(DEV).integrationSecretPrefix).toBe('pjsmidnightlabs/feature-x');
    expect(loadSettings({}).integrationSecretPrefix).toBe('pjsmidnightlabs/sandbox');
    expect(loadSettings({}).integrationReconcileHours).toBe(1);
    expect(() => loadSettings({ PML_INTEGRATION_RECONCILE_HOURS: '0' })).toThrow(/PML_INTEGRATION_RECONCILE_HOURS/);
    expect(() => loadSettings({ PML_INTEGRATION_PROCESSOR_MAX_CONCURRENCY: '1' })).toThrow(
      /PML_INTEGRATION_PROCESSOR_MAX_CONCURRENCY/,
    );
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
    // HTTP routes only: the WebSocket API's $connect/$disconnect/$default routes are checked separately.
    const routes = Object.values(t.findResources('AWS::ApiGatewayV2::Route'))
      .map((r) => r.Properties as { RouteKey: string; AuthorizationType: string })
      .filter((r) => !r.RouteKey.startsWith('$'));
    // 40 v0.1/v0.2 routes + 64 v0.3 dashboard routes + 2 QA ingestion routes
    // + 61 v0.4 dashboard routes + 2 integration webhook routes (HEAD and POST).
    expect(routes).toHaveLength(169);
    const open = new Set([
      'POST /v1/report',
      'POST /v1/github/webhook',
      'POST /v1/qa/reports',
      'POST /v1/qa/reports/uploads',
      'HEAD /v1/integrations/trello/webhooks/{connectionId}',
      'POST /v1/integrations/trello/webhooks/{connectionId}',
    ]);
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
    t.resourceCountIs('AWS::CloudWatch::Alarm', 20);
    t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: 'pjsmidnightlabs-prod-dlq-not-empty' });
    t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: 'pjsmidnightlabs-prod-github-dlq-not-empty' });
    t.hasResourceProperties('AWS::Logs::MetricFilter', {
      FilterPattern: Match.stringLikeRegexp('webhook signature invalid'),
    });
    t.hasResourceProperties('AWS::SNS::Subscription', { Protocol: 'email', Endpoint: 'ops@example.com' });
  });

  // ---------------------------------------------------------------- v0.3: QA Manager and real-time
  const policyOf = (prefix: string): string => {
    const found = Object.entries(t.findResources('AWS::IAM::Policy')).find(([id]) => id.startsWith(prefix));
    expect(found).toBeDefined();
    return JSON.stringify(found![1]);
  };
  const functionByHandler = (handler: string) => {
    const found = Object.values(t.findResources('AWS::Lambda::Function')).find((f) => f.Properties.Handler === handler);
    expect(found).toBeDefined();
    return found!.Properties as { Environment: { Variables: Record<string, unknown> }; Timeout: number };
  };

  it('keeps QA evidence in a private, TLS-only, encrypted, retained bucket with lifecycle rules', () => {
    t.resourceCountIs('AWS::S3::Bucket', 1);
    t.hasResource('AWS::S3::Bucket', {
      DeletionPolicy: 'Retain',
      UpdateReplacePolicy: 'Retain',
      Properties: Match.objectLike({
        PublicAccessBlockConfiguration: {
          BlockPublicAcls: true,
          BlockPublicPolicy: true,
          IgnorePublicAcls: true,
          RestrictPublicBuckets: true,
        },
        BucketEncryption: {
          ServerSideEncryptionConfiguration: [{ ServerSideEncryptionByDefault: { SSEAlgorithm: 'AES256' } }],
        },
        OwnershipControls: { Rules: [{ ObjectOwnership: 'BucketOwnerEnforced' }] },
        LifecycleConfiguration: {
          Rules: Match.arrayWith([
            Match.objectLike({ Prefix: 'acct/', ExpirationInDays: 365, Status: 'Enabled' }),
            Match.objectLike({ AbortIncompleteMultipartUpload: { DaysAfterInitiation: 1 } }),
          ]),
        },
      }),
    });
    const bucket = Object.values(t.findResources('AWS::S3::Bucket'))[0];
    expect(bucket.Properties.VersioningConfiguration).toBeUndefined();
    expect(bucket.Properties.BucketName).toBeUndefined(); // generated: bucket names are global
    const cors = bucket.Properties.CorsConfiguration.CorsRules as Array<Record<string, unknown>>;
    expect(cors).toHaveLength(1);
    expect(cors[0].AllowedOrigins).toEqual(loadSettings(PROD).allowedOrigins);
    expect([...(cors[0].AllowedMethods as string[])].sort()).toEqual(['GET', 'POST']);
    expect(cors[0].AllowedHeaders).toEqual(['*']);
    expect(cors[0].MaxAge).toBe(3000);
    // No auto-delete custom resource, ever.
    expect(JSON.stringify(t.toJSON())).not.toContain('Custom::S3AutoDeleteObjects');
    t.hasResourceProperties('AWS::S3::BucketPolicy', {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({ Effect: 'Deny', Condition: { Bool: { 'aws:SecureTransport': 'false' } } }),
        ]),
      },
    });
  });

  it('creates the QA reports queue and dead-letter queue like the events queue', () => {
    t.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'pjsmidnightlabs-qa-reports',
      VisibilityTimeout: 360,
      MessageRetentionPeriod: 345600,
      SqsManagedSseEnabled: true,
      RedrivePolicy: Match.objectLike({ maxReceiveCount: 5 }),
    });
    t.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'pjsmidnightlabs-qa-reports-dlq',
      MessageRetentionPeriod: 1209600,
    });
    expect(functionByHandler('qa.processor.handler').Timeout * 6).toBeLessThanOrEqual(360);
  });

  it('runs the QA functions with the expected configuration and event source', () => {
    const ingest = functionByHandler('qa.ingest.handler');
    expect(Object.keys(ingest.Environment.Variables)).toEqual(
      expect.arrayContaining(['QA_QUEUE_URL', 'QA_EVIDENCE_BUCKET']),
    );
    const processor = functionByHandler('qa.processor.handler');
    expect(processor.Timeout).toBe(60);
    expect(Object.keys(processor.Environment.Variables)).toEqual(
      expect.arrayContaining(['QA_DLQ_URL', 'QA_EVIDENCE_BUCKET', 'REALTIME_ENDPOINT']),
    );
    t.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'qa.processor.handler',
      MemorySize: 512,
      FunctionName: 'pjsmidnightlabs-prod-qa-processor',
    });
    t.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
      BatchSize: 5,
      FunctionResponseTypes: ['ReportBatchItemFailures'],
      EventSourceArn: { 'Fn::GetAtt': [Match.stringLikeRegexp('^PmlQaReportsQueue'), 'Arn'] },
    });
  });

  it('limits S3 access to acct/* objects and never grants bucket listing', () => {
    for (const prefix of [
      'PmlDashboardFunctionServiceRoleDefaultPolicy',
      'PmlQaProcessorFunctionServiceRoleDefaultPolicy',
      'PmlQaIngestionFunctionServiceRoleDefaultPolicy',
    ]) {
      const found = Object.entries(t.findResources('AWS::IAM::Policy')).find(([id]) => id.startsWith(prefix))!;
      const statements = found[1].Properties.PolicyDocument.Statement as Array<{
        Action: string | string[];
        Resource: unknown;
      }>;
      const s3Statements = statements.filter((st) => [st.Action].flat().some((a) => a.startsWith('s3:')));
      expect(s3Statements.length).toBeGreaterThan(0);
      for (const st of s3Statements) {
        expect([st.Action].flat().some((a) => a.startsWith('s3:List') || a.startsWith('s3:GetBucket'))).toBe(false);
        const resources = [st.Resource].flat();
        expect(resources).toHaveLength(1);
        expect(JSON.stringify(resources[0])).toMatch(/\/acct\/\*"\]\]\}$/);
      }
    }
    const dashboard = policyOf('PmlDashboardFunctionServiceRoleDefaultPolicy');
    for (const action of ['s3:PutObject', 's3:GetObject', 's3:DeleteObject*']) expect(dashboard).toContain(action);
    const ingest = policyOf('PmlQaIngestionFunctionServiceRoleDefaultPolicy');
    expect(ingest).toContain('s3:PutObject');
    expect(ingest).not.toContain('s3:GetObject');
    expect(ingest).not.toContain('s3:DeleteObject');
    expect(ingest).not.toContain('dynamodb:Query');
    expect(policyOf('PmlQaProcessorFunctionServiceRoleDefaultPolicy')).toContain('dynamodb:BatchWriteItem');
  });

  it('routes QA report ingestion without JWT and QA dashboard routes behind Cognito', () => {
    const routes = Object.values(t.findResources('AWS::ApiGatewayV2::Route')).map(
      (r) => r.Properties as { RouteKey: string; AuthorizationType: string; Target: unknown },
    );
    const byKey = new Map(routes.map((r) => [r.RouteKey, r]));
    for (const key of ['POST /v1/qa/reports', 'POST /v1/qa/reports/uploads']) {
      expect(byKey.get(key)?.AuthorizationType).toBe('NONE');
    }
    const qaDashboard = routes.filter((r) => r.RouteKey.includes(' /v1/qa/projects/'));
    expect(qaDashboard.length).toBeGreaterThan(50);
    for (const route of qaDashboard) expect(route.AuthorizationType).toBe('JWT');
    for (const key of [
      'GET /v1/notifications',
      'POST /v1/notifications/{notificationId}/dismiss',
      'POST /v1/realtime/ticket',
    ]) {
      expect(byKey.get(key)?.AuthorizationType).toBe('JWT');
    }
    // v0.3 dashboard routes share one API-scoped permission (Lambda resource policies are limited to 20 KB).
    const dashboardPermissions = Object.values(t.findResources('AWS::Lambda::Permission')).filter((p) =>
      JSON.stringify(p.Properties.FunctionName).includes('PmlDashboardFunction'),
    );
    expect(dashboardPermissions.length).toBeLessThan(45);
  });

  it('creates the WebSocket API with ticket-authenticated $connect and publishers that can post to connections', () => {
    t.resourceCountIs('AWS::ApiGatewayV2::Api', 2);
    t.hasResourceProperties('AWS::ApiGatewayV2::Api', {
      ProtocolType: 'WEBSOCKET',
      Name: 'pjsmidnightlabs-prod-realtime',
    });
    const wsRoutes = Object.values(t.findResources('AWS::ApiGatewayV2::Route'))
      .map((r) => r.Properties as { RouteKey: string; AuthorizationType?: string })
      .filter((r) => r.RouteKey.startsWith('$'));
    expect(wsRoutes.map((r) => r.RouteKey).sort()).toEqual(['$connect', '$default', '$disconnect']);
    expect(wsRoutes.find((r) => r.RouteKey === '$connect')!.AuthorizationType).toBe('NONE');
    t.hasResourceProperties('AWS::ApiGatewayV2::Stage', {
      StageName: 'prod',
      AutoDeploy: true,
      DefaultRouteSettings: { ThrottlingRateLimit: 50, ThrottlingBurstLimit: 100 },
    });
    t.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'realtime.service.ws_handler',
      FunctionName: 'pjsmidnightlabs-prod-realtime',
      Timeout: 10,
    });
    const realtime = policyOf('PmlRealtimeFunctionServiceRoleDefaultPolicy');
    for (const action of ['dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:DeleteItem', 'dynamodb:Query']) {
      expect(realtime).toContain(action);
    }
    expect(realtime).not.toContain('dynamodb:UpdateItem');
    for (const handler of [
      'dashboard.handler.handler',
      'processor.handler.handler',
      'github.processor.handler',
      'qa.processor.handler',
    ]) {
      expect(JSON.stringify(functionByHandler(handler).Environment.Variables.REALTIME_ENDPOINT)).toMatch(
        /https:\/\/.*execute-api.*\/prod/,
      );
    }
    for (const prefix of [
      'PmlDashboardFunctionServiceRoleDefaultPolicy',
      'PmlProcessorFunctionServiceRoleDefaultPolicy',
      'PmlGitHubProcessorFunctionServiceRoleDefaultPolicy',
      'PmlQaProcessorFunctionServiceRoleDefaultPolicy',
    ]) {
      expect(policyOf(prefix)).toContain('execute-api:ManageConnections');
    }
    expect(policyOf('PmlQaIngestionFunctionServiceRoleDefaultPolicy')).not.toContain('execute-api');
    t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: 'pjsmidnightlabs-prod-realtime-errors' });
    t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: 'pjsmidnightlabs-prod-qa-dlq-not-empty' });
    t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: 'pjsmidnightlabs-prod-qa-processor-errors' });
  });

  // ---------------------------------------------------------------- v0.4: Integration Engine
  const statementsOf = (prefix: string) => {
    const found = Object.entries(t.findResources('AWS::IAM::Policy')).find(([id]) => id.startsWith(prefix));
    expect(found).toBeDefined();
    return found![1].Properties.PolicyDocument.Statement as Array<{ Action: string | string[]; Resource: unknown }>;
  };
  const secretStatements = (prefix: string) =>
    statementsOf(prefix).filter((st) => [st.Action].flat().some((a) => a.startsWith('secretsmanager:')));

  it('creates the integration-sync queue and dead-letter queue (SSE, TLS-only) with a partial-batch consumer', () => {
    t.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'pjsmidnightlabs-integration-sync',
      VisibilityTimeout: 720,
      MessageRetentionPeriod: 345600,
      SqsManagedSseEnabled: true,
      RedrivePolicy: Match.objectLike({
        maxReceiveCount: 5,
        deadLetterTargetArn: { 'Fn::GetAtt': [Match.stringLikeRegexp('^PmlIntegrationSyncDeadLetterQueue'), 'Arn'] },
      }),
    });
    t.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'pjsmidnightlabs-integration-sync-dlq',
      MessageRetentionPeriod: 1209600,
      SqsManagedSseEnabled: true,
    });
    const queuePolicies = Object.values(t.findResources('AWS::SQS::QueuePolicy')).map((p) => JSON.stringify(p));
    for (const queue of ['PmlIntegrationSyncQueue', 'PmlIntegrationSyncDeadLetterQueue']) {
      const policy = queuePolicies.find((p) => p.includes(`"${queue}`) && p.includes('aws:SecureTransport'));
      expect(policy, `${queue} enforces TLS`).toBeDefined();
    }
    t.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
      BatchSize: 5,
      FunctionResponseTypes: ['ReportBatchItemFailures'],
      ScalingConfig: { MaximumConcurrency: 2 },
      EventSourceArn: { 'Fn::GetAtt': [Match.stringLikeRegexp('^PmlIntegrationSyncQueue'), 'Arn'] },
    });
    const processor = functionByHandler('integrations.processor.handler');
    expect(processor.Timeout * 6).toBeLessThanOrEqual(720);
    expect(Object.keys(processor.Environment.Variables)).toEqual(
      expect.arrayContaining([
        'INTEGRATION_QUEUE_URL',
        'INTEGRATION_DLQ_URL',
        'INTEGRATION_SECRET_PREFIX',
        'INTEGRATION_WEBHOOK_BASE_URL',
        'REALTIME_ENDPOINT',
      ]),
    );
    expect(processor.Environment.Variables.INTEGRATION_SECRET_PREFIX).toBe('pjsmidnightlabs/prod');
    t.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'integrations.processor.handler',
      FunctionName: 'pjsmidnightlabs-prod-integration-processor',
      Runtime: 'python3.13',
      Architectures: ['arm64'],
    });
    expect(policyOf('PmlIntegrationProcessorFunctionServiceRoleDefaultPolicy')).toContain(
      'execute-api:ManageConnections',
    );
  });

  it('runs the integration reconciler hourly with query-only table access', () => {
    t.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'integrations.processor.reconcile_handler',
      FunctionName: 'pjsmidnightlabs-prod-integration-reconcile',
    });
    t.hasResourceProperties('AWS::Events::Rule', {
      ScheduleExpression: 'rate(1 hour)',
      Targets: [Match.objectLike({ Arn: { 'Fn::GetAtt': [Match.stringLikeRegexp('^PmlIntegrationReconcile'), 'Arn'] } })],
    });
    const reconcile = policyOf('PmlIntegrationReconcileFunctionServiceRoleDefaultPolicy');
    expect(reconcile).toContain('dynamodb:Query');
    expect(reconcile).toContain('sqs:SendMessage');
    for (const denied of ['dynamodb:PutItem', 'dynamodb:UpdateItem', 'dynamodb:DeleteItem', 'secretsmanager:']) {
      expect(reconcile).not.toContain(denied);
    }
  });

  it('serves the public Trello webhook (HEAD and POST) without an authorizer, throttled per route', () => {
    const routes = Object.values(t.findResources('AWS::ApiGatewayV2::Route')).map(
      (r) => r.Properties as { RouteKey: string; AuthorizationType: string; AuthorizerId?: unknown },
    );
    const path = '/v1/integrations/trello/webhooks/{connectionId}';
    for (const method of ['HEAD', 'POST']) {
      const route = routes.find((r) => r.RouteKey === `${method} ${path}`);
      expect(route, `${method} ${path}`).toBeDefined();
      expect(route!.AuthorizationType).toBe('NONE');
      expect(route!.AuthorizerId).toBeUndefined();
    }
    // Every other integration route is a dashboard route behind Cognito.
    for (const route of routes.filter((r) => r.RouteKey.includes(' /v1/integrations') && !r.RouteKey.endsWith(path))) {
      expect(route.AuthorizationType).toBe('JWT');
    }
    t.hasResourceProperties('AWS::ApiGatewayV2::Stage', {
      StageName: '$default',
      RouteSettings: {
        [`HEAD ${path}`]: { ThrottlingRateLimit: 20, ThrottlingBurstLimit: 40 },
        [`POST ${path}`]: { ThrottlingRateLimit: 20, ThrottlingBurstLimit: 40 },
      },
    });
    t.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'integrations.webhook.handler',
      FunctionName: 'pjsmidnightlabs-prod-integration-webhook',
    });
    const webhook = policyOf('PmlIntegrationWebhookFunctionServiceRoleDefaultPolicy');
    expect(webhook).toContain('dynamodb:GetItem');
    for (const denied of ['dynamodb:PutItem', 'dynamodb:UpdateItem', 'dynamodb:Query', 'secretsmanager:PutSecretValue']) {
      expect(webhook).not.toContain(denied);
    }
  });

  it('scopes integration secret access to the deployment prefix, never a wildcard secret', () => {
    const expectedResource = {
      'Fn::Join': [
        '',
        [
          'arn:',
          { Ref: 'AWS::Partition' },
          ':secretsmanager:us-west-1:123456789012:secret:pjsmidnightlabs/prod/integrations/*',
        ],
      ],
    };
    const cases: Array<[string, string[]]> = [
      [
        'PmlDashboardFunctionServiceRoleDefaultPolicy',
        [
          'secretsmanager:CreateSecret',
          'secretsmanager:PutSecretValue',
          'secretsmanager:GetSecretValue',
          'secretsmanager:DeleteSecret',
          'secretsmanager:DescribeSecret',
          'secretsmanager:TagResource',
        ],
      ],
      ['PmlIntegrationProcessorFunctionServiceRoleDefaultPolicy', ['secretsmanager:GetSecretValue']],
      ['PmlIntegrationWebhookFunctionServiceRoleDefaultPolicy', ['secretsmanager:GetSecretValue']],
    ];
    for (const [prefix, actions] of cases) {
      const integration = secretStatements(prefix).filter((st) => JSON.stringify(st.Resource).includes('/integrations/'));
      expect(integration).toHaveLength(1);
      expect([integration[0].Action].flat().sort()).toEqual([...actions].sort());
      expect(integration[0].Resource).toEqual(expectedResource);
    }
    // No role anywhere has secretsmanager:* or a secret resource that is a bare wildcard.
    for (const policy of Object.values(t.findResources('AWS::IAM::Policy'))) {
      const statements = policy.Properties.PolicyDocument.Statement as Array<{ Action: unknown; Resource: unknown }>;
      for (const st of statements) {
        const actions = [st.Action].flat() as string[];
        if (!actions.some((a) => a.startsWith('secretsmanager:'))) continue;
        expect(actions).not.toContain('secretsmanager:*');
        for (const resource of [st.Resource].flat()) {
          expect(resource).not.toBe('*');
          expect(JSON.stringify(resource)).not.toMatch(/:secret:\*/);
        }
      }
    }
    // Only the dashboard may create, change or delete integration secrets.
    for (const prefix of [
      'PmlIntegrationProcessorFunctionServiceRoleDefaultPolicy',
      'PmlIntegrationWebhookFunctionServiceRoleDefaultPolicy',
      'PmlIntegrationReconcileFunctionServiceRoleDefaultPolicy',
      'PmlGitHubProcessorFunctionServiceRoleDefaultPolicy',
      'PmlQaProcessorFunctionServiceRoleDefaultPolicy',
    ]) {
      const doc = policyOf(prefix);
      for (const action of ['CreateSecret', 'PutSecretValue', 'DeleteSecret']) {
        expect(doc).not.toContain(`secretsmanager:${action}`);
      }
    }
    // The dashboard sends manual sync jobs and reads linked items in bounded batches.
    const dashboard = policyOf('PmlDashboardFunctionServiceRoleDefaultPolicy');
    expect(dashboard).toContain('dynamodb:BatchGetItem');
    const dashboardFn = functionByHandler('dashboard.handler.handler');
    expect(Object.keys(dashboardFn.Environment.Variables)).toEqual(
      expect.arrayContaining(['INTEGRATION_QUEUE_URL', 'INTEGRATION_SECRET_PREFIX', 'INTEGRATION_WEBHOOK_BASE_URL']),
    );
  });

  it('registers every v0.4 dashboard route behind Cognito through the shared API-scoped permission', () => {
    const routes = Object.values(t.findResources('AWS::ApiGatewayV2::Route')).map(
      (r) => r.Properties as { RouteKey: string; AuthorizationType: string },
    );
    const byKey = new Map(routes.map((r) => [r.RouteKey, r]));
    for (const key of [
      'POST /v1/projects/{projectId}/tasks/bulk',
      'POST /v1/projects/{projectId}/tasks/import/github-issues',
      'GET /v1/projects/{projectId}/tasks/{taskId}',
      'POST /v1/integrations/trello',
      'GET /v1/integrations/conflicts',
      'GET /v1/integrations/{connectionId}',
      'GET /v1/tasks',
      'GET /v1/work/overview',
    ]) {
      expect(byKey.get(key)?.AuthorizationType, key).toBe('JWT');
    }
    const dashboardPermissions = Object.values(t.findResources('AWS::Lambda::Permission')).filter((p) =>
      JSON.stringify(p.Properties.FunctionName).includes('PmlDashboardFunction'),
    );
    expect(dashboardPermissions.length).toBeLessThan(45);
  });

  it('alarms on the integration dead-letter queue and function errors', () => {
    for (const name of [
      'integration-dlq-not-empty',
      'integration-processor-errors',
      'integration-webhook-errors',
      'integration-reconcile-errors',
    ]) {
      t.hasResourceProperties('AWS::CloudWatch::Alarm', { AlarmName: `pjsmidnightlabs-prod-${name}` });
    }
    t.hasResourceProperties('AWS::CloudWatch::Alarm', {
      AlarmName: 'pjsmidnightlabs-prod-integration-dlq-not-empty',
      MetricName: 'ApproximateNumberOfMessagesVisible',
      Threshold: 0,
      Dimensions: [
        { Name: 'QueueName', Value: { 'Fn::GetAtt': [Match.stringLikeRegexp('^PmlIntegrationSyncDeadLetterQueue'), 'QueueName'] } },
      ],
    });
  });

  it('exposes the QA report and real-time URLs as outputs', () => {
    const outputs = t.toJSON().Outputs as Record<string, { Value: unknown }>;
    const key = (name: string) => Object.keys(outputs).find((k) => k.startsWith(`Pml${name}`));
    expect(key('RealtimeUrl')).toBeDefined();
    expect(JSON.stringify(outputs[key('RealtimeUrl')!].Value)).toContain('wss://');
    expect(JSON.stringify(outputs[key('QaReportUrl')!].Value)).toContain('/v1/qa/reports');
    expect(key('QaEvidenceBucketName')).toBeDefined();
    expect(JSON.stringify(outputs[key('IntegrationWebhookUrl')!].Value)).toContain('/v1/integrations/trello/webhooks/');
    expect(key('IntegrationSyncQueueUrl')).toBeDefined();
    expect(key('IntegrationSyncDeadLetterQueueUrl')).toBeDefined();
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
    const bucket = Object.values(t.findResources('AWS::S3::Bucket'))[0];
    expect(bucket.DeletionPolicy).toBe('Delete');
    expect(JSON.stringify(t.toJSON())).not.toContain('Custom::S3AutoDeleteObjects');
    for (const queue of Object.values(t.findResources('AWS::SQS::Queue'))) {
      expect(queue.Properties.QueueName).toBeUndefined();
    }
    // Each branch only reaches its own integration secrets.
    const processor = Object.values(t.findResources('AWS::Lambda::Function')).find(
      (f) => f.Properties.Handler === 'integrations.processor.handler',
    );
    expect(processor!.Properties.Environment.Variables.INTEGRATION_SECRET_PREFIX).toBe('pjsmidnightlabs/feature-x');
    expect(JSON.stringify(t.findResources('AWS::IAM::Policy'))).toContain(
      ':secret:pjsmidnightlabs/feature-x/integrations/*',
    );
    expect(JSON.stringify(t.findResources('AWS::IAM::Policy'))).not.toContain(':secret:pjsmidnightlabs/prod/');
  });
});
