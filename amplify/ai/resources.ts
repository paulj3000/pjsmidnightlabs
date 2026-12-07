import { ArnFormat, CfnOutput, Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpJwtAuthorizer } from 'aws-cdk-lib/aws-apigatewayv2-authorizers';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as cwActions from 'aws-cdk-lib/aws-cloudwatch-actions';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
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
  // v0.6 Shared AI Engine (backend/ai_api/routes.py): account-scoped configuration, runs and knowledge base.
  [apigwv2.HttpMethod.GET, '/v1/ai/settings', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/settings', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/providers', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/providers/{provider}/credentials', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/providers/{provider}/credentials', 'jwt'],
  [apigwv2.HttpMethod.DELETE, '/v1/ai/providers/{provider}/credentials', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/providers/{provider}/test', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/routes', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/routes', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/budgets', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/budgets', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/usage', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/features', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/runs', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/runs', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/runs/{runId}', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/runs/{runId}/body', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/projects/{projectId}/knowledge', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/projects/{projectId}/knowledge', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/projects/{projectId}/knowledge/{docId}', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/projects/{projectId}/knowledge/{docId}', 'jwt'],
  [apigwv2.HttpMethod.DELETE, '/v1/ai/projects/{projectId}/knowledge/{docId}', 'jwt'],
  // v0.6 AI Project Manager (backend/ai_api/pm_routes.py): the account's opt-in report schedule. The PM analyses
  // themselves run through POST /v1/ai/runs.
  [apigwv2.HttpMethod.GET, '/v1/ai/pm/report-schedule', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/pm/report-schedule', 'jwt'],
  // v0.6 PML03 (backend/ai_api/coord_routes.py): Recommendation Center, operating policy, Command Center.
  [apigwv2.HttpMethod.GET, '/v1/ai/recommendations', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/recommendations/{recommendationId}', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/recommendations/{recommendationId}/approve', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/recommendations/{recommendationId}/reject', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/recommendations/{recommendationId}/apply', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/recommendations/{recommendationId}/dismiss', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/recommendations/{recommendationId}/expire', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/policy', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/policy', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/command', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/conversations', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/conversations/{conversationId}', 'jwt'],
  [apigwv2.HttpMethod.DELETE, '/v1/ai/conversations/{conversationId}', 'jwt'],
  // v0.7 AI Code Review Manager (backend/ai_api/review_routes.py)
  [apigwv2.HttpMethod.GET, '/v1/ai/reviews', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/reviews', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/reviews/{reviewId}', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/reviews/{reviewId}/report', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/reviews/{reviewId}/verification', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/reviews/{reviewId}/findings/{findingId}/source', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/reviews/{reviewId}/findings/{findingId}/status', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/reviews/{reviewId}/findings/{findingId}/propose', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/review/dashboard', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/review/workflow-templates', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/projects/{projectId}/releases/{rcId}/readiness', 'jwt'],
  [apigwv2.HttpMethod.POST, '/v1/ai/projects/{projectId}/releases/{rcId}/readiness', 'jwt'],
  // v0.7 PML04 AI QA Manager (backend/ai_api/qa_routes.py): AI QA settings (visual QA data handling, off by default)
  // and the AI QA dashboard summary. The QA analyses themselves run through POST /v1/ai/runs.
  [apigwv2.HttpMethod.GET, '/v1/ai/qa/settings', 'jwt'],
  [apigwv2.HttpMethod.PUT, '/v1/ai/qa/settings', 'jwt'],
  [apigwv2.HttpMethod.GET, '/v1/ai/qa/projects/{projectId}/dashboard', 'jwt'],
];

/**
 * Platform-table actions of the AI API function: AI settings/routes/budgets, credential status records, run records,
 * idempotency guards, the per-account in-flight counter and knowledge documents (all under ACCT#<account>#AI*), plus
 * the project existence check and audit records. No Scan, no BatchWrite.
 */
export const AI_API_PLATFORM_ACTIONS = [
  'dynamodb:GetItem',
  'dynamodb:Query',
  'dynamodb:PutItem',
  'dynamodb:UpdateItem',
  'dynamodb:DeleteItem',
];
/**
 * Platform-table actions of the AI worker: run execution (run/body/usage/budget records, notifications, audit) and
 * the read-only context service (Query/GetItem/BatchGetItem of project data). No Scan, no BatchWrite.
 */
export const AI_WORKER_PLATFORM_ACTIONS = [
  'dynamodb:GetItem',
  'dynamodb:Query',
  'dynamodb:BatchGetItem',
  'dynamodb:PutItem',
  'dynamodb:UpdateItem',
  'dynamodb:DeleteItem',
];
/** Agents table: read-only, worker only (the context service's agent snapshot, keyed by the run's account). */
export const AI_WORKER_AGENTS_ACTIONS = ['dynamodb:GetItem'];
/**
 * Agents table for the API function (v0.6 Recommendation Center): GetItem only, to validate the reporting agent of an
 * approved agent-assignment recommendation through the Task Manager's existing check (keyed by the caller's account).
 */
export const AI_API_AGENTS_ACTIONS = ['dynamodb:GetItem'];
/** Secrets Manager under the AI prefix: the API writes/rotates/revokes credentials and never reads a value. */
export const AI_API_SECRET_ACTIONS = [
  'secretsmanager:CreateSecret',
  'secretsmanager:PutSecretValue',
  'secretsmanager:DeleteSecret',
  'secretsmanager:DescribeSecret',
];
/** The worker reads a credential value just before a provider call; it cannot write or delete secrets. */
export const AI_WORKER_SECRET_ACTIONS = ['secretsmanager:GetSecretValue'];
/**
 * Platform-table actions of the report scheduler (only deployed with PML_AI_SCHEDULED_REPORTS_ENABLED=true): Query
 * of the sparse schedule index (gsi1), its own schedule/claim records and the engine's enqueue path (run record,
 * idempotency guard, in-flight counter, audit). No Scan, no BatchWrite, no secrets, no provider access.
 */
export const AI_SCHEDULER_PLATFORM_ACTIONS = [
  'dynamodb:GetItem',
  'dynamodb:Query',
  'dynamodb:PutItem',
  'dynamodb:UpdateItem',
  'dynamodb:DeleteItem',
];
/** How often the report scheduler looks for due reports (each period is claimed once; ticks are bounded). */
export const AI_REPORT_SCHEDULE_RATE_HOURS = 1;

/** Worker timeout: Bedrock structured-output first use can take ~90 s; the engine keeps 30 s to record the outcome. */
export const AI_WORKER_TIMEOUT_SECONDS = 600;

/** Bedrock actions granted only when PML_AI_BEDROCK_ENABLED=true (Converse is authorized as InvokeModel). */
export const AI_BEDROCK_ACTIONS = ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'];
/**
 * Destination Regions of the `us.` geographic inference profiles (AWS model cards): a profile call needs the
 * foundation model in each of them. No region-less ARN is granted, so `global.` profiles are denied by IAM.
 */
export const BEDROCK_US_DESTINATION_REGIONS = ['us-east-1', 'us-east-2', 'us-west-1', 'us-west-2'];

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
  /**
   * Shared agents table (pml stack): GetItem only, worker only, for the read-only context service's agent snapshot.
   */
  agentsTable: dynamodb.ITable;
  /** pml's alarm topic; AI alarms are created only when an alarm e-mail is configured. */
  alarmTopic?: sns.ITopic;
  /** Override for tests; defaults to BACKEND_DIR. */
  codePath?: string;
}

/**
 * Shared AI Engine (v0.5.2 foundation, v0.6 engine; docs/architecture/ai-engine-contract.md): its own HTTP API,
 * request queue + DLQ, API and worker functions, IAM credential boundary and alarms, in the `ai` nested stack.
 * Depends on auth (user pool) and pml (platform/accounts/agents tables, alarm topic); nothing in pml references it.
 *
 * Idle cost is ~zero: no NAT/VPC, no provisioned concurrency, and the worker's event source mapping is created
 * disabled unless PML_AI_ENABLED=true, so SQS is never polled while AI is off. Paid provider calls additionally need
 * an account that enabled AI, allowed and acknowledged the provider, stored a credential (or the Bedrock platform
 * flag) and set daily and monthly budgets.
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
  /** Scheduled AI reports (v0.6): only when PML_AI_ENABLED and PML_AI_SCHEDULED_REPORTS_ENABLED are both true. */
  readonly reportSchedulerFunction?: lambda.Function;

  constructor(scope: Construct, id: string, props: AiResourcesProps) {
    super(scope, id);
    const { settings: s, ai, userPool, userPoolClient, platformTable, accountsTable, agentsTable } = props;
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
      visibilityTimeout: Duration.seconds(AI_WORKER_TIMEOUT_SECONDS * 6), // AWS guidance: 6x the worker timeout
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
      PML_AI_SCHEDULED_REPORTS_ENABLED: String(ai.enabled && ai.scheduledReportsEnabled),
    };
    const bedrockRegion = ai.bedrockRegion || stack.region;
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
      description: 'AI API (/v1/ai/*): AI settings, credentials (write-only), budgets and runs; never calls a provider',
      timeout: 15,
      env: {
        ACCOUNTS_TABLE: accountsTable.tableName,
        AGENTS_TABLE: agentsTable.tableName,
        COGNITO_CLIENT_ID: userPoolClient.userPoolClientId,
        COGNITO_ISSUER: issuer,
        PML_AI_QUEUE_URL: this.queue.queueUrl,
      },
    });
    this.workerFunction = makeFunction('AiWorkerFunction', 'ai-worker', {
      handler: 'ai_api.worker.handler',
      description: 'AI worker: executes queued AI runs (context, budget reservation, provider call, validation)',
      timeout: AI_WORKER_TIMEOUT_SECONDS,
      memory: 512,
      env: {
        AGENTS_TABLE: agentsTable.tableName,
        PML_AI_BEDROCK_REGION: bedrockRegion,
      },
    });

    // Scheduled AI reports (opt-in): an hourly tick that enqueues due, budgeted report runs of opted-in accounts.
    // Not created at all unless both platform flags are on, so a default deployment has no schedule resources.
    const scheduledReports = ai.enabled && ai.scheduledReportsEnabled;
    if (scheduledReports) {
      this.reportSchedulerFunction = makeFunction('AiReportSchedulerFunction', 'ai-report-scheduler', {
        handler: 'ai_api.pm_scheduler.handler',
        description: 'Scheduled AI reports: enqueues due report runs of opted-in accounts (bounded, budgeted)',
        timeout: 60,
        env: { PML_AI_QUEUE_URL: this.queue.queueUrl },
      });
    }

    // ------------------------------------------------------------------ IAM (least privilege + credential boundary)
    platformTable.grant(this.apiFunction, ...AI_API_PLATFORM_ACTIONS);
    accountsTable.grant(this.apiFunction, 'dynamodb:GetItem'); // Cognito sub -> account (read-only)
    agentsTable.grant(this.apiFunction, ...AI_API_AGENTS_ACTIONS); // assignment check of approved recommendations
    platformTable.grant(this.workerFunction, ...AI_WORKER_PLATFORM_ACTIONS);
    agentsTable.grant(this.workerFunction, ...AI_WORKER_AGENTS_ACTIONS);
    // The API enqueues runs; the worker's consume permissions come with its event source below. Failed messages reach
    // the DLQ through the queue's redrive policy (no SendMessage for the worker).
    this.queue.grant(this.apiFunction, 'sqs:SendMessage');
    if (this.reportSchedulerFunction) {
      platformTable.grant(this.reportSchedulerFunction, ...AI_SCHEDULER_PLATFORM_ACTIONS);
      this.queue.grant(this.reportSchedulerFunction, 'sqs:SendMessage');
    }
    // Credentials: the API writes (never reads) secret values; the worker only reads them. Both scoped to the prefix.
    this.apiFunction.addToRolePolicy(
      new iam.PolicyStatement({ actions: AI_API_SECRET_ACTIONS, resources: [secretArnPattern] }),
    );
    this.workerFunction.addToRolePolicy(
      new iam.PolicyStatement({ actions: AI_WORKER_SECRET_ACTIONS, resources: [secretArnPattern] }),
    );

    // `us.` inference profiles in the calling Region + the foundation models in every US destination Region.
    const bedrockResources = [
      stack.formatArn({
        service: 'bedrock',
        region: bedrockRegion,
        resource: 'inference-profile',
        resourceName: 'us.*',
      }),
      ...BEDROCK_US_DESTINATION_REGIONS.map((region) =>
        stack.formatArn({ service: 'bedrock', region, account: '', resource: 'foundation-model', resourceName: '*' }),
      ),
    ];
    if (ai.bedrockEnabled) {
      // Inference only: no management, discovery, Marketplace or global (region-less) model permissions.
      this.workerFunction.addToRolePolicy(
        new iam.PolicyStatement({ actions: AI_BEDROCK_ACTIONS, resources: bedrockResources }),
      );
    }

    // Permissions boundary: a ceiling on both AI roles, whatever is attached to them later.
    const tableResources = [platformTable.tableArn, `${platformTable.tableArn}/index/*`];
    const boundaryStatements = [
      new iam.PolicyStatement({
        sid: 'PlatformTable',
        actions: [
          ...new Set([...AI_API_PLATFORM_ACTIONS, ...AI_WORKER_PLATFORM_ACTIONS, ...AI_SCHEDULER_PLATFORM_ACTIONS]),
        ],
        resources: tableResources,
      }),
      new iam.PolicyStatement({
        sid: 'AccountsTableRead',
        actions: ['dynamodb:GetItem'],
        resources: [accountsTable.tableArn],
      }),
      new iam.PolicyStatement({
        sid: 'AgentsTableRead',
        actions: [...new Set([...AI_WORKER_AGENTS_ACTIONS, ...AI_API_AGENTS_ACTIONS])],
        resources: [agentsTable.tableArn],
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
        actions: [...AI_WORKER_SECRET_ACTIONS, ...AI_API_SECRET_ACTIONS],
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
      description:
        'Permissions boundary of the AI Engine roles: platform table, agents/accounts read, AI queues, ai/* secrets, logs',
      statements: boundaryStatements,
    });
    for (const fn of [this.apiFunction, this.workerFunction, this.reportSchedulerFunction]) {
      if (fn) iam.PermissionsBoundary.of(fn.role!).apply(this.permissionsBoundary);
    }
    if (this.reportSchedulerFunction) {
      new events.Rule(this, 'AiReportSchedule', {
        description: 'Scheduled AI reports: hourly check for due, opted-in report runs (each period runs once)',
        schedule: events.Schedule.rate(Duration.hours(AI_REPORT_SCHEDULE_RATE_HOURS)),
        targets: [new targets.LambdaFunction(this.reportSchedulerFunction, { retryAttempts: 0 })],
      });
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
        'AiWorkerThrottlesAlarm',
        'ai-worker-throttles',
        this.workerFunction.metricThrottles({ period: fiveMinutes }),
        0,
        'The AI worker is throttled (reserved or account concurrency exhausted).',
      );
      alarm(
        'AiQueueAgeAlarm',
        'ai-queue-oldest-message',
        this.queue.metricApproximateAgeOfOldestMessage({ period: fiveMinutes, statistic: 'Maximum' }),
        900,
        'AI runs have waited more than 15 minutes in the queue (the worker is not keeping up or is disabled).',
      );
      if (this.reportSchedulerFunction) {
        alarm(
          'AiReportSchedulerErrorsAlarm',
          'ai-report-scheduler-errors',
          this.reportSchedulerFunction.metricErrors({ period: fiveMinutes }),
          0,
          'The scheduled AI report tick is failing.',
        );
      }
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
