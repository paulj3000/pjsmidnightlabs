# Deploying with AWS Amplify (Gen 2)

Pjs Midnight Labs is an Amplify Gen 2 app, the same model as naughtychess: **pushing to a connected branch deploys
everything.** There is no separate backend deployment and no environment variables to copy.

What happens on every push (`amplify.yml`):

1. **Backend phase** — `npx ampx pipeline-deploy` deploys `amplify/` for that branch: Cognito (`amplify/auth`), the
   AI Engine foundation (`amplify/ai`, v0.5.2, [below](#v052-modular-infrastructure-and-the-ai-stack)) and the
   reporting platform (`amplify/pml/resources.ts`: HTTP API + Cognito JWT authorizer, two SQS queues + DLQs, five
   DynamoDB tables, the GitHub App secret, an EventBridge schedule, the Python Lambdas from `backend/`, CloudWatch
   alarms + SNS). It then writes `frontend/amplify_outputs.json` (Cognito ids, region, API URLs, GitHub webhook URL).
2. **Frontend phase** — builds the React app in `frontend/`, which reads `amplify_outputs.json` at build time.

The `main` branch is production: fixed resource names (`pml-accounts`, `pml-api-keys`, `pml-agents`, `pml-messages`,
`pml-platform`, `pjsmidnightlabs-agent-events[-dlq]`, `pjsmidnightlabs-github-events[-dlq]`, secret
`pjsmidnightlabs/prod/github-app`, `pjsmidnightlabs-prod-*` Lambdas), DynamoDB deletion protection + point-in-time
recovery, Cognito deletion protection, and data retained if the branch is ever removed. Any other connected branch gets
its own isolated copy with generated names that is deleted with the branch.

## One-time setup (Amplify console)

The app is already connected to GitHub. Check these once:

1. **Service role** — *App settings → IAM roles → Service role*: the role must have the AWS managed policy
   **`AmplifyBackendDeployFullAccess`** (the same as naughtychess). Without it the Backend phase fails with an
   access-denied error.
2. **Region** — the backend is deployed to the Amplify app's region. For `us-west-1`, the app must live in US West
   (N. California). If this account/region has never run CDK, the first build bootstraps it (or run
   `npx cdk bootstrap aws://<account>/us-west-1` once).
3. **Build image** — the default Amazon Linux 2023 image works (Node 22 is selected by `amplify.yml`).
4. **Rewrites and redirects** → *Manage redirects* → *Open text editor* → paste `deploy/amplify-rewrites.json`
   (SPA fallback: all non-file paths → `/index.html` with 200). Required for deep links like `/agents/...`.
5. **Custom headers** → nothing to paste: `customHttp.yml` at the repository root (HSTS, report-only CSP, nosniff,
   `X-Frame-Options: DENY`, Referrer-Policy, Permissions-Policy, long caching for `/assets/*`, `no-cache` for
   `index.html`) is applied by Amplify Hosting on every build. Leave *Hosting → Custom headers* in the console empty
   (or identical) so there is a single source. Details: [verification-v0.5.1.md §3](verification-v0.5.1.md#3-security-headers-rewrites-and-redirects).
6. Optional **environment variables** (*Hosting → Environment variables*). None are secrets.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PML_ALARM_EMAIL` | — | E-mail subscribed to CloudWatch alarms (confirm the SNS e-mail) |
| `PML_ALLOWED_ORIGINS` | — | Extra site origins for CORS, comma-separated (e.g. a custom domain). The branch's `amplifyapp.com` URL is always allowed; production also always allows `https://pjsmidnightlabs.com` and `https://www.pjsmidnightlabs.com` |
| `PML_PRODUCTION_BRANCH` | `main` | Branch that gets production settings |
| `PML_LOG_RETENTION_DAYS` | `30` | 7, 14, 30, 60, 90, 180 or 365 |
| `PML_MESSAGE_RETENTION_DAYS` | `0` | Expire messages after N days (0 = keep) |
| `PML_MAX_AGENT_NAME_LENGTH` / `PML_MAX_MESSAGE_LENGTH` / `PML_MAX_REQUEST_BYTES` / `PML_MAX_DATA_DEPTH` | 128 / 8192 / 32768 / 10 | Report limits |
| `PML_DEFAULT_RATE_LIMIT_PER_MINUTE` / `PML_DEFAULT_DAILY_MESSAGE_QUOTA` | 600 / 100000 | Per-account limits |
| `PML_DEFAULT_MAX_AGENTS` / `PML_DEFAULT_MAX_API_KEYS` | 1000 / 25 | Per-account limits |
| `PML_API_THROTTLE_RATE_LIMIT` / `PML_API_THROTTLE_BURST_LIMIT` | 50 / 100 | API stage throttling |
| `PML_PROCESSOR_MAX_CONCURRENCY` | 5 | Max concurrent processor invocations (2–1000) |
| `PML_DEFAULT_MAX_PROJECTS` | 200 | Projects per account (1–10000) — v0.2 |
| `PML_MAX_REPOSITORIES_PER_ACCOUNT` | 100 | Tracked GitHub repositories per account (1–2000) — v0.2 |
| `PML_ACTIVITY_RETENTION_DAYS` | 365 | Activity events and agent executions expire after N days (1–3650) — v0.2 |
| `PML_AUDIT_RETENTION_DAYS` | 730 | Audit events expire after N days (30–3650) — v0.2 |
| `PML_GITHUB_DATA_RETENTION_DAYS` | 180 | Synced commits, workflow runs and checks expire after N days (7–3650) — v0.2 |
| `PML_GITHUB_RECONCILE_HOURS` | 6 | Interval of the GitHub reconciliation schedule (1–24) — v0.2 |
| `PML_GITHUB_PROCESSOR_MAX_CONCURRENCY` | 2 | Max concurrent GitHub processor invocations (2–50) — v0.2 |
| `PML_EMAIL_SENDER` + `PML_EMAIL_IDENTITY_ARN` | — | Optional email notifications (v0.5.1). Both or neither: sender address (`a@x` or `Name <a@x>`) of a **verified** SES identity and that identity's ARN. Unset = email off: no email worker, no schedules, no SES permission. See [email notifications](../notifications/email.md) |
| `PML_EMAIL_REGION` / `PML_EMAIL_CONFIGURATION_SET` | — | Optional SES region (must match the identity ARN) and configuration set (also added to the worker's `ses:SendEmail` resources) |
| `PML_APP_BASE_URL` | — | Optional https origin for links in emails, e.g. `https://pjsmidnightlabs.com` |
| `PML_EMAIL_HOURLY_LIMIT` / `PML_EMAIL_DAILY_LIMIT` / `PML_EMAIL_HISTORY_DAYS` | 20 / 100 / 30 | Per-account email limits and delivery-history retention |

Invalid values fail the Backend phase with a clear message.

## After the first successful build

1. Open the site, sign up, confirm the e-mail code, create an API key, send a test report (Integration page).
2. Confirm the SNS subscription e-mail if `PML_ALARM_EMAIL` is set.
3. Before public launch: configure Amazon SES for Cognito e-mail (default sender ≈ 50 e-mails/day).
4. Run the [owner QA checklist](../qa/owner-qa-checklist.md).

Operator values (table names, queue URLs, alarm topic, GitHub App secret ARN, GitHub webhook URL) are outputs of the `pml` nested stack in the CloudFormation
console. They are deliberately not in `amplify_outputs.json`, which is bundled into the public website.

## v0.2: projects, GitHub integration, activity

> Deployment happens through Amplify when the change is pushed to (merged into) `main`; there is no manual deploy
> step. This change was built and tested locally (pytest with moto, Vitest, Playwright against the local API, CDK
> synth tests). **A live deployment to AWS and the integration with the real GitHub have not been verified by this
> change.** Run the [owner QA checklist](../qa/owner-qa-checklist.md#v02) after the first deployment.

### New resources (all additive)

| Resource | Production name | Notes |
| --- | --- | --- |
| DynamoDB table | `pml-platform` | PK/SK + sparse GSI `gsi1`, TTL `expires_at`, on-demand ([database](../architecture/database.md), [ADR-0013](../architecture/adr/0013-platform-single-table.md)) |
| SQS queue + DLQ | `pjsmidnightlabs-github-events`, `…-dlq` | Visibility 720 s, 4-day retention, DLQ after 5 receives (14 days), SSE, TLS-only |
| Secrets Manager secret | `pjsmidnightlabs/prod/github-app` | GitHub App credentials; generated `webhook_secret`, other fields empty |
| Lambda | `pjsmidnightlabs-prod-github-webhook` | `POST /v1/github/webhook` (no JWT; HMAC signature) — 256 MB, 10 s |
| Lambda | `pjsmidnightlabs-prod-github-processor` | GitHub queue consumer (batch 5) — 512 MB, 120 s |
| Lambda | `pjsmidnightlabs-prod-github-reconcile` | Scheduled resync — 256 MB, 60 s |
| EventBridge rule | generated | `rate(PML_GITHUB_RECONCILE_HOURS hours)`, 2 retries |
| CloudWatch alarms | `pjsmidnightlabs-<env>-github-*` | DLQ not empty, queue age > 30 min, errors of the three functions, > 10 signature failures / 5 min (metric filter) |
| API routes | — | `POST /v1/github/webhook` plus the v0.2 dashboard routes behind the Cognito authorizer |

The four v0.1 tables, the agent queue and the existing Lambdas keep their names and settings; the processor and
dashboard functions gain permissions on `pml-platform` (no function is granted `Scan`; the webhook receiver has no
database access). In production the table, the secret and all log groups are **retained** and the table has deletion
protection and PITR; the queues are always deleted with the stack (they hold only transient work).

### Dev vs. prod

| | Production (`PML_PRODUCTION_BRANCH`, default `main`) | Other branches / sandbox |
| --- | --- | --- |
| Names | Fixed (above) | Generated by CloudFormation, deleted with the branch |
| `pml-platform` | Deletion protection, PITR, retained | No protection, destroyed with the branch |
| GitHub App secret | `pjsmidnightlabs/prod/github-app`, retained | Generated name, destroyed — each branch has its own secret to fill in |
| CORS | Branch Amplify URL + `https://pjsmidnightlabs.com`, `https://www.pjsmidnightlabs.com` + `PML_ALLOWED_ORIGINS` | Also `http://localhost:5173` |

A GitHub App has one webhook URL, so normally only production receives webhooks. A non-production branch can use the
same App credentials (copied into its own secret) and still sync through tracking, *Refresh* and the reconcile
schedule, or use a separate test App pointing at that branch's webhook URL.

### After the first v0.2 deployment

1. Register the GitHub App and fill in the secret as described in
   [GitHub App setup](../github/github-app-setup.md). The webhook URL is the `GitHubWebhookUrl` stack output (also
   `custom.pml.github_webhook_url` in `amplify_outputs.json`); use the generated `webhook_secret` from the secret as the
   App's webhook secret. Fill in `app_id`, `app_slug`, `client_id`, `client_secret` and `private_key`; never commit
   these values or put them in Amplify environment variables.
2. Lambdas cache the secret for up to 5 minutes; after that the GitHub page offers *Connect GitHub* instead of
   "GitHub App not configured".
3. Confirm the SNS e-mail subscription if new alarms should reach you (same topic as before).
4. Run the [v0.2 owner QA checklist](../qa/owner-qa-checklist.md#v02).

### Rollback

* Revert the v0.2 commit(s) on `main` and push; Amplify redeploys the previous backend and website. The four
  original tables are untouched by v0.2, so reporting data stays intact.
* The retained production resources (`pml-platform`, the GitHub App secret, log groups) are **not** deleted when they
  leave the stack. Because their names are fixed, a later re-deploy of v0.2 would fail until they are deleted (after a
  backup/export if the data matters; the table's deletion protection must be turned off first) or imported.
* Agent items keep the extra v0.2 attributes, which the earlier code ignores. The earlier ingestion validation
  rejects unknown fields, so clients that send v0.2 fields (`event`, `git`, `host`, …) would get validation errors.
  The project restriction of API keys is a v0.2 feature and would not be enforced by earlier code — revoke
  project-scoped keys before rolling back.
* Uninstall the GitHub App from GitHub (or remove its webhook URL) so GitHub stops delivering to a removed route.

## Personal cloud sandbox (optional)

`npm run sandbox` (`ampx sandbox`) deploys a private copy of the backend with your local AWS credentials and writes
`frontend/amplify_outputs.json`, so `npm run dev` talks to real AWS. `npm run sandbox:delete` removes it. This creates
billable resources. For day-to-day work without AWS, use `make dev` (local API + mock sign-in).

## v0.5.1: infrastructure changes

All additive; deployed by the normal Amplify build. Built and tested with CDK synth tests only — **not deployed or
verified against AWS by this change**.

| Change | Details |
| --- | --- |
| 28 new dashboard routes (Cognito JWT, shared dashboard integration and API-scoped permission) | Budgets (9), rule executions (2), email notifications (6) in `DASHBOARD_ROUTES_V5`; WIP limits (5) and task branches (5) in `DASHBOARD_ROUTES_V4`; `GET /v1/readiness` in `DASHBOARD_ROUTES_V51`. The HTTP API now has 274 routes (HTTP API quota: 300 per API, adjustable). |
| Dashboard Lambda | Env `DLQ_URL`, `GITHUB_DLQ_URL`, `QA_DLQ_URL`, `INTEGRATION_DLQ_URL`, `QUEUE_URL`; `sqs:GetQueueAttributes` on the four DLQ ARNs only ([readiness](../operations/readiness.md)) |
| Rule processor | Runs inside the existing every-minute `execution-maintenance` function (`rules.runner.run_due`); no queue or new permission |
| Email worker (only when `PML_EMAIL_SENDER` and `PML_EMAIL_IDENTITY_ARN` are set) | Lambda `pjsmidnightlabs-prod-email-worker` (`notifications.email_worker.handler`, 256 MB, 120 s); EventBridge `rate(1 minute)` with input `{}` (no retries) and `cron(0 7 * * ? *)` with input `{"mode":"daily_summary"}` (2 retries); `ses:SendEmail` on the identity ARN (+ configuration set ARN) on this function only; platform table read/write + `BatchWriteItem`; alarm `pjsmidnightlabs-<env>-email-worker-errors`. The `PML_EMAIL_*` / `PML_APP_BASE_URL` variables are set on every function because any function that creates a notification plans its email. |
| Hosting headers | `customHttp.yml` (repository root) replaces the manual paste of `deploy/amplify-custom-headers.yml` (now a pointer) |

The `pml` stack has about 462 CloudFormation resources (471 with email configured); the CloudFormation limit is
500 per stack, so the next large batch of routes should move to a nested stack or a separate API. *(v0.5.2 measures
this exactly from the synthesized template — 461, or 470 with e-mail — and adds new resources in the `ai` stack; see
below.)*

Costs: [cost-estimate.md](cost-estimate.md).

## v0.5.2: modular infrastructure and the `ai` stack

Deployed by the normal Amplify build, like every earlier version; there is no new pipeline and nothing to deploy by
hand ([ADR-0033](../architecture/adr/0033-deployment-strategy.md)). Verified with synthesized templates and automated
tests only — **not deployed or verified against AWS by this change**. Run the
[v0.5.2 owner QA](../qa/v0.5.2-owner-qa.md) after the deployment.

### What the build changes

| Stack | Change (synthesized, production) |
| --- | --- |
| root | Adds the `ai` nested stack; `amplify_outputs.json` gains `custom.services` |
| `auth` | Adds the Cognito group `platform-operators` (no members) |
| `pml` | Lambda code updates and 5 new outputs referenced by `ai`; **no resource created, replaced or deleted**; every name, URL and table unchanged |
| `ai` (new) | AI HTTP API (`GET /v1/ai/health`, `GET /v1/ai/status`), functions `pjsmidnightlabs-prod-ai-api` and `pjsmidnightlabs-prod-ai-worker`, queues `pjsmidnightlabs-ai-requests` and `pjsmidnightlabs-ai-requests-dlq`, a permissions boundary, log groups `/aws/lambda/pjsmidnightlabs-prod-ai-{api,worker}` and `/aws/apigateway/pjsmidnightlabs-prod-ai-access` (retained in production), and four alarms when `PML_ALARM_EMAIL` is set — 26 resources |

Full list, counts and diagrams: [infrastructure inventory](../architecture/infrastructure-inventory.md),
[modular infrastructure](../architecture/modular-infrastructure.md). The synthesized diff is committed in
`infra/capacity/diff-v0.5.2.md`.

### New environment variables (optional, none are secrets)

| Variable | Default | Purpose |
| --- | --- | --- |
| `PML_AI_ENABLED` | `false` | Platform AI flag: enables the AI worker's SQS event source and lets accounts turn AI on. Off: nothing polls the AI queue and every account's AI is off. When `true`, accounts still need to enable AI themselves, and **paid providers make calls only after an owner stores credentials and sets a budget** ([AI production defaults](../ai/production-defaults.md), [pilot](../ai/pilot.md)). |
| `PML_AI_BEDROCK_ENABLED` | `false` | Grants the AI worker `bedrock:InvokeModel` / `InvokeModelWithResponseStream` on foundation models and inference profiles in the deployment region. Needed only for the Amazon Bedrock provider (v0.6); leave it off unless the owner runs the [AI pilot](../ai/pilot.md) on Bedrock. |
| `PML_AI_API_THROTTLE_RATE_LIMIT` / `PML_AI_API_THROTTLE_BURST_LIMIT` | 10 / 20 | AI API stage throttling |
| `PML_AI_WORKER_MAX_CONCURRENCY` | 2 | Maximum concurrent AI worker invocations (2–50) |

CORS origins of the AI API are the same as the core API's (`PML_ALLOWED_ORIGINS` and the built-in site origins).
Provider credentials for later releases go into Secrets Manager under `pjsmidnightlabs/<env>/ai/*` — never into
Amplify environment variables.

### Website configuration (`amplify_outputs.json`)

`custom.pml` keeps exactly its v0.5.1 keys and values. v0.5.2 adds `custom.services` with one URL per service:

| Key | Value |
| --- | --- |
| `core_api_url` | the core HTTP API (same as `custom.pml.api_url`) |
| `reporting_url` | `…/v1/report` |
| `integrations_webhook_url` | `…/v1/github/webhook` |
| `qa_report_url` | `…/v1/qa/reports` |
| `orchestrator_api_url` | the core API (the Orchestrator host API lives there today) |
| `realtime_url` | the WebSocket URL |
| `ai_api_url` | the new AI HTTP API |

Only public URLs are published. Queue URLs, ARNs and the AI secret prefix are outputs of the `ai` nested stack in the
CloudFormation console, not of the website configuration. The frontend reads these values through
`frontend/src/config/services.ts`; a build without `ai_api_url` still works and shows AI as "not configured".

### Platform operators

The readiness page shows infrastructure details (synthesized capacity, queue health, AI configuration, deployment
status) only to members of the Cognito group **`platform-operators`**. Nobody is a member after the deployment. To add
a user (yourself, for example):

1. AWS console → **Amazon Cognito** → **User pools** → the pool `us-west-1_GZZZEbQkX` (region us-west-1).
2. **Groups** tab → **platform-operators** → **Add user to group**.
3. Select the user (the *User name* column; search by e-mail) → **Add**.
4. The user signs out of the website and signs in again. Group membership is part of the access token, so an existing
   session shows the change only after its token is refreshed (at most 60 minutes).

To remove a user, use **Remove user from group** on the same page. Grant membership only to people who operate the
platform; it reveals infrastructure capacity, not other tenants' data. CLI equivalent (a write; run it yourself):
`aws cognito-idp admin-add-user-to-group --region us-west-1 --user-pool-id us-west-1_GZZZEbQkX --username <user name> --group-name platform-operators`.

### CI checks before merging to `main`

The *infrastructure* job runs the CDK synth tests, the **capacity gate** (`npm run infra:capacity`) and the **template
diff guard** (`npm run infra:diff -- --base <previous main>`). Merge only when it is green
([ADR-0034](../architecture/adr/0034-capacity-management.md), [ADR-0035](../architecture/adr/0035-stateful-resource-protection.md)).

### Rollback

Revert the v0.5.2 commit(s) on `main` and push. Amplify deletes the `ai` nested stack and the `platform-operators`
group and restores the previous Lambda code in `pml`; no table, bucket, secret or URL changes, and no data is lost (AI
usage records are in `pml-platform`; the AI queues hold only transient messages). Before re-deploying v0.5.2 later,
delete the three retained AI log groups (`/aws/lambda/pjsmidnightlabs-prod-ai-api`,
`/aws/lambda/pjsmidnightlabs-prod-ai-worker`, `/aws/apigateway/pjsmidnightlabs-prod-ai-access`), or the deployment
fails because they already exist. The template diff guard flags the deletions in the revert commit; add them to
`infra/diff-allowlist.json` with the owner's authorization as the reason. Details:
[ADR-0033](../architecture/adr/0033-deployment-strategy.md#rollback). Practise this on a non-production branch first
([QA-V052-08](../qa/v0.5.2-owner-qa.md)).

Costs: [cost estimate](cost-estimate.md#v052-ai-stack).
