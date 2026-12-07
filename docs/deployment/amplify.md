# Deploying with AWS Amplify (Gen 2)

Pjs Midnight Labs is an Amplify Gen 2 app, the same model as naughtychess: **pushing to a connected branch deploys
everything.** There is no separate backend deployment and no environment variables to copy.

What happens on every push (`amplify.yml`):

1. **Backend phase** — `npx ampx pipeline-deploy` deploys `amplify/` for that branch: Cognito (`amplify/auth`), and the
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
5. **Custom headers** → paste `deploy/amplify-custom-headers.yml` (HSTS, CSP, `frame-ancestors 'none'`, nosniff,
   long caching for `/assets/*`).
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

Costs: [cost-estimate.md](cost-estimate.md).
