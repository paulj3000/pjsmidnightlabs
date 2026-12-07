# Deploying with AWS Amplify (Gen 2)

Pjs Midnight Labs is an Amplify Gen 2 app, the same model as naughtychess: **pushing to a connected branch deploys
everything.** There is no separate backend deployment and no environment variables to copy.

What happens on every push (`amplify.yml`):

1. **Backend phase** — `npx ampx pipeline-deploy` deploys `amplify/` for that branch: Cognito (`amplify/auth`), and the
   reporting platform (`amplify/pml/resources.ts`: HTTP API + Cognito JWT authorizer, SQS queue + DLQ, four DynamoDB
   tables, the Python Lambdas from `backend/`, CloudWatch alarms + SNS). It then writes
   `frontend/amplify_outputs.json` (Cognito ids, region, API URLs).
2. **Frontend phase** — builds the React app in `frontend/`, which reads `amplify_outputs.json` at build time.

The `main` branch is production: fixed resource names (`pml-accounts`, `pml-api-keys`, `pml-agents`, `pml-messages`,
`pjsmidnightlabs-agent-events[-dlq]`, `pjsmidnightlabs-prod-*` Lambdas), DynamoDB deletion protection + point-in-time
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
| `PML_ALLOWED_ORIGINS` | — | Extra site origins for CORS, comma-separated (e.g. a custom domain). The branch's `amplifyapp.com` URL is always allowed |
| `PML_PRODUCTION_BRANCH` | `main` | Branch that gets production settings |
| `PML_LOG_RETENTION_DAYS` | `30` | 7, 14, 30, 60, 90, 180 or 365 |
| `PML_MESSAGE_RETENTION_DAYS` | `0` | Expire messages after N days (0 = keep) |
| `PML_MAX_AGENT_NAME_LENGTH` / `PML_MAX_MESSAGE_LENGTH` / `PML_MAX_REQUEST_BYTES` / `PML_MAX_DATA_DEPTH` | 128 / 8192 / 32768 / 10 | Report limits |
| `PML_DEFAULT_RATE_LIMIT_PER_MINUTE` / `PML_DEFAULT_DAILY_MESSAGE_QUOTA` | 600 / 100000 | Per-account limits |
| `PML_DEFAULT_MAX_AGENTS` / `PML_DEFAULT_MAX_API_KEYS` | 1000 / 25 | Per-account limits |
| `PML_API_THROTTLE_RATE_LIMIT` / `PML_API_THROTTLE_BURST_LIMIT` | 50 / 100 | API stage throttling |
| `PML_PROCESSOR_MAX_CONCURRENCY` | 5 | Max concurrent processor invocations |

Invalid values fail the Backend phase with a clear message.

## After the first successful build

1. Open the site, sign up, confirm the e-mail code, create an API key, send a test report (Integration page).
2. Confirm the SNS subscription e-mail if `PML_ALARM_EMAIL` is set.
3. Before public launch: configure Amazon SES for Cognito e-mail (default sender ≈ 50 e-mails/day).
4. Run the [owner QA checklist](../qa/owner-qa-checklist.md).

Operator values (table names, queue URLs, alarm topic) are outputs of the `pml` nested stack in the CloudFormation
console. They are deliberately not in `amplify_outputs.json`, which is bundled into the public website.

## Personal cloud sandbox (optional)

`npm run sandbox` (`ampx sandbox`) deploys a private copy of the backend with your local AWS credentials and writes
`frontend/amplify_outputs.json`, so `npm run dev` talks to real AWS. `npm run sandbox:delete` removes it. This creates
billable resources. For day-to-day work without AWS, use `make dev` (local API + mock sign-in).

Costs: [cost-estimate.md](cost-estimate.md).
