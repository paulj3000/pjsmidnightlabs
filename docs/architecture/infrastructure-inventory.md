# Infrastructure inventory (production design at v0.5.1, before v0.5.2)

This is the inventory of the **current production design**: what `amplify/backend.ts` on `main` (v0.5.1, commit
`4a0d805`) deploys for the production branch. The v0.5.2 changes are listed at the end
([v0.5.2 delta](#v052-delta-synthesized)).

> **Synthesized, not deployed.** Every count and logical ID below comes from synthesizing the real backend
> (`amplify/backend.ts`) with production settings (`AWS_BRANCH=main`, `AWS_APP_ID=d1963zeeaondu0`, an alarm e-mail
> set, SES e-mail off), the same way `ampx pipeline-deploy` does, without AWS calls. **No deployed resource was
> read**: the AWS credentials available to this work are denied on the production account, so physical IDs (ARNs,
> generated names), deployed resource counts and drift were **not** verified. The deployed stacks can differ from
> this list if a deployment failed, was rolled back or if someone changed resources outside CloudFormation.
> [How to export the real inventory](#exporting-the-deployed-inventory-read-only) gives the read-only commands.

## Known public identifiers

These come from public configuration (the website's `amplify_outputs.json` and the v0.5.1 deployment verification),
not from reading AWS:

| Item | Value |
| --- | --- |
| Region | `us-west-1` (US West, N. California) |
| Amplify app | `d1963zeeaondu0`, production branch `main` |
| Cognito user pool | `us-west-1_GZZZEbQkX` |
| Core HTTP API | `https://ofb532uo9h.execute-api.us-west-1.amazonaws.com` |
| Realtime WebSocket API | `wss://vseqb33ohj.execute-api.us-west-1.amazonaws.com/prod` |
| Website | `https://pjsmidnightlabs.com`, `https://www.pjsmidnightlabs.com`, `https://main.d1963zeeaondu0.amplifyapp.com` |

## Stacks

Amplify Gen 2 deploys one root CloudFormation stack per branch,
`amplify-d1963zeeaondu0-main-branch-408e1754cd`, with **nested stacks** for each backend part. There is **no `data`
stack**: `backend.ts` defines only `auth` (no `defineData`, no Amplify storage or functions). The reporting platform is
one custom nested stack created with `backend.createStack('pml')`.

| Stack | Root logical ID | Source | Resources | Outputs | Parameters | Template bytes (approx.) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| root | — | Amplify backend (branch linker, nested stacks, `amplify_outputs` values) | 9 | 24 | 1 | 19 KB |
| `auth` | `auth179371D7` | `amplify/auth/resource.ts` + overrides in `amplify/backend.ts` | 6 | 3 | 0 | 8 KB |
| `pml` | `pml90F951FF` | `amplify/pml/resources.ts` (construct `Pml`) | **461** | 25 | 2 | 365 KB |
| **Total** | | | **476** | | | |

With optional SES e-mail notifications configured (`PML_EMAIL_SENDER` + `PML_EMAIL_IDENTITY_ARN`), `pml` has **470**
resources (+9: e-mail worker function, role, policy, log group, two schedules, two invoke permissions, one alarm) and
the total is 485. Without `PML_ALARM_EMAIL` the 24 alarms and the SNS subscription are not created.

The CloudFormation limit is 500 resources per template (fixed): `pml` uses 92.2 % (94 % with SES). This is the
capacity problem v0.5.2 addresses ([ADR-0034](adr/0034-capacity-management.md)).

## Resources by type (synthesized, `pml` stack)

| Type | Count | Type | Count |
| --- | ---: | --- | ---: |
| `AWS::ApiGatewayV2::Route` | 274 | `AWS::Logs::LogGroup` | 16 |
| `AWS::Lambda::Permission` | 53 | `AWS::IAM::Role` / `AWS::IAM::Policy` | 15 / 15 |
| `AWS::CloudWatch::Alarm` | 24 | `AWS::Lambda::Function` | 15 |
| `AWS::ApiGatewayV2::Integration` | 8 | `AWS::SQS::Queue` / `AWS::SQS::QueuePolicy` | 8 / 8 |
| `AWS::DynamoDB::Table` | 5 | `AWS::Lambda::EventSourceMapping` | 4 |
| `AWS::Events::Rule` | 4 | `AWS::ApiGatewayV2::Api` / `Stage` | 2 / 2 |
| `AWS::Logs::MetricFilter` | 2 | `AWS::ApiGatewayV2::Authorizer` | 1 |
| `AWS::S3::Bucket` / `BucketPolicy` | 1 / 1 | `AWS::SNS::Topic` / `Subscription` | 1 / 1 |
| `AWS::SecretsManager::Secret` | 1 | | |

Routes and their Lambda permissions are 327 of the 461 resources (71 %). That is why new routes go to a new API in a
new stack rather than into `pml`.

## Lambda functions (`pml`)

All Python 3.13 on arm64, code from `backend/`, one log group each (`/aws/lambda/<name>`, 30 days, retained in
production). Production names are `pjsmidnightlabs-prod-<short name>`.

| Logical ID | Short name | Handler | Memory / timeout | Trigger |
| --- | --- | --- | --- | --- |
| `PmlIngestionFunctionDD2C7EE8` | ingestion | `ingestion.handler.handler` | 256 MB / 10 s | `POST /v1/report` |
| `PmlProcessorFunction89FD472B` | processor | `processor.handler.handler` | 256 MB / 30 s | agent-events queue (batch 10, max concurrency 5) |
| `PmlDashboardFunction630D25DA` | dashboard | `dashboard.handler.handler` | 512 MB / 15 s | 255 Cognito-authorized routes |
| `PmlGitHubWebhookFunction72F9A523` | github-webhook | `github.webhook.handler` | 256 MB / 10 s | `POST /v1/github/webhook` |
| `PmlGitHubProcessorFunction6BA624F4` | github-processor | `github.processor.handler` | 512 MB / 120 s | github-events queue (batch 5, max 2) |
| `PmlGitHubReconcileFunction5FFB045E` | github-reconcile | `github.reconcile.handler` | 256 MB / 60 s | schedule `rate(6 hours)` |
| `PmlQaIngestionFunction867A94BE` | qa-ingestion | `qa.ingest.handler` | 256 MB / 10 s | `POST /v1/qa/reports`, `POST /v1/qa/reports/uploads` |
| `PmlQaProcessorFunctionC1D2AD24` | qa-processor | `qa.processor.handler` | 512 MB / 60 s | qa-reports queue (batch 5, max 2) |
| `PmlIntegrationProcessorFunction21DE8431` | integration-processor | `integrations.processor.handler` | 512 MB / 120 s | integration-sync queue (batch 5, max 2) |
| `PmlIntegrationReconcileFunction030F91B0` | integration-reconcile | `integrations.processor.reconcile_handler` | 256 MB / 60 s | schedule `rate(1 hour)` |
| `PmlIntegrationWebhookFunction4499F2C6` | integration-webhook | `integrations.webhook.handler` | 256 MB / 10 s | `HEAD`/`POST /v1/integrations/trello/webhooks/{connectionId}` |
| `PmlOrchestratorApiFunction9D51F01B` | orchestrator-api | `orchestrator_api.handler.handler` | 512 MB / 15 s | 10 `/v1/orchestrator/*` routes |
| `PmlExecutionMaintenanceFunction65239A8A` | execution-maintenance | `execution.maintenance.handler` | 256 MB / 60 s | schedule `rate(1 minute)` |
| `PmlHostHealthFunction6F68B904` | host-health | `hosts.health_schedule.handler` | 256 MB / 60 s | schedule `rate(1 minute)` |
| `PmlRealtimeFunctionAB557E3A` | realtime | `realtime.service.ws_handler` | 256 MB / 10 s | WebSocket `$connect`, `$disconnect`, `$default` |
| `PmlEmailWorkerFunctionF7CD6999` (SES only) | email-worker | `notifications.email_worker.handler` | 256 MB / 120 s | schedules `rate(1 minute)`, `cron(0 7 * * ? *)` |

The root stack also has two Node.js functions of Amplify's branch linker custom resource
(`AmplifyBranchLinkerCustomResourceLambda582AC093`, `AmplifyBranchLinkerCustomResourceProviderframeworkonEvent3B23F900`).

## IAM

Every function has its own role (`<Function>ServiceRole…`) with the AWS managed `AWSLambdaBasicExecutionRole` and one
inline default policy (`<Function>ServiceRoleDefaultPolicy…`) generated from explicit grants. No role has a
permissions boundary, no function is granted `dynamodb:Scan`, and no wildcard resources are used except the
environment-scoped integration secret prefix.

| Function | DynamoDB tables | Other |
| --- | --- | --- |
| ingestion | accounts, api-keys | `sqs:SendMessage` agent-events |
| processor | accounts, api-keys, agents, messages, platform | agent-events consume, DLQ, `execute-api:ManageConnections` |
| dashboard | all five | S3 evidence bucket (get/put/delete), GitHub App secret, `pjsmidnightlabs/prod/integrations/*` secrets, GitHub + integration queues send, `sqs:GetQueueAttributes` on the four DLQs, `ManageConnections` |
| github-webhook | — | GitHub App secret, `sqs:SendMessage` github-events |
| github-processor | platform | GitHub App secret, github-events consume, `ManageConnections` |
| github-reconcile / integration-reconcile | platform (`Query`) | `sqs:SendMessage` to their queue |
| qa-ingestion | accounts, api-keys, platform | S3 evidence `PutObject`, `sqs:SendMessage` qa-reports |
| qa-processor | accounts, api-keys, platform | S3 evidence get/delete, qa-reports consume, `ManageConnections` |
| integration-processor | agents, platform | `pjsmidnightlabs/prod/integrations/*` secrets, integration-sync consume, `ManageConnections` |
| integration-webhook | platform (`GetItem`) | integration secrets, `sqs:SendMessage` integration-sync |
| orchestrator-api, execution-maintenance, host-health | platform | `ManageConnections` |
| realtime | platform | — |
| email-worker (SES only) | platform | `ses:SendEmail` on the identity (+ configuration set) |

The `auth` stack has the Cognito identity pool's authenticated and unauthenticated roles (Amplify defaults, no extra
policies). The root stack has the branch-linker roles (`amplify:GetBranch`, `amplify:UpdateBranch`,
`lambda:InvokeFunction`).

## DynamoDB tables

All on-demand (`PAY_PER_REQUEST`), SSE enabled, point-in-time recovery enabled, deletion protection enabled,
`DeletionPolicy`/`UpdateReplacePolicy` **Retain** in production (generated names and destroy elsewhere).

| Logical ID | Name | Keys | GSIs | TTL |
| --- | --- | --- | --- | --- |
| `PmlAccountsTableA0C8A2CB` | `pml-accounts` | `pk` | — | `expires_at` |
| `PmlApiKeysTableE171EC0E` | `pml-api-keys` | `key_id` | `account-index` (`account_id`, `created_at`, INCLUDE) | — |
| `PmlAgentsTableD58A9912` | `pml-agents` | `account_id` / `agent_id` | — | — |
| `PmlMessagesTable19A44EE2` | `pml-messages` | `account_id` / `message_id` | `agent-index` (`agent_key`, `message_id`, ALL) | `expires_at` |
| `PmlPlatformTable5E5A8337` | `pml-platform` | `pk` / `sk` | `gsi1` (`gsi1pk`, `gsi1sk`, ALL) | `expires_at` |

## S3

| Logical ID | Notes |
| --- | --- |
| `PmlQaEvidenceBucketABA0C193` | QA evidence and automated report uploads. Generated name, SSE-S3 (AES256), all public access blocked, bucket-owner-enforced ownership, CORS for the site origins (GET/POST), lifecycle: expire `acct/` objects after 365 days, abort incomplete multipart uploads after 1 day. Retain in production. |
| `PmlQaEvidenceBucketPolicy266B8AF3` | Denies every request without TLS (`aws:SecureTransport=false`). |

## SQS queues

SQS-managed SSE, TLS-only queue policies. Queues are `DeletionPolicy: Delete` in every environment (transient work).

| Queue (production name) | Visibility | Retention | Redrive | Consumer |
| --- | --- | --- | --- | --- |
| `pjsmidnightlabs-agent-events` | 180 s | 4 days | → `…-agent-events-dlq` after 5 receives | processor |
| `pjsmidnightlabs-github-events` | 720 s | 4 days | → `…-github-events-dlq` after 5 | github-processor |
| `pjsmidnightlabs-qa-reports` | 360 s | 4 days | → `…-qa-reports-dlq` after 5 | qa-processor |
| `pjsmidnightlabs-integration-sync` | 720 s | 4 days | → `…-integration-sync-dlq` after 5 | integration-processor |
| four DLQs | — | 14 days | — | none (alarms, readiness check) |

All four event source mappings report partial batch failures (`ReportBatchItemFailures`) with a 2 s batching window.

## EventBridge schedules

| Rule | Schedule | Target | Input | Retries |
| --- | --- | --- | --- | ---: |
| `PmlGitHubReconcileSchedule85A8941D` | `rate(6 hours)` (`PML_GITHUB_RECONCILE_HOURS`) | github-reconcile | default event | 2 |
| `PmlIntegrationReconcileSchedule5A333A07` | `rate(1 hour)` (`PML_INTEGRATION_RECONCILE_HOURS`) | integration-reconcile | default event | 2 |
| `PmlExecutionMaintenanceSchedule2AC4D4D3` | `rate(1 minute)` | execution-maintenance (incl. rule runner) | default event | 0 |
| `PmlHostHealthScheduleFD6E1F6F` | `rate(1 minute)` | host-health | default event | 0 |
| `PmlEmailWorkerSchedule…` (SES only) | `rate(1 minute)` | email-worker | `{}` | 0 |
| `PmlEmailDailySummarySchedule…` (SES only) | `cron(0 7 * * ? *)` | email-worker | `{"mode":"daily_summary"}` | 2 |

## APIs

| API | Logical ID | Protocol | Routes | Integrations | Authorizers | Stage |
| --- | --- | --- | ---: | ---: | ---: | --- |
| `pjsmidnightlabs-prod` | `PmlHttpApi3258DEFE` | HTTP | **271** | 7 | 1 (Cognito JWT) | `$default`, auto-deploy, 50 req/s, burst 100, access logs |
| `pjsmidnightlabs-prod-realtime` | `PmlRealtimeApiE81EDCD6` | WebSocket | 3 | 1 | 0 | `prod`, 50 req/s, burst 100 |

HTTP API routes by integration (synthesized):

| Integration → function | Routes | Authorization |
| --- | ---: | --- |
| dashboard (two integrations sharing one function) | 38 + 217 = 255 | Cognito JWT |
| orchestrator-api | 10 | none at the gateway; host credential checked in the handler; 20 req/s, burst 40 per route |
| ingestion | 1 (`POST /v1/report`) | none at the gateway; API key checked in the handler |
| qa-ingestion | 2 | API key in the handler |
| integration-webhook (Trello) | 2 (`HEAD`, `POST`) | per-connection webhook secret in the handler; 20 req/s, burst 40 |
| github-webhook | 1 | HMAC signature in the handler |

The HTTP API has CORS for the three site origins (methods GET, POST, PATCH, PUT, DELETE, OPTIONS; headers
`authorization`, `content-type`; no credentials; max age 600 s). There is no catch-all route: every route is an
explicit method and path. The WebSocket API authenticates in its `$connect` handler.

API Gateway quota context: routes per HTTP API default 300 (adjustable per API); the core API is at 90.3 %
([ADR-0034](adr/0034-capacity-management.md)).

## Monitoring

* **SNS:** `PmlAlarmTopic778C62CE` (`pjsmidnightlabs-prod-alarms`, SSE with the AWS managed SNS key) and an e-mail
  subscription to `PML_ALARM_EMAIL`.
* **Alarms (24):** four DLQ-not-empty alarms, two queue-age alarms (agent-events > 300 s, github-events > 1800 s),
  Lambda `Errors` alarms for 14 of the 15 functions (all except qa-ingestion), processor throttles, API 5xx (> 5 in
  5 min), GitHub signature failures and execution-maintenance step failures (from two log metric filters, namespace
  `PjsMidnightLabs`).
* **Log groups (16):** 15 function log groups plus `/aws/apigateway/pjsmidnightlabs-prod-access` (request id, route,
  status, latency; no headers, query strings or bodies). 30-day retention, retained in production.

## Secrets Manager

* **Created by the stack:** one secret, `PmlGitHubAppSecretFFE8B6D3` (`pjsmidnightlabs/prod/github-app`), with a
  generated `webhook_secret`; **Retain**.
* **Referenced by prefix, created at run time by the application:** Trello connection secrets under
  `pjsmidnightlabs/prod/integrations/<account_id>/<connection_id>` (dashboard, integration processor and webhook may
  read them; [ADR-0029](adr/0029-v051-owner-decisions.md)). They are not CloudFormation resources, so stack updates
  and rollbacks never touch them.

## SES (conditional)

No SES identity, configuration set or e-mail resource is created by the stack. With `PML_EMAIL_SENDER` and
`PML_EMAIL_IDENTITY_ARN` set, `pml` gains the e-mail worker (9 resources above) and `ses:SendEmail` on the owner's
existing identity. Cognito's own verification e-mails use the Cognito default sender.

## Cognito (`auth` stack)

| Logical ID | Type | Notes |
| --- | --- | --- |
| `amplifyAuthUserPool4BA7F805` | User pool | E-mail sign-in, code verification, case-insensitive usernames, password ≥ 12 with upper/lower/digit, temporary password 3 days, account recovery by e-mail, **deletion protection ACTIVE** in production (the CloudFormation `DeletionPolicy` is Amplify's default `Delete`, so the deletion protection is what stops an accidental delete) |
| `amplifyAuthUserPoolAppClient2626C6F8` | App client | SRP + refresh token flows only, no secret, token revocation, prevent user-existence errors, access/ID tokens 60 min, refresh 30 days |
| `amplifyAuthIdentityPool3FDE84CC` | Identity pool | Amplify default (the website does not use AWS credentials from it) |
| `amplifyAuthIdentityPoolRoleAttachment045F17C8` | Role attachment | authenticated / unauthenticated roles |
| `amplifyAuthauthenticatedUserRoleD8DA3689`, `amplifyAuthunauthenticatedUserRole2B524D9E` | IAM roles | no policies attached by this project |

The user pool and client cross into `pml` as two nested-stack parameters (the JWT authorizer's issuer and audience).
There is no Cognito group and no Lambda trigger at v0.5.1.

## Outputs

* **Root (24):** the Amplify client configuration (`userPoolId`, `webClientId`, `identityPoolId`, region, password
  policy, OAuth settings, …) and `customOutputs`, which carries `custom.pml.{api_url, report_url, github_webhook_url,
  qa_report_url, realtime_url}` into `amplify_outputs.json`. Only public values.
* **`pml` (25):** operator values for the CloudFormation console — table names, queue and DLQ URLs, alarm topic ARN,
  GitHub App secret ARN, API/webhook/realtime URLs, the integration secret prefix — plus the two outputs the root
  stack reads for `customOutputs`. None of these are in the public website configuration except the URLs.

## Ownership and dependencies

Every stateful resource has exactly one owning stack. Consumers get references (CDK props → nested-stack parameters),
never a second copy ([ADR-0032](adr/0032-shared-resources-and-cross-stack-references.md)).

| Stateful resource | Owner | Used by (functions) | Protection in production |
| --- | --- | --- | --- |
| Cognito user pool + app client | `auth` | API Gateway JWT authorizer(s); every Cognito-authorized function re-checks claims | Deletion protection |
| `pml-accounts` | `pml` | ingestion, processor, dashboard, qa-ingestion, qa-processor (v0.5.2: AI API `GetItem`) | Retain, deletion protection, PITR |
| `pml-api-keys` | `pml` | ingestion, processor, dashboard, qa-ingestion, qa-processor | Retain, deletion protection, PITR |
| `pml-agents` | `pml` | processor, dashboard, integration-processor | Retain, deletion protection, PITR |
| `pml-messages` | `pml` | processor, dashboard | Retain, deletion protection, PITR |
| `pml-platform` | `pml` | every pml function except ingestion and github-webhook (v0.5.2: AI API read, AI worker put) | Retain, deletion protection, PITR |
| QA evidence bucket | `pml` | dashboard, qa-ingestion, qa-processor | Retain |
| GitHub App secret | `pml` | dashboard, github-webhook, github-processor | Retain |
| Integration secrets (`…/integrations/*`) | application (not CloudFormation) | dashboard, integration-processor, integration-webhook | Outside any stack |
| Log groups | `pml` | their function / the API stage | Retain |
| Queues and DLQs | `pml` | see [SQS queues](#sqs-queues) | Delete (transient) |
| HTTP API, WebSocket API and their stages (endpoint URLs) | `pml` | the website, agents, CI, GitHub, Trello, Orchestrator hosts | URL changes only if the API is replaced; guarded by the diff guard in v0.5.2 |

Dependency order (deterministic, enforced by CloudFormation from the references): `auth` → `pml` → root outputs.
`auth` references nothing.

## Exporting the deployed inventory (read-only)

Run these with read-only credentials of the production account (for example a role with `ReadOnlyAccess`). None of
them change anything.

```bash
export AWS_REGION=us-west-1
ROOT=amplify-d1963zeeaondu0-main-branch-408e1754cd

# The root stack and its nested stacks (logical id -> physical stack name)
aws cloudformation describe-stacks --stack-name "$ROOT" \
  --query 'Stacks[0].[StackStatus,LastUpdatedTime]'
aws cloudformation list-stack-resources --stack-name "$ROOT" \
  --query "StackResourceSummaries[?ResourceType=='AWS::CloudFormation::Stack'].[LogicalResourceId,PhysicalResourceId]" \
  --output table

# Every resource of each nested stack, with physical ids, as JSON files
for STACK in $(aws cloudformation list-stack-resources --stack-name "$ROOT" \
    --query "StackResourceSummaries[?ResourceType=='AWS::CloudFormation::Stack'].PhysicalResourceId" --output text); do
  NAME=$(basename "$(dirname "$STACK")")
  aws cloudformation list-stack-resources --stack-name "$STACK" > "inventory-$NAME.json"
  jq '.StackResourceSummaries | length' "inventory-$NAME.json"
done

# Route counts per API (compare with the synthesized 271 / 3)
aws apigatewayv2 get-apis --query 'Items[].[Name,ApiId,ProtocolType]' --output table
aws apigatewayv2 get-routes --api-id ofb532uo9h --query 'length(Items)'
aws apigatewayv2 get-routes --api-id vseqb33ohj --query 'length(Items)'

# Drift (read-only detection; the result says whether anything was changed outside CloudFormation)
aws cloudformation detect-stack-drift --stack-name "<pml nested stack name>"
```

`detect-stack-drift` starts a read-only detection job; read its result with
`aws cloudformation describe-stack-resource-drifts --stack-name "<name>"`. Attach the JSON files to the v0.5.2 owner
QA ([QA-V052-02](../qa/v0.5.2-owner-qa.md)) so the deployed counts are recorded next to the synthesized ones.

## v0.5.2 delta (synthesized)

From the capacity report and template diff of the infrastructure workstream (`infra/capacity/report.md`,
`infra/capacity/diff-v0.5.2.md`), production scenario. Deployed counts are not known until the owner exports them.

| Stack | v0.5.1 resources | v0.5.2 resources | Change |
| --- | ---: | ---: | --- |
| root | 9 | 10 | + `aiCB353FA3` (the `ai` nested stack); `auth`/`pml` template URLs updated; `customOutputs` gains `custom.services` |
| `auth` | 6 | 7 | + `PlatformOperatorsGroup` (Cognito group `platform-operators`) |
| `pml` | 461 | 461 | 15 Lambda code updates (new shared backend asset), +5 outputs consumed by `ai` (platform table name/ARN, accounts table name/ARN, alarm topic ARN); **no create, no replace, no delete** |
| `ai` (new) | — | 26 | AI HTTP API (2 routes, 1 integration, 1 JWT authorizer, stage, access log group), AI API and worker functions with roles, policies and log groups, permissions boundary, request queue + DLQ with policies, a disabled event source mapping, 4 alarms (only with an alarm e-mail) |
| **Total** | **476** | **504** | |

| API | v0.5.1 routes | v0.5.2 routes |
| --- | ---: | ---: |
| Core HTTP API (`pml`) | 271 | 271 (unchanged) |
| Realtime WebSocket API (`pml`) | 3 | 3 |
| AI HTTP API (`ai`, new) | — | 2 (`GET /v1/ai/health`, `GET /v1/ai/status`) |

Details and diagrams: [modular infrastructure](modular-infrastructure.md).
