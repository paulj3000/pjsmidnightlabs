import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ArnFormat, CfnOutput, Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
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

/**
 * v0.4 dashboard routes (Task Manager, Requirements, Milestones, Integration Engine). Served by the same
 * dashboard function, Cognito JWT authorizer and single API-scoped Lambda permission as DASHBOARD_ROUTES_V3.
 * Literal segments win over path variables in HTTP APIs, so e.g. `POST .../tasks/bulk`,
 * `POST .../tasks/import/github-issues`, `POST /v1/integrations/trello` and `GET /v1/integrations/conflicts`
 * are never captured by the `{taskId}`/`{connectionId}` routes beside them.
 * backend/tests/test_work_routes.py checks this list against WORK_ROUTES and INTEGRATION_ROUTES.
 */
const DASHBOARD_ROUTES_V4: Array<[apigwv2.HttpMethod, string]> = [
  // Task Manager (backend/work/routes.py WORK_ROUTES)
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/work/settings'],
  [apigwv2.HttpMethod.PUT, '/v1/projects/{projectId}/work/settings'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/bulk'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/projects/{projectId}/tasks/{taskId}'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/transition'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/duplicate'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}/history'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}/comments'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/comments'],
  [apigwv2.HttpMethod.GET, '/v1/tasks'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}/dependencies'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/dependencies'],
  [apigwv2.HttpMethod.DELETE, '/v1/projects/{projectId}/tasks/{taskId}/dependencies/{prerequisiteTaskId}'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/dependency-graph'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/task-views'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/task-views'],
  [apigwv2.HttpMethod.DELETE, '/v1/projects/{projectId}/task-views/{viewId}'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/requirements'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/requirements'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/requirements/{requirementId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/projects/{projectId}/requirements/{requirementId}'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/requirements/{requirementId}/transition'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/requirements/{requirementId}/versions'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/requirements/{requirementId}/versions/{version}'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/requirements/{requirementId}/traceability'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/traceability'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/milestones'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/milestones'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/milestones/{milestoneId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/projects/{projectId}/milestones/{milestoneId}'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/work/overview'],
  [apigwv2.HttpMethod.GET, '/v1/work/overview'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/defects/{defectId}/corrective-task'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}/retest'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/request-retest'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}/github'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}/github-issue-draft'],
  // v0.5.1: task branch associations (work/branches.py). `.../branches/remove` and `.../branches/sync-github`
  // are POSTs on literal segments (no `{branchId}` route exists beside them).
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/tasks/{taskId}/branches'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/branches'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/branches/remove'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/branches/sync-github'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/branches'],
  // v0.5.1: work-in-progress limits (work/wip.py)
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/work/wip'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/work/wip/reconcile'],
  [apigwv2.HttpMethod.GET, '/v1/wip'],
  [apigwv2.HttpMethod.GET, '/v1/wip/settings'],
  [apigwv2.HttpMethod.PUT, '/v1/wip/settings'],
  // Integration Engine (backend/integrations/routes.py INTEGRATION_ROUTES)
  [apigwv2.HttpMethod.GET, '/v1/integrations'],
  [apigwv2.HttpMethod.POST, '/v1/integrations/trello'],
  [apigwv2.HttpMethod.GET, '/v1/integrations/{connectionId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/integrations/{connectionId}'],
  [apigwv2.HttpMethod.POST, '/v1/integrations/{connectionId}/credentials'],
  [apigwv2.HttpMethod.POST, '/v1/integrations/{connectionId}/disconnect'],
  [apigwv2.HttpMethod.GET, '/v1/integrations/{connectionId}/containers'],
  [apigwv2.HttpMethod.GET, '/v1/integrations/{connectionId}/containers/{containerId}'],
  [apigwv2.HttpMethod.GET, '/v1/integrations/{connectionId}/bindings'],
  [apigwv2.HttpMethod.POST, '/v1/integrations/{connectionId}/bindings'],
  [apigwv2.HttpMethod.GET, '/v1/integrations/{connectionId}/bindings/{bindingId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/integrations/{connectionId}/bindings/{bindingId}'],
  [apigwv2.HttpMethod.DELETE, '/v1/integrations/{connectionId}/bindings/{bindingId}'],
  [apigwv2.HttpMethod.POST, '/v1/integrations/{connectionId}/bindings/{bindingId}/sync'],
  [apigwv2.HttpMethod.GET, '/v1/integrations/{connectionId}/sync-runs'],
  [apigwv2.HttpMethod.GET, '/v1/integrations/conflicts'],
  [apigwv2.HttpMethod.POST, '/v1/integrations/conflicts/{conflictId}/resolve'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/external-actions'],
  [apigwv2.HttpMethod.POST, '/v1/qa/projects/{projectId}/defects/{defectId}/external-actions'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/github-issues'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/import/github-issues'],
];

/**
 * v0.5 dashboard routes (Remote Orchestrator: execution settings, profiles, prompt templates, jobs, dispatch,
 * logs, command center, hosts, workflow rules, recommendations, notifications v2). Served by the same dashboard
 * function, Cognito JWT authorizer and single API-scoped Lambda permission as DASHBOARD_ROUTES_V3/V4.
 * Literal segments win over path variables in HTTP APIs, so `GET /v1/jobs/overview`, `GET /v1/rules/catalogue`,
 * `GET|POST /v1/hosts/enrollment-tokens`, `POST /v1/notifications/read-all` and
 * `GET|PUT /v1/notifications/preferences` are never captured by the `{jobId}`/`{ruleId}`/`{hostId}`/
 * `{notificationId}` routes beside them.
 * backend/tests/test_v5_routes.py checks this list against execution.routes.V5_ROUTES.
 */
const DASHBOARD_ROUTES_V5: Array<[apigwv2.HttpMethod, string]> = [
  // Execution settings (backend/execution/settings.py)
  [apigwv2.HttpMethod.GET, '/v1/execution/settings'],
  [apigwv2.HttpMethod.PUT, '/v1/execution/settings'],
  [apigwv2.HttpMethod.POST, '/v1/execution/emergency-stop'],
  [apigwv2.HttpMethod.POST, '/v1/execution/emergency-stop/clear'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/execution-policy'],
  [apigwv2.HttpMethod.PUT, '/v1/projects/{projectId}/execution-policy'],
  // Agent and execution profiles (execution/profiles.py)
  [apigwv2.HttpMethod.GET, '/v1/agent-profiles'],
  [apigwv2.HttpMethod.POST, '/v1/agent-profiles'],
  [apigwv2.HttpMethod.GET, '/v1/agent-profiles/{agentProfileId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/agent-profiles/{agentProfileId}'],
  [apigwv2.HttpMethod.GET, '/v1/execution-profiles'],
  [apigwv2.HttpMethod.POST, '/v1/execution-profiles'],
  [apigwv2.HttpMethod.GET, '/v1/execution-profiles/{executionProfileId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/execution-profiles/{executionProfileId}'],
  // Prompt templates (execution/prompts.py)
  [apigwv2.HttpMethod.GET, '/v1/prompt-templates'],
  [apigwv2.HttpMethod.POST, '/v1/prompt-templates'],
  [apigwv2.HttpMethod.GET, '/v1/prompt-templates/{templateId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/prompt-templates/{templateId}'],
  [apigwv2.HttpMethod.GET, '/v1/prompt-templates/{templateId}/versions'],
  [apigwv2.HttpMethod.POST, '/v1/prompt-templates/{templateId}/render'],
  // Jobs (execution/jobs.py)
  [apigwv2.HttpMethod.GET, '/v1/jobs'],
  [apigwv2.HttpMethod.GET, '/v1/jobs/overview'],
  [apigwv2.HttpMethod.POST, '/v1/projects/{projectId}/tasks/{taskId}/jobs'],
  [apigwv2.HttpMethod.GET, '/v1/jobs/{jobId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/jobs/{jobId}'],
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/submit'],
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/approve'],
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/reject'],
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/cancel'],
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/reschedule'],
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/retry'],
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/reconcile'],
  [apigwv2.HttpMethod.GET, '/v1/jobs/{jobId}/history'],
  // Dispatch (execution/dispatch.py)
  [apigwv2.HttpMethod.POST, '/v1/jobs/{jobId}/dispatch'],
  [apigwv2.HttpMethod.GET, '/v1/jobs/{jobId}/dispatch-preview'],
  // Job logs (execution/logs.py)
  [apigwv2.HttpMethod.GET, '/v1/jobs/{jobId}/events'],
  [apigwv2.HttpMethod.GET, '/v1/jobs/{jobId}/log-download'],
  // Command center (execution/command_center.py)
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/command-center'],
  // Host enrollment (hosts/enrollment.py)
  [apigwv2.HttpMethod.POST, '/v1/hosts/enrollment-tokens'],
  [apigwv2.HttpMethod.GET, '/v1/hosts/enrollment-tokens'],
  [apigwv2.HttpMethod.DELETE, '/v1/hosts/enrollment-tokens/{tokenId}'],
  // Hosts (hosts/hosts.py)
  [apigwv2.HttpMethod.GET, '/v1/hosts'],
  [apigwv2.HttpMethod.GET, '/v1/hosts/{hostId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/hosts/{hostId}'],
  [apigwv2.HttpMethod.POST, '/v1/hosts/{hostId}/revoke-credentials'],
  [apigwv2.HttpMethod.POST, '/v1/hosts/{hostId}/deregister'],
  [apigwv2.HttpMethod.GET, '/v1/hosts/{hostId}/audit'],
  [apigwv2.HttpMethod.GET, '/v1/hosts/{hostId}/worktrees'],
  // Host health and infrastructure (hosts/health.py)
  [apigwv2.HttpMethod.GET, '/v1/hosts/{hostId}/heartbeats'],
  [apigwv2.HttpMethod.GET, '/v1/infrastructure/overview'],
  // Workflow rules, recommendations and notifications v2 (rules/api.py)
  [apigwv2.HttpMethod.GET, '/v1/rules'],
  [apigwv2.HttpMethod.POST, '/v1/rules'],
  [apigwv2.HttpMethod.GET, '/v1/rules/catalogue'],
  [apigwv2.HttpMethod.GET, '/v1/rules/{ruleId}'],
  [apigwv2.HttpMethod.PATCH, '/v1/rules/{ruleId}'],
  [apigwv2.HttpMethod.POST, '/v1/rules/{ruleId}/dry-run'],
  [apigwv2.HttpMethod.GET, '/v1/rules/{ruleId}/executions'],
  [apigwv2.HttpMethod.GET, '/v1/recommendations'],
  [apigwv2.HttpMethod.POST, '/v1/recommendations/{recommendationId}/apply'],
  [apigwv2.HttpMethod.POST, '/v1/recommendations/{recommendationId}/dismiss'],
  [apigwv2.HttpMethod.POST, '/v1/notifications/{notificationId}/read'],
  [apigwv2.HttpMethod.POST, '/v1/notifications/read-all'],
  [apigwv2.HttpMethod.GET, '/v1/notifications/preferences'],
  [apigwv2.HttpMethod.PUT, '/v1/notifications/preferences'],
  // v0.5.1: durable rule executions (rules/api.py). `GET /v1/rules/executions` is a literal beside `{ruleId}`.
  [apigwv2.HttpMethod.GET, '/v1/rules/executions'],
  [apigwv2.HttpMethod.POST, '/v1/rules/{ruleId}/executions/{executionId}/retry'],
  // v0.5.1: optional email notifications (notifications/email_api.py, served through rules/api.py ROUTES).
  // `/v1/notifications/email...` literals are never captured by the `{notificationId}` routes.
  [apigwv2.HttpMethod.GET, '/v1/notifications/email'],
  [apigwv2.HttpMethod.PUT, '/v1/notifications/email'],
  [apigwv2.HttpMethod.PUT, '/v1/notifications/email/projects/{projectId}'],
  [apigwv2.HttpMethod.DELETE, '/v1/notifications/email/projects/{projectId}'],
  [apigwv2.HttpMethod.GET, '/v1/notifications/email/deliveries'],
  [apigwv2.HttpMethod.POST, '/v1/notifications/email/test'],
  // v0.5.1: budgets and cost controls (execution/budgets.py)
  [apigwv2.HttpMethod.GET, '/v1/budgets/settings'],
  [apigwv2.HttpMethod.PUT, '/v1/budgets/settings'],
  [apigwv2.HttpMethod.GET, '/v1/budgets/status'],
  [apigwv2.HttpMethod.GET, '/v1/budgets/events'],
  [apigwv2.HttpMethod.GET, '/v1/projects/{projectId}/budget-policy'],
  [apigwv2.HttpMethod.PUT, '/v1/projects/{projectId}/budget-policy'],
  [apigwv2.HttpMethod.GET, '/v1/agent-profiles/{agentProfileId}/budget'],
  [apigwv2.HttpMethod.PUT, '/v1/agent-profiles/{agentProfileId}/budget'],
  [apigwv2.HttpMethod.GET, '/v1/jobs/{jobId}/budget'],
];

/**
 * v0.5.1 dashboard routes that are not part of execution.routes.V5_ROUTES (production readiness page,
 * backend/readiness/service.py). Same dashboard function, Cognito JWT authorizer and API-scoped permission.
 * backend/tests/test_qa_routes.py checks every dashboard list against dashboard.handler.ROUTES.
 */
const DASHBOARD_ROUTES_V51: Array<[apigwv2.HttpMethod, string]> = [
  [apigwv2.HttpMethod.GET, '/v1/readiness'],
];

/**
 * v0.5 host-facing Orchestrator API (backend/orchestrator_api/handler.py ROUTES), as route keys.
 * No Cognito authorizer: hosts authenticate with a host credential (`pmlh_...`) or, for `register`, a
 * single-use enrollment token, checked inside the function, which also rejects reporting API keys and Cognito
 * tokens and enforces per-route body limits. Kept as plain route keys (not `[HttpMethod, path]` pairs) so
 * the dashboard route checks never mistake them for dashboard routes.
 */
const ORCHESTRATOR_ROUTES: readonly string[] = [
  'POST /v1/orchestrator/register',
  'GET /v1/orchestrator/config',
  'POST /v1/orchestrator/heartbeat',
  'POST /v1/orchestrator/worktrees',
  'POST /v1/orchestrator/credentials/rotate',
  'POST /v1/orchestrator/unregister',
  'POST /v1/orchestrator/jobs/claim',
  'POST /v1/orchestrator/jobs/{jobId}/lease',
  'POST /v1/orchestrator/jobs/{jobId}/events',
  'POST /v1/orchestrator/jobs/{jobId}/complete',
];

/** Files left out of every Python Lambda package (shared with the ai stack so both stacks stage one identical asset). */
export const LAMBDA_CODE_EXCLUDES = ['tests', 'tests/**', '**/__pycache__', '**/*.pyc', 'requirements.txt'];

/**
 * Browser CORS policy of every HTTP API the website calls (core API here, AI API in amplify/ai). One definition so
 * the APIs can never drift apart: same origins, methods and headers, no credentials.
 */
export function httpApiCorsPreflight(allowedOrigins: string[]): apigwv2.CorsPreflightOptions {
  return {
    allowOrigins: allowedOrigins,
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
  };
}

/** DynamoDB actions on the platform table for code that reads and writes projects, activity and GitHub data. */
export const PLATFORM_RW = [
  'dynamodb:GetItem',
  'dynamodb:PutItem',
  'dynamodb:UpdateItem',
  'dynamodb:DeleteItem',
  'dynamodb:Query',
] as const;

/** Access-log format: deliberately no headers, query strings or bodies (no credentials in logs). Shared with the ai stack. */
export const ACCESS_LOG_FORMAT = JSON.stringify({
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
  // v0.4: Universal Integration Engine
  readonly integrationQueue: sqs.Queue;
  readonly integrationDeadLetterQueue: sqs.Queue;
  readonly integrationProcessorFunction: lambda.Function;
  readonly integrationReconcileFunction: lambda.Function;
  readonly integrationWebhookFunction: lambda.Function;
  readonly integrationWebhookBaseUrl: string;
  // v0.5: Remote Orchestrator
  readonly orchestratorApiFunction: lambda.Function;
  readonly executionMaintenanceFunction: lambda.Function;
  readonly hostHealthFunction: lambda.Function;
  readonly orchestratorApiUrl: string;
  // v0.5.1: optional email notifications (only when the owner configured an SES identity)
  readonly emailWorkerFunction?: lambda.Function;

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

    // v0.4: integration sync jobs (Trello webhooks, binding syncs, reconciliation). Messages carry
    // identifiers only, never credentials. Separate queue so provider rate limits never delay other work.
    this.integrationDeadLetterQueue = new sqs.Queue(this, 'IntegrationSyncDeadLetterQueue', {
      queueName: name('pjsmidnightlabs-integration-sync-dlq'),
      retentionPeriod: Duration.days(14),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.integrationQueue = new sqs.Queue(this, 'IntegrationSyncQueue', {
      queueName: name('pjsmidnightlabs-integration-sync'),
      visibilityTimeout: Duration.seconds(720), // 6x the integration processor timeout
      retentionPeriod: Duration.days(4),
      receiveMessageWaitTime: Duration.seconds(20),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      deadLetterQueue: {
        queue: this.integrationDeadLetterQueue,
        maxReceiveCount: 5,
      },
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
        {
          id: 'expire-qa-objects',
          prefix: 'acct/',
          expiration: Duration.days(s.qaEvidenceRetentionDays),
        },
        {
          id: 'abort-incomplete-multipart-uploads',
          abortIncompleteMultipartUploadAfter: Duration.days(1),
        },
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
      exclude: LAMBDA_CODE_EXCLUDES,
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
    // v0.5.1 email notifications: notifications.store.notify() (called from every function that creates
    // notifications) plans email delivery from these variables, so they are set on every function or on none.
    // Not configured (the default): no PML_EMAIL_* variable exists anywhere and every account reads
    // `not_configured`. Configuration values, not secrets (docs/notifications/email.md).
    if (s.email.configured) {
      Object.assign(commonEnv, {
        PML_EMAIL_SENDER: s.email.sender!,
        PML_EMAIL_IDENTITY_ARN: s.email.identityArn!,
        PML_EMAIL_HOURLY_LIMIT: String(s.email.hourlyLimit),
        PML_EMAIL_DAILY_LIMIT: String(s.email.dailyLimit),
        PML_EMAIL_HISTORY_DAYS: String(s.email.historyDays),
        ...(s.email.appBaseUrl ? { PML_APP_BASE_URL: s.email.appBaseUrl } : {}),
      });
    }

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
    // v0.4 requirements/milestones/traceability resolve linked items with bounded BatchGetItem calls.
    this.platformTable.grant(this.dashboardFunction, 'dynamodb:BatchGetItem');

    // v0.5.1 readiness page (backend/readiness/service.py): reads the depth of the four dead-letter queues and
    // checks that the report queue is configured. Read-only: GetQueueAttributes on exactly these DLQs, no
    // receive/delete/purge, and no permission at all on the report queue (its URL is configuration only).
    this.dashboardFunction.addEnvironment('QUEUE_URL', this.queue.queueUrl);
    const readinessDlqs: Array<[string, sqs.Queue]> = [
      ['DLQ_URL', this.deadLetterQueue],
      ['GITHUB_DLQ_URL', this.githubDeadLetterQueue],
      ['QA_DLQ_URL', this.qaDeadLetterQueue],
      ['INTEGRATION_DLQ_URL', this.integrationDeadLetterQueue],
    ];
    for (const [key, dlq] of readinessDlqs) this.dashboardFunction.addEnvironment(key, dlq.queueUrl);
    this.dashboardFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: ['sqs:GetQueueAttributes'],
        resources: readinessDlqs.map(([, dlq]) => dlq.queueArn),
      }),
    );

    // ---- v0.4: Universal Integration Engine
    // Per-connection credentials live in Secrets Manager as <prefix>/integrations/<account>/<connection>
    // (backend/integrations/credentials.py). Every role is limited to this deployment's prefix; no role
    // can touch any other secret (the GitHub App secret keeps its own grants above).
    const integrationSecrets = Stack.of(this).formatArn({
      service: 'secretsmanager',
      resource: 'secret',
      resourceName: `${s.integrationSecretPrefix}/integrations/*`,
      arnFormat: ArnFormat.COLON_RESOURCE_NAME,
    });
    const integrationSecretRead = new iam.PolicyStatement({
      actions: ['secretsmanager:GetSecretValue'],
      resources: [integrationSecrets],
    });
    const integrationEnv = {
      INTEGRATION_QUEUE_URL: this.integrationQueue.queueUrl,
      INTEGRATION_SECRET_PREFIX: s.integrationSecretPrefix,
    };

    // Dashboard: connect (create secret), rotate, disconnect (scheduled deletion), manual syncs.
    for (const [key, value] of Object.entries(integrationEnv)) this.dashboardFunction.addEnvironment(key, value);
    this.dashboardFunction.addToRolePolicy(
      new iam.PolicyStatement({
        actions: [
          'secretsmanager:CreateSecret',
          'secretsmanager:PutSecretValue',
          'secretsmanager:GetSecretValue',
          'secretsmanager:DeleteSecret',
          'secretsmanager:DescribeSecret',
          'secretsmanager:TagResource',
        ],
        resources: [integrationSecrets],
      }),
    );
    this.integrationQueue.grant(this.dashboardFunction, 'sqs:SendMessage');

    this.integrationProcessorFunction = makeFunction('IntegrationProcessorFunction', 'integration-processor', {
      handler: 'integrations.processor.handler',
      description: 'Consumes integration sync jobs and provider webhooks and applies them to tasks',
      memory: 512,
      timeout: 120,
      env: {
        ...integrationEnv,
        INTEGRATION_DLQ_URL: this.integrationDeadLetterQueue.queueUrl,
      },
    });
    this.platformTable.grant(this.integrationProcessorFunction, ...PLATFORM_RW, 'dynamodb:BatchGetItem');
    this.agentsTable.grant(this.integrationProcessorFunction, 'dynamodb:GetItem');
    this.integrationProcessorFunction.addToRolePolicy(integrationSecretRead);
    // Rate-limited jobs are re-queued with a delay; permanently invalid ones go to the DLQ with a reason.
    this.integrationQueue.grant(this.integrationProcessorFunction, 'sqs:SendMessage');
    this.integrationDeadLetterQueue.grant(this.integrationProcessorFunction, 'sqs:SendMessage');
    this.integrationProcessorFunction.addEventSource(
      new SqsEventSource(this.integrationQueue, {
        batchSize: 5,
        maxBatchingWindow: Duration.seconds(2),
        reportBatchItemFailures: true,
        maxConcurrency: s.integrationProcessorMaxConcurrency,
      }),
    );

    // Scheduled reconciliation: queues one reconcile job per active connection (sparse gsi1, bounded query).
    this.integrationReconcileFunction = makeFunction('IntegrationReconcileFunction', 'integration-reconcile', {
      handler: 'integrations.processor.reconcile_handler',
      description: 'Scheduled: queues a reconciliation of every active integration connection',
      timeout: 60,
      env: integrationEnv,
    });
    this.platformTable.grant(this.integrationReconcileFunction, 'dynamodb:Query');
    this.integrationQueue.grant(this.integrationReconcileFunction, 'sqs:SendMessage');
    new events.Rule(this, 'IntegrationReconcileSchedule', {
      description: 'Periodic integration reconciliation',
      schedule: events.Schedule.rate(Duration.hours(s.integrationReconcileHours)),
      targets: [
        new targets.LambdaFunction(this.integrationReconcileFunction, {
          retryAttempts: 2,
        }),
      ],
    });

    // Public provider webhook (Trello): authenticated by the provider signature inside the function,
    // reads the connection lookup and the connection's secret, and queues identifiers only.
    this.integrationWebhookFunction = makeFunction('IntegrationWebhookFunction', 'integration-webhook', {
      handler: 'integrations.webhook.handler',
      description: 'HEAD/POST /v1/integrations/trello/webhooks/{connectionId} - verifies signatures and queues events',
      env: integrationEnv,
    });
    this.platformTable.grant(this.integrationWebhookFunction, 'dynamodb:GetItem');
    this.integrationWebhookFunction.addToRolePolicy(integrationSecretRead);
    this.integrationQueue.grant(this.integrationWebhookFunction, 'sqs:SendMessage');

    // ---- v0.5: Remote Orchestrator
    // Nothing here enables execution: remote execution, automatic dispatch and project execution are stored
    // account/project settings that default to off (backend/execution/common.py) and no environment variable
    // can switch them on. Job log downloads are written by the dashboard under acct/<account>/jobs/... in the
    // private QA evidence bucket (same acct/* grants, lifecycle and pre-signed GETs as QA evidence).
    this.dashboardFunction.addEnvironment('JOB_LOGS_BUCKET', this.qaEvidenceBucket.bucketName);

    // Host-facing Orchestrator API: host credential / enrollment-token auth and body limits are enforced in
    // code. Platform table only (host keys, hosts, jobs, leases, job logs, activity, notifications); worktree
    // reports replace a host's worktree items in batches. No agents table, S3, queue or secret access.
    this.orchestratorApiFunction = makeFunction('OrchestratorApiFunction', 'orchestrator-api', {
      handler: 'orchestrator_api.handler.handler',
      description: '/v1/orchestrator/* - host-credential authenticated API for enrolled orchestrator hosts',
      memory: 512,
      timeout: 15,
    });
    this.platformTable.grant(
      this.orchestratorApiFunction,
      ...PLATFORM_RW,
      'dynamodb:BatchGetItem',
      'dynamodb:BatchWriteItem',
    );

    // Scheduled every minute: lease expiry, waiting-job expiry and automatic dispatch (which only acts when
    // both the account and the project enabled it; both default to off). v0.5.1: the same run also drives the
    // workflow-rule processor (rules.runner.run_due: outbox replay, retries with backoff, lease reclaim, dead
    // letters). Rule executions are platform-table items (gsi1 `RULEDUE#<shard>`), so no queue is involved.
    this.executionMaintenanceFunction = makeFunction('ExecutionMaintenanceFunction', 'execution-maintenance', {
      handler: 'execution.maintenance.handler',
      description: 'Scheduled: expires job leases and waiting jobs, runs opted-in automatic dispatch and rule retries',
      timeout: 60,
    });
    this.platformTable.grant(this.executionMaintenanceFunction, ...PLATFORM_RW);
    // Scheduled every minute: marks hosts whose heartbeat is older than the account's offline threshold.
    this.hostHealthFunction = makeFunction('HostHealthFunction', 'host-health', {
      handler: 'hosts.health_schedule.handler',
      description: 'Scheduled: marks hosts offline when their heartbeat is stale',
      timeout: 60,
    });
    this.platformTable.grant(this.hostHealthFunction, ...PLATFORM_RW);
    // Bounded, idempotent runs (conditional writes): a failed run is simply repeated a minute later.
    new events.Rule(this, 'ExecutionMaintenanceSchedule', {
      description: 'Remote Orchestrator maintenance (lease and deadline expiry, opted-in automatic dispatch)',
      schedule: events.Schedule.rate(Duration.minutes(1)),
      targets: [
        new targets.LambdaFunction(this.executionMaintenanceFunction, {
          retryAttempts: 0,
        }),
      ],
    });
    new events.Rule(this, 'HostHealthSchedule', {
      description: 'Remote Orchestrator host offline evaluation',
      schedule: events.Schedule.rate(Duration.minutes(1)),
      targets: [
        new targets.LambdaFunction(this.hostHealthFunction, {
          retryAttempts: 0,
        }),
      ],
    });

    // ---- v0.5.1: optional email notifications (Amazon SES), docs/notifications/email.md
    // Created only when the owner configured PML_EMAIL_SENDER and PML_EMAIL_IDENTITY_ARN: without them there is
    // no worker, no schedule and no SES permission (the backend also no-ops: owner_config()["configured"]).
    // This is the only function with SES access; notifications only write queue entries to the platform table.
    if (s.email.configured) {
      const identityArn = s.email.identityArn!;
      const [, partition, , sesRegion, sesAccount] = identityArn.split(':');
      this.emailWorkerFunction = makeFunction('EmailWorkerFunction', 'email-worker', {
        handler: 'notifications.email_worker.handler',
        description: 'Scheduled: sends queued notification emails (every minute) and daily summaries via SES',
        timeout: 120,
        env: {
          ...(s.email.region ? { PML_EMAIL_REGION: s.email.region } : {}),
          ...(s.email.configurationSet ? { PML_EMAIL_CONFIGURATION_SET: s.email.configurationSet } : {}),
        },
      });
      // Leased queue entries, history, counters and markers; summaries delete their entries in batches.
      this.platformTable.grant(this.emailWorkerFunction, ...PLATFORM_RW, 'dynamodb:BatchWriteItem');
      // SESv2 SendEmail authorizes the sending identity and, when one is used, the configuration set.
      // ses:SendRawEmail is not granted: the worker sends simple (non-raw) content only.
      const sesResources = [identityArn];
      if (s.email.configurationSet) {
        sesResources.push(
          `arn:${partition}:ses:${sesRegion}:${sesAccount}:configuration-set/${s.email.configurationSet}`,
        );
      }
      this.emailWorkerFunction.addToRolePolicy(
        new iam.PolicyStatement({ actions: ['ses:SendEmail'], resources: sesResources }),
      );
      // At most once per queued email (leases + send_started_at), so a failed minute is not retried by
      // EventBridge; the next minute picks up what is due.
      new events.Rule(this, 'EmailWorkerSchedule', {
        description: 'Email notifications: send queued immediate emails',
        schedule: events.Schedule.rate(Duration.minutes(1)),
        targets: [
          new targets.LambdaFunction(this.emailWorkerFunction, {
            event: events.RuleTargetInput.fromObject({}),
            retryAttempts: 0,
          }),
        ],
      });
      // Daily summaries of previous days; each account/day marker is claimed conditionally, so a retry or an
      // overlapping run never sends a summary twice.
      new events.Rule(this, 'EmailDailySummarySchedule', {
        description: 'Email notifications: send daily summaries',
        schedule: events.Schedule.cron({ minute: '0', hour: '7' }),
        targets: [
          new targets.LambdaFunction(this.emailWorkerFunction, {
            event: events.RuleTargetInput.fromObject({ mode: 'daily_summary' }),
            retryAttempts: 2,
          }),
        ],
      });
    }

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
      this.integrationProcessorFunction,
      this.orchestratorApiFunction,
      this.executionMaintenanceFunction,
      this.hostHealthFunction,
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
      corsPreflight: httpApiCorsPreflight(s.allowedOrigins),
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
      throttle: {
        rateLimit: s.apiThrottleRateLimit,
        burstLimit: s.apiThrottleBurstLimit,
      },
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
    for (const [method, routePath] of [
      ...DASHBOARD_ROUTES_V3,
      ...DASHBOARD_ROUTES_V4,
      ...DASHBOARD_ROUTES_V5,
      ...DASHBOARD_ROUTES_V51,
    ]) {
      this.httpApi.addRoutes({
        path: routePath,
        methods: [method],
        integration: dashboardIntegrationV3,
        authorizer: jwt,
      });
    }

    // v0.4: public Trello webhook. No Cognito authorizer: Trello cannot send one; every delivery is
    // authenticated by its X-Trello-Webhook signature inside the function. HEAD is Trello's validation check.
    const integrationWebhookPath = '/v1/integrations/trello/webhooks/{connectionId}';
    const integrationWebhookRoutes = this.httpApi.addRoutes({
      path: integrationWebhookPath,
      methods: [apigwv2.HttpMethod.HEAD, apigwv2.HttpMethod.POST],
      integration: new HttpLambdaIntegration('IntegrationWebhookIntegration', this.integrationWebhookFunction),
      authorizer: new apigwv2.HttpNoneAuthorizer(),
    });
    // Route-level throttle so a flood of webhook calls cannot use up the dashboard's stage-wide limit.
    // RouteSettings is a raw CloudFormation map (not converted by CDK), hence the CloudFormation key casing.
    const webhookThrottle = {
      ThrottlingRateLimit: s.integrationWebhookRateLimit,
      ThrottlingBurstLimit: s.integrationWebhookBurstLimit,
    };
    const routeSettings: Record<string, typeof webhookThrottle> = {
      [`HEAD ${integrationWebhookPath}`]: webhookThrottle,
      [`POST ${integrationWebhookPath}`]: webhookThrottle,
    };
    // Route settings may only name routes that already exist.
    for (const route of integrationWebhookRoutes) stage.node.addDependency(route);

    // v0.5: host-facing Orchestrator API. No Cognito authorizer (hosts never hold dashboard tokens); the
    // function authenticates every request with the host credential, or the enrollment token for register.
    // One integration with an API-scoped permission, like the dashboard routes.
    const orchestratorIntegration = new HttpLambdaIntegration(
      'OrchestratorApiIntegration',
      this.orchestratorApiFunction,
      {
        scopePermissionToRoute: false,
      },
    );
    const orchestratorThrottle = {
      ThrottlingRateLimit: s.orchestratorApiRateLimit,
      ThrottlingBurstLimit: s.orchestratorApiBurstLimit,
    };
    for (const routeKey of ORCHESTRATOR_ROUTES) {
      const [method, routePath] = routeKey.split(' ');
      const created = this.httpApi.addRoutes({
        path: routePath,
        methods: [method as apigwv2.HttpMethod],
        integration: orchestratorIntegration,
        authorizer: new apigwv2.HttpNoneAuthorizer(),
      });
      for (const route of created) stage.node.addDependency(route);
      routeSettings[routeKey] = orchestratorThrottle;
    }
    (stage.node.defaultChild as apigwv2.CfnStage).routeSettings = routeSettings;
    this.orchestratorApiUrl = `${this.httpApi.apiEndpoint}/v1/orchestrator`;
    this.integrationWebhookBaseUrl = this.httpApi.apiEndpoint;
    // Callback URLs registered with Trello: <base>/v1/integrations/trello/webhooks/<connectionId>.
    for (const fn of [this.dashboardFunction, this.integrationProcessorFunction]) {
      fn.addEnvironment('INTEGRATION_WEBHOOK_BASE_URL', this.integrationWebhookBaseUrl);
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
      this.deadLetterQueue.metricApproximateNumberOfMessagesVisible({
        period: fiveMinutes,
        statistic: 'Maximum',
      }),
      0,
      1,
      'Reports have been dead-lettered and need investigation.',
    );
    alarm(
      'QueueAgeAlarm',
      'queue-backlog',
      this.queue.metricApproximateAgeOfOldestMessage({
        period: fiveMinutes,
        statistic: 'Maximum',
      }),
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
    // ---- v0.4: Integration Engine
    alarm(
      'IntegrationDeadLetterQueueAlarm',
      'integration-dlq-not-empty',
      this.integrationDeadLetterQueue.metricApproximateNumberOfMessagesVisible({
        period: fiveMinutes,
        statistic: 'Maximum',
      }),
      0,
      1,
      'Integration sync jobs or webhook events have been dead-lettered and need investigation.',
    );
    alarm(
      'IntegrationProcessorErrorsAlarm',
      'integration-processor-errors',
      this.integrationProcessorFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm(
      'IntegrationWebhookErrorsAlarm',
      'integration-webhook-errors',
      this.integrationWebhookFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
    );
    alarm(
      'IntegrationReconcileErrorsAlarm',
      'integration-reconcile-errors',
      this.integrationReconcileFunction.metricErrors({
        period: Duration.hours(1),
      }),
      0,
      1,
    );
    // ---- v0.5: Remote Orchestrator
    alarm(
      'OrchestratorApiErrorsAlarm',
      'orchestrator-api-errors',
      this.orchestratorApiFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
      'The host-facing Orchestrator API function is failing; hosts cannot heartbeat, claim or report.',
    );
    alarm(
      'ExecutionMaintenanceErrorsAlarm',
      'execution-maintenance-errors',
      this.executionMaintenanceFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
      'Job maintenance is failing; expired leases and deadlines are not being processed.',
    );
    alarm(
      'HostHealthErrorsAlarm',
      'host-health-errors',
      this.hostHealthFunction.metricErrors({ period: fiveMinutes }),
      0,
      1,
      'Host health evaluation is failing; offline hosts are not being detected.',
    );
    // maintenance.run() isolates its steps (one failing step must not stop the others), so a failing step
    // is a logged error rather than a function error.
    const maintenanceStepFailures = new logs.MetricFilter(this, 'ExecutionMaintenanceStepFailures', {
      logGroup: this.executionMaintenanceFunction.logGroup,
      metricNamespace: 'PjsMidnightLabs',
      metricName: `ExecutionMaintenanceStepFailures-${s.environment}`,
      filterPattern: logs.FilterPattern.stringValue('$.message', '=', 'maintenance step failed'),
      metricValue: '1',
    });
    alarm(
      'ExecutionMaintenanceStepFailuresAlarm',
      'execution-maintenance-step-failures',
      maintenanceStepFailures.metric({ period: fiveMinutes, statistic: 'Sum' }),
      0,
      1,
      'A job maintenance step (lease expiry, deadline expiry or automatic dispatch) is failing.',
    );
    if (this.emailWorkerFunction) {
      alarm(
        'EmailWorkerErrorsAlarm',
        'email-worker-errors',
        this.emailWorkerFunction.metricErrors({ period: fiveMinutes }),
        0,
        1,
        'The email worker is failing; queued notification emails are not being sent.',
      );
    }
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
      IntegrationSyncQueueUrl: this.integrationQueue.queueUrl,
      IntegrationSyncDeadLetterQueueUrl: this.integrationDeadLetterQueue.queueUrl,
      IntegrationWebhookUrl: `${this.integrationWebhookBaseUrl}/v1/integrations/trello/webhooks/{connectionId}`,
      IntegrationSecretPrefix: `${s.integrationSecretPrefix}/integrations/`,
      OrchestratorApiUrl: this.orchestratorApiUrl,
    };
    for (const [key, value] of Object.entries(outputs)) {
      new CfnOutput(this, key, { value });
    }
  }
}
