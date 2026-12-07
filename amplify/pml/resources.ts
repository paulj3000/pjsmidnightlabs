import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import { CfnOutput, Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpJwtAuthorizer } from 'aws-cdk-lib/aws-apigatewayv2-authorizers';
import { HttpLambdaIntegration, WebSocketLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as cwActions from 'aws-cdk-lib/aws-cloudwatch-actions';
import type * as cognito from 'aws-cdk-lib/aws-cognito';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { SqsEventSource } from 'aws-cdk-lib/aws-lambda-event-sources';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import * as sns from 'aws-cdk-lib/aws-sns';
import * as subscriptions from 'aws-cdk-lib/aws-sns-subscriptions';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import { Construct } from 'constructs';
import type { PmlSettings } from './settings';

/** Repository `backend/` directory: the Python Lambda code, deployed unchanged. */
export const BACKEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'backend');

export interface PmlResourcesProps {
  settings: PmlSettings;
  userPool: cognito.IUserPool;
  userPoolClient: cognito.IUserPoolClient;
  /** Override for tests; defaults to BACKEND_DIR. */
  codePath?: string;
}

const DASHBOARD_ROUTES: Array<[apigwv2.HttpMethod, string]> = [
  [apigwv2.HttpMethod.GET, '/v1/account'],
  [apigwv2.HttpMethod.PATCH, '/v1/account'],
  [apigwv2.HttpMethod.GET, '/v1/dashboard'],
  [apigwv2.HttpMethod.GET, '/v1/agents'],
  [apigwv2.HttpMethod.GET, '/v1/agents/{agentId}'],
  [apigwv2.HttpMethod.GET, '/v1/agents/{agentId}/messages'],
  [apigwv2.HttpMethod.GET, '/v1/messages'],
  [apigwv2.HttpMethod.GET, '/v1/messages/{messageId}'],
  [apigwv2.HttpMethod.GET, '/v1/api-keys'],
  [apigwv2.HttpMethod.POST, '/v1/api-keys'],
  [apigwv2.HttpMethod.POST, '/v1/api-keys/{keyId}/rotate'],
  [apigwv2.HttpMethod.DELETE, '/v1/api-keys/{keyId}'],
  // v0.2: overview, projects, activity, GitHub
  [apigwv2.HttpMethod.GET, '/v1/overview'],
  [apigwv2.HttpMethod.GET, '/v1/agents/{agentId}/correlation'],
  [apigwv2.HttpMethod.GET, '/v1/agents/{agentId}/executions'],
  [apigwv2.HttpMethod.GET, '/v1/projects'],
  [apigwv2.HttpMethod.POST, '/v1/projects'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/projects/{projectId}'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/archive'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/overview'],
  [apigwv2.HttpMethod.PUT, '/v1/projects/{projectId}/repositories/{repoId}'],
  [apigwv2.HttpMethod.DELETE, '/v1/projects/{projectId}/repositories/{repoId}'],
  [apigwv2.HttpMethod.PUT, '/v1/projects/{projectId}/agents/{agentId}'],
  [apigwv2.HttpMethod.DELETE, '/v1/projects/{projectId}/agents/{agentId}'],
  [apigwv2.HttpMethod.GET, '/v1/activity'],
  [apigwv2.HttpMethod.GET, '/v1/audit'],
  [apigwv2.HttpMethod.GET, '/v1/github'],
  [apigwv2.HttpMethod.POST, '/v1/github/installations'],
  [apigwv2.HttpMethod.DELETE, '/v1/github/installations/{installationId}'],
  [apigwv2.HttpMethod.POST, '/v1/github/installations/{installationId}/refresh'],
  [apigwv2.HttpMethod.GET, '/v1/github/repositories'],
  [apigwv2.HttpMethod.POST, '/v1/github/repositories'],
  [apigwv2.HttpMethod.GET, '/v1/github/repositories/{repoId}'],
  [apigwv2.HttpMethod.DELETE, '/v1/github/repositories/{repoId}'],
  [apigwv2.HttpMethod.POST, '/v1/github/repositories/{repoId}/sync'],
  [apigwv2.HttpMethod.GET, '/v1/github/repositories/{repoId}/pulls/{number}'],
  [apigwv2.HttpMethod.GET, '/v1/github/repositories/{repoId}/{resource}'],
];

/**
 * Dashboard routes added from v0.3 on (notifications, real-time tickets, QA Manager). Same Cognito JWT
 * authorizer and dashboard function as DASHBOARD_ROUTES, but through one API-scoped Lambda permission
 * instead of one permission per route, which keeps the dashboard function's resource policy far below
 * Lambda's 20 KB limit. backend/tests/test_qa_routes.py checks both lists against the handler's routes.
 */
const DASHBOARD_ROUTES_V3: Array<[apigwv2.HttpMethod, string]> = [
  [apigwv2.HttpMethod.GET, '/v1/notifications'],
  [apigwv2.HttpMethod.POST, '/v1/notifications/{notificationId}/dismiss'],
  [apigwv2.HttpMethod.POST, '/v1/realtime/ticket'],
  [apigwv2.HttpMethod.GET, '/v1/qa/overview'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/summary'],
  [apigwv2.HttpMethod.GET, '/v1/qa/agents/{agentId}'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/settings'],
  [apigwv2.HttpMethod.PUT, '/v1/qa/projects/{projectId}/settings'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/plans'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/plans'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/plans/{planId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/qa/projects/{projectId}/plans/{planId}'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/plans/{planId}/archive'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/plans/{planId}/duplicate'],
  [apigwv2.HttpMethod.PUT, '/v1/qa/projects/{projectId}/plans/{planId}/cases'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/cases'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/cases'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/cases/import'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/cases/export'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/cases/{caseId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/qa/projects/{projectId}/cases/{caseId}'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/cases/{caseId}/archive'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/cases/{caseId}/versions'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/cases/{caseId}/versions/{version}'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/runs'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/runs'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/runs/{runId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/qa/projects/{projectId}/runs/{runId}'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/runs/{runId}/complete'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}'],
  [apigwv2.HttpMethod.PUT, '/v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}/finalize'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}/correct'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/defects'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/defects'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/defects/{defectId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/qa/projects/{projectId}/defects/{defectId}'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/defects/{defectId}/retest'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/defects/{defectId}/github'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/defects/{defectId}/issue-draft'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/evidence'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/evidence/uploads'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/evidence/{evidenceId}/complete'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/evidence/{evidenceId}/download'],
  [apigwv2.HttpMethod.DELETE, '/v1/qa/projects/{projectId}/evidence/{evidenceId}'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/automated/reports'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/automated/reports/{reportId}'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/automated/reports/{reportId}/results'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/automated/summary'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/regression/rules'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/regression/rules'],
  [apigwv2.HttpMethod.PATCH, '/v1/qa/projects/{projectId}/regression/rules/{ruleId}'],
  [apigwv2.HttpMethod.DELETE, '/v1/qa/projects/{projectId}/regression/rules/{ruleId}'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/regression/recommendations'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/regression/recommendations'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/regression/recommendations/{recId}'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/regression/recommendations/{recId}/decision'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/releases'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/releases'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/releases/{rcId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/qa/projects/{projectId}/releases/{rcId}'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/releases/{rcId}/assess'],
  [apigwv2.HttpMethod.GET, '/v1/qa/projects/{projectId}/releases/{rcId}/assessments'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/releases/{rcId}/decision'],
];

/** DynamoDB actions on the platform table for code that reads and writes projects, activity and GitHub data. */
const PLATFORM_RW = [
  'dynamodb:GetItem',
  'dynamodb:PutItem',
  'dynamodb:UpdateItem',
  'dynamodb:DeleteItem',
  'dynamodb:Query',
] as const;

/** Access-log format: deliberately no headers, query strings or bodies (no credentials in logs). */
const ACCESS_LOG_FORMAT = JSON.stringify({
  requestId: '$context.requestId',
  ip: '$context.identity.sourceIp',
  routeKey: '$context.routeKey',
  status: '$context.status',
  latencyMs: '$context.responseLatency',
  bytes: '$context.responseLength',
  integrationError: '$context.integrationErrorMessage',
  authorizerError: '$context.authorizer.error',
  time: '$context.requestTime',
});

/**
 * Everything the reporting platform needs besides Cognito (which Amplify's defineAuth owns):
 * HTTP API, SQS queues + DLQs, five DynamoDB tables, Python Lambdas, the GitHub App secret, alarms.
 * Ported 1:1 from the former SAM template (see docs/architecture/adr/0010-amplify-gen2-backend.md);
 * v0.2 resources (platform table, GitHub queue, secret, webhook/processor/reconcile functions) are additive
 * and leave the original tables untouched (docs/architecture/adr/0013-platform-single-table.md).
 */
export class PmlResources extends Construct {
  readonly accountsTable: dynamodb.Table;
  readonly apiKeysTable: dynamodb.Table;
  readonly agentsTable: dynamodb.Table;
  readonly messagesTable: dynamodb.Table;
  readonly platformTable: dynamodb.Table;
  readonly queue: sqs.Queue;
  readonly deadLetterQueue: sqs.Queue;
  readonly ingestionFunction: lambda.Function;
  readonly processorFunction: lambda.Function;
  readonly dashboardFunction: lambda.Function;
  readonly githubQueue: sqs.Queue;
  readonly githubDeadLetterQueue: sqs.Queue;
  readonly githubAppSecret: secretsmanager.Secret;
  readonly githubWebhookFunction: lambda.Function;
  readonly githubProcessorFunction: lambda.Function;
  readonly githubReconcileFunction: lambda.Function;
  readonly httpApi: apigwv2.HttpApi;
  readonly alarmTopic: sns.Topic;
  readonly apiUrl: string;
  readonly reportUrl: string;
  readonly githubWebhookUrl: string;
  // v0.3: QA Manager and real-time notifications
  readonly qaEvidenceBucket: s3.Bucket;
  readonly qaQueue: sqs.Queue;
  readonly qaDeadLetterQueue: sqs.Queue;
  readonly qaIngestionFunction: lambda.Function;
  readonly qaProcessorFunction: lambda.Function;
  readonly realtimeFunction: lambda.Function;
  readonly webSocketApi: apigwv2.WebSocketApi;
  readonly qaReportUrl: string;
  readonly realtimeUrl: string;

  constructor(scope: Construct, id: string, props: PmlResourcesProps) {
    super(scope, id);
    const { settings: s, userPool, userPoolClient } = props;
    const prod = s.isProduction;
    const keep = prod ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY;
    // Production keeps the names from the original specification; other branches/sandboxes get generated names.
    const name = (fixed: string): string | undefined => (prod ? fixed : undefined);
    const region = Stack.of(this).region;
    const issuer = `https://cognito-idp.${region}.amazonaws.com/${userPool.userPoolId}`;

    // ------------------------------------------------------------------ DynamoDB
    const tableDefaults = {
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
      deletionProtection: prod,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: prod },
      removalPolicy: keep,
    };

    this.accountsTable = new dynamodb.Table(this, 'AccountsTable', {
      ...tableDefaults,
      tableName: name('pml-accounts'),
      partitionKey: { name: 'pk', type: dynamodb.AttributeType.STRING },
      timeToLiveAttribute: 'expires_at',
    });

    this.apiKeysTable = new dynamodb.Table(this, 'ApiKeysTable', {
      ...tableDefaults,
      tableName: name('pml-api-keys'),
      partitionKey: { name: 'key_id', type: dynamodb.AttributeType.STRING },
    });
    this.apiKeysTable.addGlobalSecondaryIndex({
      indexName: 'account-index',
      partitionKey: { name: 'account_id', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'created_at', type: dynamodb.AttributeType.STRING },
      // key_hash is intentionally NOT projected into the listing index.
      projectionType: dynamodb.ProjectionType.INCLUDE,
      nonKeyAttributes: [
        'name',
        'prefix',
        'status',
        'last_used_at',
        'expires_at',
        'revoked_at',
        'rotated_from',
        'rotated_to',
      ],
    });

    this.agentsTable = new dynamodb.Table(this, 'AgentsTable', {
      ...tableDefaults,
      tableName: name('pml-agents'),
      partitionKey: { name: 'account_id', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'agent_id', type: dynamodb.AttributeType.STRING },
    });

    this.messagesTable = new dynamodb.Table(this, 'MessagesTable', {
      ...tableDefaults,
      tableName: name('pml-messages'),
      partitionKey: { name: 'account_id', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'message_id', type: dynamodb.AttributeType.STRING },
      timeToLiveAttribute: 'expires_at',
    });
    this.messagesTable.addGlobalSecondaryIndex({
      indexName: 'agent-index',
      partitionKey: { name: 'agent_key', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'message_id', type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    });

    // v0.2: projects, GitHub data, activity and audit share one table (see shared/platform_keys.py).
    this.platformTable = new dynamodb.Table(this, 'PlatformTable', {
      ...tableDefaults,
      tableName: name('pml-platform'),
      partitionKey: { name: 'pk', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'sk', type: dynamodb.AttributeType.STRING },
      timeToLiveAttribute: 'expires_at',
    });
    this.platformTable.addGlobalSecondaryIndex({
      indexName: 'gsi1',
      partitionKey: { name: 'gsi1pk', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'gsi1sk', type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    });

    // ------------------------------------------------------------------ SQS
    this.deadLetterQueue = new sqs.Queue(this, 'EventsDeadLetterQueue', {
      queueName: name('pjsmidnightlabs-agent-events-dlq'),
      retentionPeriod: Duration.days(14),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.queue = new sqs.Queue(this, 'EventsQueue', {
      queueName: name('pjsmidnightlabs-agent-events'),
      // 6x the processor timeout, per AWS guidance for Lambda event sources.
      visibilityTimeout: Duration.seconds(180),
      retentionPeriod: Duration.days(4),
      receiveMessageWaitTime: Duration.seconds(20),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      deadLetterQueue: { queue: this.deadLetterQueue, maxReceiveCount: 5 },
      removalPolicy: RemovalPolicy.DESTROY,
    });

    // GitHub webhook deliveries and sync jobs: a separate queue so GitHub bursts never delay agent reports.
    this.githubDeadLetterQueue = new sqs.Queue(this, 'GitHubDeadLetterQueue', {
      queueName: name('pjsmidnightlabs-github-events-dlq'),
      retentionPeriod: Duration.days(14),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.githubQueue = new sqs.Queue(this, 'GitHubQueue', {
      queueName: name('pjsmidnightlabs-github-events'),
      visibilityTimeout: Duration.seconds(720), // 6x the GitHub processor timeout
      retentionPeriod: Duration.days(4),
      receiveMessageWaitTime: Duration.seconds(20),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      deadLetterQueue: {
        queue: this.githubDeadLetterQueue,
        maxReceiveCount: 5,
      },
      removalPolicy: RemovalPolicy.DESTROY,
    });

    // v0.3: automated QA reports. A separate queue so large report bursts never delay agent reports.
    this.qaDeadLetterQueue = new sqs.Queue(this, 'QaReportsDeadLetterQueue', {
      queueName: name('pjsmidnightlabs-qa-reports-dlq'),
      retentionPeriod: Duration.days(14),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.qaQueue = new sqs.Queue(this, 'QaReportsQueue', {
      queueName: name('pjsmidnightlabs-qa-reports'),
      visibilityTimeout: Duration.seconds(360), // 6x the QA processor timeout
      retentionPeriod: Duration.days(4),
      receiveMessageWaitTime: Duration.seconds(20),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      deadLetterQueue: { queue: this.qaDeadLetterQueue, maxReceiveCount: 5 },
      removalPolicy: RemovalPolicy.DESTROY,
    });

    // ------------------------------------------------------------------ S3 (v0.3)
    // Private bucket for QA evidence and large uploaded test reports. Objects live under
    // acct/<account>/projects/<project>/... and are only reached through short-lived pre-signed URLs/POSTs
    // issued by the Lambdas. The name is generated (bucket names are global). The QA processor deletes
    // uploaded report artifacts once processed; the lifecycle rule below is the retention backstop.
    // Not emptied automatically: a non-production stack with objects left must be emptied before deletion.
    this.qaEvidenceBucket = new s3.Bucket(this, 'QaEvidenceBucket', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: false,
      objectOwnership: s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
      removalPolicy: keep,
      cors: [
        {
          allowedMethods: [s3.HttpMethods.POST, s3.HttpMethods.GET],
          allowedOrigins: s.allowedOrigins,
          allowedHeaders: ['*'],
          maxAge: 3000,
        },
      ],
      lifecycleRules: [
        { id: 'expire-qa-objects', prefix: 'acct/', expiration: Duration.days(s.qaEvidenceRetentionDays) },
        { id: 'abort-incomplete-multipart-uploads', abortIncompleteMultipartUploadAfter: Duration.days(1) },
      ],
    });

    // ------------------------------------------------------------------ GitHub App credentials
    // Created with a random webhook secret and empty App values; the owner fills in the App id, slug,
    // client id/secret and private key after registering the GitHub App (docs/github/github-app-setup.md).
    // Read only by the Lambdas below; never exposed to the website.
    this.githubAppSecret = new secretsmanager.Secret(this, 'GitHubAppSecret', {
      secretName: prod ? 'pjsmidnightlabs/prod/github-app' : undefined,
      description: 'GitHub App credentials (app_id, app_slug, client_id, client_secret, private_key, webhook_secret)',
      generateSecretString: {
        secretStringTemplate: JSON.stringify({
          app_id: '',
          app_slug: '',
          client_id: '',
          client_secret: '',
          private_key: '',
        }),
        generateStringKey: 'webhook_secret',
        passwordLength: 48,
        excludePunctuation: true,
      },
      removalPolicy: keep,
    });

    // ------------------------------------------------------------------ Lambda
    const code = lambda.Code.fromAsset(props.codePath ?? BACKEND_DIR, {
      exclude: ['tests', 'tests/**', '**/__pycache__', '**/*.pyc', 'requirements.txt'],
    });
    const commonEnv: Record<string, string> = {
      PML_ENVIRONMENT: s.environment,
      ACCOUNTS_TABLE: this.accountsTable.tableName,
      API_KEYS_TABLE: this.apiKeysTable.tableName,
      AGENTS_TABLE: this.agentsTable.tableName,
      MESSAGES_TABLE: this.messagesTable.tableName,
      MAX_AGENT_NAME_LENGTH: String(s.maxAgentNameLength),
      MAX_MESSAGE_LENGTH: String(s.maxMessageLength),
      MAX_REQUEST_BYTES: String(s.maxRequestBytes),
      MAX_DATA_DEPTH: String(s.maxDataDepth),
      DEFAULT_RATE_LIMIT_PER_MINUTE: String(s.defaultRateLimitPerMinute),
      DEFAULT_DAILY_MESSAGE_QUOTA: String(s.defaultDailyMessageQuota),
      DEFAULT_MAX_AGENTS: String(s.defaultMaxAgents),
      DEFAULT_MAX_API_KEYS: String(s.defaultMaxApiKeys),
      MESSAGE_RETENTION_DAYS: String(s.messageRetentionDays),
      PLATFORM_TABLE: this.platformTable.tableName,
      DEFAULT_MAX_PROJECTS: String(s.defaultMaxProjects),
      MAX_REPOSITORIES_PER_ACCOUNT: String(s.maxRepositoriesPerAccount),
      ACTIVITY_RETENTION_DAYS: String(s.activityRetentionDays),
      AUDIT_RETENTION_DAYS: String(s.auditRetentionDays),
      GITHUB_DATA_RETENTION_DAYS: String(s.githubDataRetentionDays),
    };

    const makeFunction = (
      id: string,
      shortName: string,
      opts: {
        handler: string;
        description: string;
        memory?: number;
        timeout?: number;
        env?: Record<string, string>;
      },
    ): lambda.Function => {
      const logGroup = new logs.LogGroup(this, `${id}Logs`, {
        logGroupName: prod ? `/aws/lambda/pjsmidnightlabs-prod-${shortName}` : undefined,
        retention: s.logRetention,
        removalPolicy: keep,
      });
      return new lambda.Function(this, id, {
        functionName: name(`pjsmidnightlabs-prod-${shortName}`),
        description: opts.description,
        runtime: lambda.Runtime.PYTHON_3_13,
        architecture: lambda.Architecture.ARM_64,
        handler: opts.handler,
        code,
        memorySize: opts.memory ?? 256,
        timeout: Duration.seconds(opts.timeout ?? 10),
        environment: { ...commonEnv, ...opts.env },
        logGroup,
      });
    };

    this.ingestionFunction = makeFunction('IngestionFunction', 'ingestion', {
      handler: 'ingestion.handler.handler',
      description: 'POST /v1/report - authenticates API keys, validates and enqueues reports',
      env: { QUEUE_URL: this.queue.queueUrl },
    });
    this.apiKeysTable.grant(this.ingestionFunction, 'dynamodb:GetItem', 'dynamodb:UpdateItem');
    this.accountsTable.grant(
      this.ingestionFunction,
      'dynamodb:GetItem',
      'dynamodb:UpdateItem',
      'dynamodb:PutItem',
      'dynamodb:DeleteItem',
    );
    this.queue.grant(this.ingestionFunction, 'sqs:SendMessage');

    this.processorFunction = makeFunction('ProcessorFunction', 'processor', {
      handler: 'processor.handler.handler',
      description: 'Consumes queued reports and stores them in DynamoDB',
      timeout: 30,
      env: { DLQ_URL: this.deadLetterQueue.queueUrl },
    });
    this.messagesTable.grant(this.processorFunction, 'dynamodb:PutItem');
    this.agentsTable.grant(this.processorFunction, 'dynamodb:GetItem', 'dynamodb:UpdateItem');
    // Activity events, executions, hosts and project auto-links (v0.2).
    this.platformTable.grant(
      this.processorFunction,
      'dynamodb:GetItem',
      'dynamodb:PutItem',
      'dynamodb:UpdateItem',
      'dynamodb:Query',
    );
    this.accountsTable.grant(this.processorFunction, 'dynamodb:GetItem', 'dynamodb:UpdateItem');
    this.apiKeysTable.grant(this.processorFunction, 'dynamodb:GetItem');
    this.deadLetterQueue.grant(this.processorFunction, 'sqs:SendMessage');
    this.processorFunction.addEventSource(
      new SqsEventSource(this.queue, {
        batchSize: 10,
        maxBatchingWindow: Duration.seconds(2),
        reportBatchItemFailures: true,
        maxConcurrency: s.processorMaxConcurrency,
      }),
    );

    this.dashboardFunction = makeFunction('DashboardFunction', 'dashboard', {
      handler: 'dashboard.handler.handler',
      description: 'Authenticated dashboard REST API (Cognito access tokens)',
      memory: 512,
      timeout: 15,
      env: {
        COGNITO_CLIENT_ID: userPoolClient.userPoolClientId,
        COGNITO_ISSUER: issuer,
        GITHUB_QUEUE_URL: this.githubQueue.queueUrl,
        GITHUB_APP_SECRET_ARN: this.githubAppSecret.secretArn,
      },
    });
    this.accountsTable.grant(this.dashboardFunction, 'dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:UpdateItem');
    this.apiKeysTable.grant(
      this.dashboardFunction,
      'dynamodb:GetItem',
      'dynamodb:PutItem',
      'dynamodb:UpdateItem',
      'dynamodb:Query',
      'dynamodb:BatchGetItem',
    );
    this.agentsTable.grant(this.dashboardFunction, 'dynamodb:GetItem', 'dynamodb:Query');
    this.messagesTable.grant(this.dashboardFunction, 'dynamodb:GetItem', 'dynamodb:Query');
    this.platformTable.grant(this.dashboardFunction, ...PLATFORM_RW);
    this.githubAppSecret.grantRead(this.dashboardFunction);
    this.githubQueue.grant(this.dashboardFunction, 'sqs:SendMessage');

    // GitHub webhook receiver: verifies the HMAC signature over the raw body and queues the delivery.
    this.githubWebhookFunction = makeFunction('GitHubWebhookFunction', 'github-webhook', {
      handler: 'github.webhook.handler',
      description: 'POST /v1/github/webhook - verifies GitHub signatures and queues deliveries',
      env: {
        GITHUB_QUEUE_URL: this.githubQueue.queueUrl,
        GITHUB_APP_SECRET_ARN: this.githubAppSecret.secretArn,
      },
    });
    this.githubAppSecret.grantRead(this.githubWebhookFunction);
    this.githubQueue.grant(this.githubWebhookFunction, 'sqs:SendMessage');

    // GitHub processor: applies deliveries, runs repository syncs (read-only GitHub API) and purges.
    this.githubProcessorFunction = makeFunction('GitHubProcessorFunction', 'github-processor', {
      handler: 'github.processor.handler',
      description: 'Applies GitHub webhook deliveries and repository syncs to the platform table',
      memory: 512,
      timeout: 120,
      env: {
        GITHUB_QUEUE_URL: this.githubQueue.queueUrl,
        GITHUB_DLQ_URL: this.githubDeadLetterQueue.queueUrl,
        GITHUB_APP_SECRET_ARN: this.githubAppSecret.secretArn,
      },
    });
    this.platformTable.grant(this.githubProcessorFunction, ...PLATFORM_RW, 'dynamodb:BatchWriteItem');
    this.githubAppSecret.grantRead(this.githubProcessorFunction);
    this.githubQueue.grant(this.githubProcessorFunction, 'sqs:SendMessage');
    this.githubDeadLetterQueue.grant(this.githubProcessorFunction, 'sqs:SendMessage');
    this.githubProcessorFunction.addEventSource(
      new SqsEventSource(this.githubQueue, {
        batchSize: 5,
        maxBatchingWindow: Duration.seconds(2),
        reportBatchItemFailures: true,
        maxConcurrency: s.githubProcessorMaxConcurrency,
      }),
    );

    // Periodic reconciliation: queues a sync of every tracked repository (repairs missed webhooks).
    this.githubReconcileFunction = makeFunction('GitHubReconcileFunction', 'github-reconcile', {
      handler: 'github.reconcile.handler',
      description: 'Scheduled: queues a resync of every tracked GitHub repository',
      timeout: 60,
      env: { GITHUB_QUEUE_URL: this.githubQueue.queueUrl },
    });
    this.platformTable.grant(this.githubReconcileFunction, 'dynamodb:Query');
    this.githubQueue.grant(this.githubReconcileFunction, 'sqs:SendMessage');
    new events.Rule(this, 'GitHubReconcileSchedule', {
      description: 'Periodic GitHub reconciliation',
      schedule: events.Schedule.rate(Duration.hours(s.githubReconcileHours)),
      targets: [
        new targets.LambdaFunction(this.githubReconcileFunction, {
          retryAttempts: 2,
        }),
      ],
    });

    // ---- v0.3: QA Manager
    const qaObjects = 'acct/*';
    // Object reads only (no s3:List*/GetBucket*): a role must never enumerate other tenants' keys.
    const qaObjectRead = new iam.PolicyStatement({
      actions: ['s3:GetObject'],
      resources: [this.qaEvidenceBucket.arnForObjects(qaObjects)],
    });
    // POST /v1/qa/reports and /v1/qa/reports/uploads: API-key authenticated inside the function, like /v1/report.
    this.qaIngestionFunction = makeFunction('QaIngestionFunction', 'qa-ingestion', {
      handler: 'qa.ingest.handler',
      description: 'POST /v1/qa/reports - authenticates API keys, validates and enqueues automated test reports',
      env: {
        QA_QUEUE_URL: this.qaQueue.queueUrl,
        QA_EVIDENCE_BUCKET: this.qaEvidenceBucket.bucketName,
      },
    });
    this.apiKeysTable.grant(this.qaIngestionFunction, 'dynamodb:GetItem', 'dynamodb:UpdateItem');
    this.accountsTable.grant(
      this.qaIngestionFunction,
      'dynamodb:GetItem',
      'dynamodb:UpdateItem',
      'dynamodb:PutItem',
      'dynamodb:DeleteItem',
    );
    // Project lookup, report and upload records.
    this.platformTable.grant(this.qaIngestionFunction, 'dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:UpdateItem');
    this.qaQueue.grant(this.qaIngestionFunction, 'sqs:SendMessage');
    // Pre-signed POSTs for large reports are signed with this role, so it needs PutObject (acct/* only).
    this.qaEvidenceBucket.grantPut(this.qaIngestionFunction, qaObjects);

    this.qaProcessorFunction = makeFunction('QaProcessorFunction', 'qa-processor', {
      handler: 'qa.processor.handler',
      description: 'Consumes queued automated test reports and stores normalized results',
      memory: 512,
      timeout: 60,
      env: {
        QA_DLQ_URL: this.qaDeadLetterQueue.queueUrl,
        QA_EVIDENCE_BUCKET: this.qaEvidenceBucket.bucketName,
      },
    });
    this.platformTable.grant(this.qaProcessorFunction, ...PLATFORM_RW, 'dynamodb:BatchWriteItem');
    this.accountsTable.grant(this.qaProcessorFunction, 'dynamodb:GetItem');
    this.apiKeysTable.grant(this.qaProcessorFunction, 'dynamodb:GetItem');
    this.qaProcessorFunction.addToRolePolicy(qaObjectRead);
    this.qaEvidenceBucket.grantDelete(this.qaProcessorFunction, qaObjects);
    this.qaDeadLetterQueue.grant(this.qaProcessorFunction, 'sqs:SendMessage');
    this.qaProcessorFunction.addEventSource(
      new SqsEventSource(this.qaQueue, {
        batchSize: 5,
        maxBatchingWindow: Duration.seconds(2),
        reportBatchItemFailures: true,
        maxConcurrency: s.qaProcessorMaxConcurrency,
      }),
    );

    // Dashboard: pre-signed evidence uploads/downloads and evidence deletion (acct/* only).
    this.dashboardFunction.addEnvironment('QA_EVIDENCE_BUCKET', this.qaEvidenceBucket.bucketName);
    this.dashboardFunction.addEnvironment('QA_EVIDENCE_RETENTION_DAYS', String(s.qaEvidenceRetentionDays));
    this.qaEvidenceBucket.grantPut(this.dashboardFunction, qaObjects);
    this.dashboardFunction.addToRolePolicy(qaObjectRead);
    this.qaEvidenceBucket.grantDelete(this.dashboardFunction, qaObjects);

    // ------------------------------------------------------------------ WebSocket API (v0.3)
    // Real-time change hints (no customer data on the socket; see backend/realtime/service.py).
    // $connect has no authorizer: the function consumes a single-use ticket issued by POST /v1/realtime/ticket.
    this.realtimeFunction = makeFunction('RealtimeFunction', 'realtime', {
      handler: 'realtime.service.ws_handler',
      description: 'WebSocket $connect/$disconnect/$default - binds ticket-authenticated connections to accounts',
      timeout: 10,
    });
    this.platformTable.grant(
      this.realtimeFunction,
      'dynamodb:GetItem',
      'dynamodb:PutItem',
      'dynamodb:DeleteItem',
      'dynamodb:Query',
    );
    const realtimeIntegration = new WebSocketLambdaIntegration('RealtimeIntegration', this.realtimeFunction);
    this.webSocketApi = new apigwv2.WebSocketApi(this, 'RealtimeApi', {
      apiName: prod ? 'pjsmidnightlabs-prod-realtime' : undefined,
      description: 'Pjs Midnight Labs real-time change notifications',
      connectRouteOptions: { integration: realtimeIntegration },
      disconnectRouteOptions: { integration: realtimeIntegration },
      defaultRouteOptions: { integration: realtimeIntegration },
    });
    const realtimeStage = new apigwv2.WebSocketStage(this, 'RealtimeStage', {
      webSocketApi: this.webSocketApi,
      stageName: 'prod',
      autoDeploy: true,
      throttle: { rateLimit: 50, burstLimit: 100 },
    });
    // Every function that records activity or dismisses notifications publishes change hints.
    for (const fn of [
      this.dashboardFunction,
      this.processorFunction,
      this.githubProcessorFunction,
      this.qaProcessorFunction,
    ]) {
      fn.addEnvironment('REALTIME_ENDPOINT', realtimeStage.callbackUrl);
      this.webSocketApi.grantManageConnections(fn);
    }
    // Publishing reads the account's connections and removes ones that are gone.
    this.platformTable.grant(this.processorFunction, 'dynamodb:DeleteItem');
    this.realtimeUrl = realtimeStage.url;

    // ------------------------------------------------------------------ HTTP API
    this.httpApi = new apigwv2.HttpApi(this, 'HttpApi', {
      apiName: prod ? 'pjsmidnightlabs-prod' : undefined,
      description: 'Pjs Midnight Labs reporting and dashboard API',
      createDefaultStage: false,
      corsPreflight: {
        allowOrigins: s.allowedOrigins,
        allowMethods: [
          apigwv2.CorsHttpMethod.GET,
          apigwv2.CorsHttpMethod.POST,
          apigwv2.CorsHttpMethod.PATCH,
          apigwv2.CorsHttpMethod.PUT,
          apigwv2.CorsHttpMethod.DELETE,
          apigwv2.CorsHttpMethod.OPTIONS,
        ],
        allowHeaders: ['authorization', 'content-type'],
        maxAge: Duration.minutes(10),
        allowCredentials: false,
      },
    });

    const accessLogs = new logs.LogGroup(this, 'ApiAccessLogs', {
      logGroupName: prod ? '/aws/apigateway/pjsmidnightlabs-prod-access' : undefined,
      retention: s.logRetention,
      removalPolicy: keep,
    });
    const stage = new apigwv2.HttpStage(this, 'DefaultStage', {
      httpApi: this.httpApi,
      stageName: '$default',
      autoDeploy: true,
      throttle: { rateLimit: s.apiThrottleRateLimit, burstLimit: s.apiThrottleBurstLimit },
    });
    (stage.node.defaultChild as apigwv2.CfnStage).accessLogSettings = {
      destinationArn: accessLogs.logGroupArn,
      format: ACCESS_LOG_FORMAT,
    };

    this.httpApi.addRoutes({
      path: '/v1/report',
      methods: [apigwv2.HttpMethod.POST],
      integration: new HttpLambdaIntegration('ReportIntegration', this.ingestionFunction),
      // API keys are authenticated inside the ingestion function (ADR-0005).
      authorizer: new apigwv2.HttpNoneAuthorizer(),
    });

    this.httpApi.addRoutes({
      path: '/v1/github/webhook',
      methods: [apigwv2.HttpMethod.POST],
      integration: new HttpLambdaIntegration('GitHubWebhookIntegration', this.githubWebhookFunction),
      // GitHub deliveries are authenticated by their HMAC-SHA256 signature inside the function.
      authorizer: new apigwv2.HttpNoneAuthorizer(),
    });

    const jwt = new HttpJwtAuthorizer('CognitoAuthorizer', issuer, {
      identitySource: ['$request.header.Authorization'],
      jwtAudience: [userPoolClient.userPoolClientId],
    });
    const dashboardIntegration = new HttpLambdaIntegration('DashboardIntegration', this.dashboardFunction);
    for (const [method, routePath] of DASHBOARD_ROUTES) {
      this.httpApi.addRoutes({
        path: routePath,
        methods: [method],
        integration: dashboardIntegration,
        authorizer: jwt,
      });
    }

    // v0.3: automated QA report ingestion (API keys are authenticated inside the function, like /v1/report).
    const qaIngestionIntegration = new HttpLambdaIntegration('QaIngestionIntegration', this.qaIngestionFunction);
    for (const routePath of ['/v1/qa/reports', '/v1/qa/reports/uploads']) {
      this.httpApi.addRoutes({
        path: routePath,
        methods: [apigwv2.HttpMethod.POST],
        integration: qaIngestionIntegration,
        authorizer: new apigwv2.HttpNoneAuthorizer(),
      });
    }
    const dashboardIntegrationV3 = new HttpLambdaIntegration('DashboardIntegrationV3', this.dashboardFunction, {
      scopePermissionToRoute: false,
    });
    for (const [method, routePath] of DASHBOARD_ROUTES_V3) {
      this.httpApi.addRoutes({
        path: routePath,
        methods: [method],
        integration: dashboardIntegrationV3,
        authorizer: jwt,
      });
    }

    this.apiUrl = this.httpApi.apiEndpoint;
    this.reportUrl = `${this.httpApi.apiEndpoint}/v1/report`;
    this.githubWebhookUrl = `${this.httpApi.apiEndpoint}/v1/github/webhook`;
    this.qaReportUrl = `${this.httpApi.apiEndpoint}/v1/qa/reports`;

    // ------------------------------------------------------------------ Monitoring
    this.alarmTopic = new sns.Topic(this, 'AlarmTopic', {
      topicName: name('pjsmidnightlabs-prod-alarms'),
      masterKey: kms.Alias.fromAliasName(this, 'SnsKey', 'alias/aws/sns'),
    });
    if (s.alarmEmail) {
      this.alarmTopic.addSubscription(new subscriptions.EmailSubscription(s.alarmEmail));
    }
    const action = new cwActions.SnsAction(this.alarmTopic);
    const fiveMinutes = Duration.minutes(5);
    const alarm = (
      id: string,
      shortName: string,
      metric: cloudwatch.IMetric,
      threshold: number,
      evaluationPeriods: number,
      description?: string,
    ): void => {
      new cloudwatch.Alarm(this, id, {
        alarmName: `pjsmidnightlabs-${s.environment}-${shortName}`,
        alarmDescription: description,
        metric,
        threshold,
        evaluationPeriods,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      }).addAlarmAction(action);
    };
    alarm(
      'DeadLetterQueueAlarm',
      'dlq-not-empty',
      this.deadLetterQueue.metricApproximateNumberOfMessagesVisible({ period: fiveMinutes, statistic: 'Maximum' }),
      0,
      1,
      'Reports have been dead-lettered and need investigation.',
    );
    alarm(
      'QueueAgeAlarm',
      'queue-backlog',
      this.queue.metricApproximateAgeOfOldestMessage({ period: fiveMinutes, statistic: 'Maximum' }),
      300,
      2,
      'Oldest queued report is older than 5 minutes (processing is falling behind).',
    );
    alarm(
      'ProcessorErrorsAlarm',
      'processor-errors',
      this.processorFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm(
      'IngestionErrorsAlarm',
      'ingestion-errors',
      this.ingestionFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm(
      'DashboardErrorsAlarm',
      'dashboard-errors',
      this.dashboardFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm(
      'ProcessorThrottlesAlarm',
      'processor-throttles',
      this.processorFunction.metricThrottles({ period: fiveMinutes }),
      0,
      3,
    );
    alarm(
      'Api5xxAlarm',
      'api-5xx',
      new cloudwatch.Metric({
        namespace: 'AWS/ApiGateway',
        metricName: '5xx',
        dimensionsMap: { ApiId: this.httpApi.apiId, Stage: '$default' },
        statistic: 'Sum',
        period: fiveMinutes,
      }),
      5,
      1,
      'API returned server errors.',
    );

    // ---- GitHub integration
    alarm(
      'GitHubDeadLetterQueueAlarm',
      'github-dlq-not-empty',
      this.githubDeadLetterQueue.metricApproximateNumberOfMessagesVisible({
        period: fiveMinutes,
        statistic: 'Maximum',
      }),
      0,
      1,
      'GitHub deliveries or sync jobs have been dead-lettered and need investigation.',
    );
    alarm(
      'GitHubQueueAgeAlarm',
      'github-queue-backlog',
      this.githubQueue.metricApproximateAgeOfOldestMessage({
        period: fiveMinutes,
        statistic: 'Maximum',
      }),
      1800,
      2,
      'Oldest GitHub job is older than 30 minutes (processing or rate limits are falling behind).',
    );
    alarm(
      'GitHubWebhookErrorsAlarm',
      'github-webhook-errors',
      this.githubWebhookFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm(
      'GitHubProcessorErrorsAlarm',
      'github-processor-errors',
      this.githubProcessorFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm(
      'GitHubReconcileErrorsAlarm',
      'github-reconcile-errors',
      this.githubReconcileFunction.metricErrors({ period: Duration.hours(1) }),
      0,
      1,
    );
    const metricNamespace = 'PjsMidnightLabs';
    const signatureFailures = new logs.MetricFilter(this, 'GitHubSignatureFailures', {
      logGroup: this.githubWebhookFunction.logGroup,
      metricNamespace,
      metricName: `GitHubWebhookSignatureFailures-${s.environment}`,
      filterPattern: logs.FilterPattern.stringValue('$.message', '=', 'webhook signature invalid'),
      metricValue: '1',
    });
    alarm(
      'GitHubSignatureFailuresAlarm',
      'github-webhook-signature-failures',
      signatureFailures.metric({ period: fiveMinutes, statistic: 'Sum' }),
      10,
      1,
      'Many GitHub webhook deliveries failed signature validation (misconfigured secret or forged requests).',
    );

    // ---- v0.3: QA Manager and real-time notifications
    alarm(
      'QaDeadLetterQueueAlarm',
      'qa-dlq-not-empty',
      this.qaDeadLetterQueue.metricApproximateNumberOfMessagesVisible({
        period: fiveMinutes,
        statistic: 'Maximum',
      }),
      0,
      1,
      'Automated QA reports have been dead-lettered and need investigation.',
    );
    alarm(
      'QaProcessorErrorsAlarm',
      'qa-processor-errors',
      this.qaProcessorFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm('RealtimeErrorsAlarm', 'realtime-errors', this.realtimeFunction.metricErrors({ period: fiveMinutes }), 0, 1);

    // Operator-facing values (CloudFormation console). Not part of amplify_outputs.json,
    // which is bundled into the public website.
    const outputs: Record<string, string> = {
      AccountsTableName: this.accountsTable.tableName,
      ApiKeysTableName: this.apiKeysTable.tableName,
      AgentsTableName: this.agentsTable.tableName,
      MessagesTableName: this.messagesTable.tableName,
      PlatformTableName: this.platformTable.tableName,
      GitHubQueueUrl: this.githubQueue.queueUrl,
      GitHubDeadLetterQueueUrl: this.githubDeadLetterQueue.queueUrl,
      GitHubAppSecretArn: this.githubAppSecret.secretArn,
      GitHubWebhookUrl: this.githubWebhookUrl,
      EventsQueueUrl: this.queue.queueUrl,
      EventsDeadLetterQueueUrl: this.deadLetterQueue.queueUrl,
      AlarmTopicArn: this.alarmTopic.topicArn,
      ReportUrl: this.reportUrl,
      QaReportUrl: this.qaReportUrl,
      QaReportsQueueUrl: this.qaQueue.queueUrl,
      QaReportsDeadLetterQueueUrl: this.qaDeadLetterQueue.queueUrl,
      QaEvidenceBucketName: this.qaEvidenceBucket.bucketName,
      RealtimeUrl: this.realtimeUrl,
    };
    for (const [key, value] of Object.entries(outputs)) {
      new CfnOutput(this, key, { value });
    }
  }
}
