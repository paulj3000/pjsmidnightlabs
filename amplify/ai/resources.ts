import { ArnFormat, CfnOutput, Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpJwtAuthorizer } from 'aws-cdk-lib/aws-apigatewayv2-authorizers';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as cwActions from 'aws-cdk-lib/aws-cloudwatch-actions';
import type * as cognito from 'aws-cdk-lib/aws-cognito';
import type * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { SqsEventSource } from 'aws-cdk-lib/aws-lambda-event-sources';
import * as logs from 'aws-cdk-lib/aws-logs';
import type * as sns from 'aws-cdk-lib/aws-sns';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import { Construct } from 'constructs';
import { ACCESS_LOG_FORMAT, BACKEND_DIR, LAMBDA_CODE_EXCLUDES, httpApiCorsPreflight } from '../pml/resources';
import type { PmlSettings } from '../pml/settings';
import type { AiSettings } from './settings';

/**
 * Routes of the AI API (backend/ai_api/handler.py ROUTES) and their authorization. Account data is only served
 * behind the shared Cognito JWT authorizer. `GET /v1/ai/health` is deliberately public: it is a data-free liveness
 * probe (status and version only, reads nothing), usable by deployment checks without a user token; the handler
 * marks it `authenticated=False` and re-checks Cognito claims on every other route.
 */
export const AI_ROUTES: ReadonlyArray<[apigwv2.HttpMethod, string, 'jwt' | 'none']> = [
  [apigwv2.HttpMethod.GET, '/v1/ai/health', 'none'],
  [apigwv2.HttpMethod.GET, '/v1/ai/status', 'jwt'],
];

/** Platform-table actions of the AI API function: read only (the account's AI usage/refusal records). */
export const AI_API_PLATFORM_ACTIONS = ['dynamodb:GetItem', 'dynamodb:Query'];
/** Platform-table actions of the AI worker: one conditional PutItem per refused message (no read, update, delete). */
export const AI_WORKER_PLATFORM_ACTIONS = ['dynamodb:PutItem'];

/** Bedrock actions granted only when PML_AI_BEDROCK_ENABLED=true. */
export const AI_BEDROCK_ACTIONS = ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'];

export interface AiResourcesProps {
  settings: PmlSettings;
  ai: AiSettings;
  /** Shared Cognito user pool and web client (auth stack): the AI API accepts the same access tokens as the core API. */
  userPool: cognito.IUserPool;
  userPoolClient: cognito.IUserPoolClient;
  /** Shared platform table (pml stack): the only table the AI functions can write. */
  platformTable: dynamodb.ITable;
  /**
   * Shared accounts table (pml stack): GetItem only, API function only, to resolve the caller's account from the
   * Cognito `sub` (the AI API never provisions or changes accounts; the dashboard does).
   */
  accountsTable: dynamodb.ITable;
  /** pml's alarm topic; AI alarms are created only when an alarm e-mail is configured. */
  alarmTopic?: sns.ITopic;
  /** Override for tests; defaults to BACKEND_DIR. */
  codePath?: string;
}

/**
 * Shared AI Engine foundation (v0.5.2, docs/architecture/adr): its own HTTP API, request queue + DLQ, API and worker
 * functions, IAM credential boundary and alarms, in the `ai` nested stack. Depends on auth (user pool) and pml
 * (platform table, alarm topic); nothing in pml references this construct.
 *
 * Idle cost is ~zero: no NAT/VPC, no provisioned concurrency, and the worker's event source mapping is created
 * disabled unless PML_AI_ENABLED=true, so SQS is never polled while AI is off. No code path calls a paid provider.
 */
export class AiResources extends Construct {
  readonly httpApi: apigwv2.HttpApi;
  readonly apiFunction: lambda.Function;
  readonly workerFunction: lambda.Function;
  readonly queue: sqs.Queue;
  readonly deadLetterQueue: sqs.Queue;
  readonly permissionsBoundary: iam.ManagedPolicy;
  readonly eventSourceMapping: lambda.CfnEventSourceMapping;
  readonly apiUrl: string;

  constructor(scope: Construct, id: string, props: AiResourcesProps) {
    super(scope, id);
    const { settings: s, ai, userPool, userPoolClient, platformTable, accountsTable } = props;
    const prod = s.isProduction;
    const keep = prod ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY;
    const name = (fixed: string): string | undefined => (prod ? fixed : undefined);
    const stack = Stack.of(this);
    const issuer = `https://cognito-idp.${stack.region}.amazonaws.com/${userPool.userPoolId}`;

    // ------------------------------------------------------------------ SQS
    this.deadLetterQueue = new sqs.Queue(this, 'AiRequestsDeadLetterQueue', {
      queueName: name('pjsmidnightlabs-ai-requests-dlq'),
      retentionPeriod: Duration.days(14),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.queue = new sqs.Queue(this, 'AiRequestsQueue', {
      queueName: name('pjsmidnightlabs-ai-requests'),
      visibilityTimeout: Duration.seconds(360), // 6x the worker timeout
      retentionPeriod: Duration.days(4),
      receiveMessageWaitTime: Duration.seconds(20),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      deadLetterQueue: { queue: this.deadLetterQueue, maxReceiveCount: 3 },
      removalPolicy: RemovalPolicy.DESTROY,
    });

    // ------------------------------------------------------------------ Lambda
    const code = lambda.Code.fromAsset(props.codePath ?? BACKEND_DIR, { exclude: LAMBDA_CODE_EXCLUDES });
    const secretArnPattern = stack.formatArn({
      service: 'secretsmanager',
      resource: 'secret',
      resourceName: `${ai.secretPrefix}*`,
      arnFormat: ArnFormat.COLON_RESOURCE_NAME,
    });
    const commonEnv: Record<string, string> = {
      PML_ENVIRONMENT: s.environment,
      PLATFORM_TABLE: platformTable.tableName,
      PML_AI_ENABLED: String(ai.enabled),
      PML_AI_BEDROCK_ENABLED: String(ai.bedrockEnabled),
      PML_AI_SECRET_PREFIX: ai.secretPrefix,
    };
    const logGroups: logs.LogGroup[] = [];
    const makeFunction = (
      id: string,
      shortName: string,
      opts: { handler: string; description: string; timeout: number; memory?: number; env?: Record<string, string> },
    ): lambda.Function => {
      const logGroup = new logs.LogGroup(this, `${id}Logs`, {
        logGroupName: prod ? `/aws/lambda/pjsmidnightlabs-prod-${shortName}` : undefined,
        retention: s.logRetention,
        removalPolicy: keep,
      });
      logGroups.push(logGroup);
      return new lambda.Function(this, id, {
        functionName: name(`pjsmidnightlabs-prod-${shortName}`),
        description: opts.description,
        runtime: lambda.Runtime.PYTHON_3_13,
        architecture: lambda.Architecture.ARM_64,
        handler: opts.handler,
        code,
        memorySize: opts.memory ?? 256,
        timeout: Duration.seconds(opts.timeout),
        environment: { ...commonEnv, ...opts.env },
        logGroup,
      });
    };

    this.apiFunction = makeFunction('AiApiFunction', 'ai-api', {
      handler: 'ai_api.handler.handler',
      description: 'AI API (/v1/ai/*): health and account-scoped AI configuration status; never calls a provider',
      timeout: 10,
      env: {
        ACCOUNTS_TABLE: accountsTable.tableName,
        COGNITO_CLIENT_ID: userPoolClient.userPoolClientId,
        COGNITO_ISSUER: issuer,
        PML_AI_QUEUE_URL: this.queue.queueUrl,
      },
    });
    this.workerFunction = makeFunction('AiWorkerFunction', 'ai-worker', {
      handler: 'ai_api.worker.handler',
      description:
        'AI request worker: validates queued envelopes, refuses work while AI is disabled; no provider calls',
      timeout: 60,
    });

    // ------------------------------------------------------------------ IAM (least privilege + credential boundary)
    // v0.5.2 code reads no secret and publishes no custom metric, so neither role is granted those today; the
    // permissions boundary below already caps any future grant to ai/* secrets and the PML/AI namespace.
    platformTable.grant(this.apiFunction, ...AI_API_PLATFORM_ACTIONS);
    accountsTable.grant(this.apiFunction, 'dynamodb:GetItem'); // Cognito sub -> account (read-only)
    platformTable.grant(this.workerFunction, ...AI_WORKER_PLATFORM_ACTIONS);
    // The worker's SQS consume permissions come with its event source below; failed messages reach the DLQ through
    // the queue's redrive policy (no SendMessage needed).

    const bedrockResources = [
      stack.formatArn({ service: 'bedrock', account: '', resource: 'foundation-model', resourceName: '*' }),
      stack.formatArn({ service: 'bedrock', resource: 'inference-profile', resourceName: '*' }),
    ];
    if (ai.bedrockEnabled) {
      // Model ARNs of this region only (no cross-region, no management actions). Model ids are chosen at run time.
      this.workerFunction.addToRolePolicy(
        new iam.PolicyStatement({ actions: AI_BEDROCK_ACTIONS, resources: bedrockResources }),
      );
    }

    // Permissions boundary: a ceiling on both AI roles, whatever is attached to them later.
    const tableResources = [platformTable.tableArn, `${platformTable.tableArn}/index/*`];
    const boundaryStatements = [
      new iam.PolicyStatement({
        sid: 'PlatformTable',
        actions: [...AI_API_PLATFORM_ACTIONS, ...AI_WORKER_PLATFORM_ACTIONS],
        resources: tableResources,
      }),
      new iam.PolicyStatement({
        sid: 'AccountsTableRead',
        actions: ['dynamodb:GetItem'],
        resources: [accountsTable.tableArn],
      }),
      new iam.PolicyStatement({
        sid: 'AiQueues',
        actions: [
          'sqs:ReceiveMessage',
          'sqs:DeleteMessage',
          'sqs:ChangeMessageVisibility',
          'sqs:GetQueueAttributes',
          'sqs:GetQueueUrl',
          'sqs:SendMessage',
        ],
        resources: [this.queue.queueArn, this.deadLetterQueue.queueArn],
      }),
      new iam.PolicyStatement({
        sid: 'AiSecrets',
        actions: ['secretsmanager:GetSecretValue'],
        resources: [secretArnPattern],
      }),
      new iam.PolicyStatement({
        sid: 'AiLogs',
        actions: ['logs:CreateLogStream', 'logs:PutLogEvents'],
        resources: logGroups.flatMap((g) => [g.logGroupArn, `${g.logGroupArn}:*`]),
      }),
      new iam.PolicyStatement({
        sid: 'AiMetrics',
        actions: ['cloudwatch:PutMetricData'],
        resources: ['*'],
        conditions: { StringEquals: { 'cloudwatch:namespace': ai.metricNamespace } },
      }),
    ];
    if (ai.bedrockEnabled) {
      boundaryStatements.push(
        new iam.PolicyStatement({ sid: 'AiBedrockInvoke', actions: AI_BEDROCK_ACTIONS, resources: bedrockResources }),
      );
    }
    this.permissionsBoundary = new iam.ManagedPolicy(this, 'AiPermissionsBoundary', {
      description: 'Permissions boundary of the AI Engine roles: platform table, AI queues, ai/* secrets, own logs',
      statements: boundaryStatements,
    });
    for (const fn of [this.apiFunction, this.workerFunction]) {
      iam.PermissionsBoundary.of(fn.role!).apply(this.permissionsBoundary);
    }

    // Worker event source: created DISABLED unless PML_AI_ENABLED=true, so a disabled AI Engine never polls SQS.
    this.workerFunction.addEventSource(
      new SqsEventSource(this.queue, {
        enabled: ai.enabled,
        batchSize: 5,
        reportBatchItemFailures: true,
        maxConcurrency: ai.workerMaxConcurrency,
      }),
    );
    this.eventSourceMapping = this.workerFunction.node
      .findAll()
      .find((c) => c instanceof lambda.CfnEventSourceMapping) as lambda.CfnEventSourceMapping;

    // ------------------------------------------------------------------ HTTP API
    this.httpApi = new apigwv2.HttpApi(this, 'AiHttpApi', {
      apiName: prod ? 'pjsmidnightlabs-prod-ai' : undefined,
      description: 'Pjs Midnight Labs AI Engine API',
      createDefaultStage: false,
      corsPreflight: httpApiCorsPreflight(s.allowedOrigins),
    });
    const accessLogs = new logs.LogGroup(this, 'AiApiAccessLogs', {
      logGroupName: prod ? '/aws/apigateway/pjsmidnightlabs-prod-ai-access' : undefined,
      retention: s.logRetention,
      removalPolicy: keep,
    });
    const stage = new apigwv2.HttpStage(this, 'AiDefaultStage', {
      httpApi: this.httpApi,
      stageName: '$default',
      autoDeploy: true,
      throttle: { rateLimit: ai.apiThrottleRateLimit, burstLimit: ai.apiThrottleBurstLimit },
    });
    (stage.node.defaultChild as apigwv2.CfnStage).accessLogSettings = {
      destinationArn: accessLogs.logGroupArn,
      format: ACCESS_LOG_FORMAT,
    };
    const jwt = new HttpJwtAuthorizer('AiCognitoAuthorizer', issuer, {
      identitySource: ['$request.header.Authorization'],
      jwtAudience: [userPoolClient.userPoolClientId],
    });
    // One API-scoped Lambda permission for all routes (keeps the function policy small as routes are added).
    const integration = new HttpLambdaIntegration('AiApiIntegration', this.apiFunction, {
      scopePermissionToRoute: false,
    });
    for (const [method, routePath, auth] of AI_ROUTES) {
      this.httpApi.addRoutes({
        path: routePath,
        methods: [method],
        integration,
        authorizer: auth === 'jwt' ? jwt : new apigwv2.HttpNoneAuthorizer(),
      });
    }
    this.apiUrl = this.httpApi.apiEndpoint;

    // ------------------------------------------------------------------ Monitoring (only with an alarm e-mail)
    if (s.alarmEmail && props.alarmTopic) {
      const action = new cwActions.SnsAction(props.alarmTopic);
      const fiveMinutes = Duration.minutes(5);
      const alarm = (
        alarmId: string,
        shortName: string,
        metric: cloudwatch.IMetric,
        threshold: number,
        description: string,
      ): void => {
        new cloudwatch.Alarm(this, alarmId, {
          alarmName: `pjsmidnightlabs-${s.environment}-${shortName}`,
          alarmDescription: description,
          metric,
          threshold,
          evaluationPeriods: 1,
          comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
          treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
        }).addAlarmAction(action);
      };
      alarm(
        'AiDeadLetterQueueAlarm',
        'ai-dlq-not-empty',
        this.deadLetterQueue.metricApproximateNumberOfMessagesVisible({ period: fiveMinutes, statistic: 'Maximum' }),
        0,
        'AI requests failed repeatedly and are waiting in the AI dead-letter queue.',
      );
      alarm(
        'AiApi5xxAlarm',
        'ai-api-5xx',
        new cloudwatch.Metric({
          namespace: 'AWS/ApiGateway',
          metricName: '5xx',
          dimensionsMap: { ApiId: this.httpApi.apiId, Stage: '$default' },
          statistic: 'Sum',
          period: fiveMinutes,
        }),
        5,
        'The AI API returned server errors.',
      );
      alarm(
        'AiApiErrorsAlarm',
        'ai-api-errors',
        this.apiFunction.metricErrors({ period: fiveMinutes }),
        0,
        'The AI API function is failing.',
      );
      alarm(
        'AiWorkerErrorsAlarm',
        'ai-worker-errors',
        this.workerFunction.metricErrors({ period: fiveMinutes }),
        0,
        'The AI worker is failing.',
      );
    }

    // Operator-facing values (CloudFormation console); not part of the public website configuration.
    const outputs: Record<string, string> = {
      AiApiUrl: this.apiUrl,
      AiRequestsQueueUrl: this.queue.queueUrl,
      AiRequestsDeadLetterQueueUrl: this.deadLetterQueue.queueUrl,
      AiSecretPrefix: ai.secretPrefix,
    };
    for (const [key, value] of Object.entries(outputs)) new CfnOutput(this, key, { value });
  }
}
