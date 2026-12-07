import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import { CfnOutput, Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpJwtAuthorizer } from 'aws-cdk-lib/aws-apigatewayv2-authorizers';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as cwActions from 'aws-cdk-lib/aws-cloudwatch-actions';
import type * as cognito from 'aws-cdk-lib/aws-cognito';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { SqsEventSource } from 'aws-cdk-lib/aws-lambda-event-sources';
import * as logs from 'aws-cdk-lib/aws-logs';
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
];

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
 * HTTP API, SQS queue + DLQ, four DynamoDB tables, three Python Lambdas, alarms.
 * Ported 1:1 from the former SAM template (see docs/architecture/adr/0010-amplify-gen2-backend.md).
 */
export class PmlResources extends Construct {
  readonly accountsTable: dynamodb.Table;
  readonly apiKeysTable: dynamodb.Table;
  readonly agentsTable: dynamodb.Table;
  readonly messagesTable: dynamodb.Table;
  readonly queue: sqs.Queue;
  readonly deadLetterQueue: sqs.Queue;
  readonly ingestionFunction: lambda.Function;
  readonly processorFunction: lambda.Function;
  readonly dashboardFunction: lambda.Function;
  readonly httpApi: apigwv2.HttpApi;
  readonly alarmTopic: sns.Topic;
  readonly apiUrl: string;
  readonly reportUrl: string;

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
    };

    const makeFunction = (
      id: string,
      shortName: string,
      opts: { handler: string; description: string; memory?: number; timeout?: number; env?: Record<string, string> },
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
    this.agentsTable.grant(this.processorFunction, 'dynamodb:UpdateItem');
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
      env: { COGNITO_CLIENT_ID: userPoolClient.userPoolClientId, COGNITO_ISSUER: issuer },
    });
    this.accountsTable.grant(this.dashboardFunction, 'dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:UpdateItem');
    this.apiKeysTable.grant(
      this.dashboardFunction,
      'dynamodb:GetItem',
      'dynamodb:PutItem',
      'dynamodb:UpdateItem',
      'dynamodb:Query',
    );
    this.agentsTable.grant(this.dashboardFunction, 'dynamodb:GetItem', 'dynamodb:Query');
    this.messagesTable.grant(this.dashboardFunction, 'dynamodb:GetItem', 'dynamodb:Query');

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

    const jwt = new HttpJwtAuthorizer('CognitoAuthorizer', issuer, {
      identitySource: ['$request.header.Authorization'],
      jwtAudience: [userPoolClient.userPoolClientId],
    });
    const dashboardIntegration = new HttpLambdaIntegration('DashboardIntegration', this.dashboardFunction);
    for (const [method, routePath] of DASHBOARD_ROUTES) {
      this.httpApi.addRoutes({ path: routePath, methods: [method], integration: dashboardIntegration, authorizer: jwt });
    }

    this.apiUrl = this.httpApi.apiEndpoint;
    this.reportUrl = `${this.httpApi.apiEndpoint}/v1/report`;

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
    alarm('ProcessorErrorsAlarm', 'processor-errors', this.processorFunction.metricErrors({ period: fiveMinutes }), 0, 1);
    alarm('IngestionErrorsAlarm', 'ingestion-errors', this.ingestionFunction.metricErrors({ period: fiveMinutes }), 0, 1);
    alarm('DashboardErrorsAlarm', 'dashboard-errors', this.dashboardFunction.metricErrors({ period: fiveMinutes }), 0, 1);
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

    // Operator-facing values (CloudFormation console). Not part of amplify_outputs.json,
    // which is bundled into the public website.
    const outputs: Record<string, string> = {
      AccountsTableName: this.accountsTable.tableName,
      ApiKeysTableName: this.apiKeysTable.tableName,
      AgentsTableName: this.agentsTable.tableName,
      MessagesTableName: this.messagesTable.tableName,
      EventsQueueUrl: this.queue.queueUrl,
      EventsDeadLetterQueueUrl: this.deadLetterQueue.queueUrl,
      AlarmTopicArn: this.alarmTopic.topicArn,
      ReportUrl: this.reportUrl,
    };
    for (const [key, value] of Object.entries(outputs)) {
      new CfnOutput(this, key, { value });
    }
  }
}
