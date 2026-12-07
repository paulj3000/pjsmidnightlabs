# Deploying to AWS (SAM)

> **Nothing has been deployed by the implementation work.** Deployment creates billable resources and requires the
> owner's explicit authorization. The legacy `pjsmidnightlabs` S3 bucket is not referenced or modified by this stack.

> **Recommended:** automatic deployments from GitHub — see [github-actions.md](github-actions.md). The manual steps
> below are an alternative.

## Prerequisites
AWS CLI v2 with credentials for the target account, SAM CLI ≥ 1.120, Python 3.13 (or `sam build --use-container`).

## Steps (production, us-west-1)

`samconfig.toml` holds the production defaults (stack `pjsmidnightlabs-prod`, region `us-west-1`, `Environment=prod`).

```bash
make check && make sam-build
sam deploy --config-env prod --resolve-s3 \
  --parameter-overrides Environment=prod AllowedOrigins=https://<branch>.<app-id>.amplifyapp.com AlarmEmail=<you@example.com>
```

`--parameter-overrides` replaces the whole list in `samconfig.toml`, so always include `Environment=prod`.
Prod enables DynamoDB deletion protection + PITR and Cognito deletion protection. A non-prod stack can be created
later with `--stack-name pjsmidnightlabs-dev --parameter-overrides Environment=dev ...`.

## Outputs → frontend configuration

| Output | Amplify variable |
| --- | --- |
| `ApiUrl` | `VITE_API_URL` |
| `ReportUrl` | `VITE_REPORT_API_URL` |
| `Region` | `VITE_AWS_REGION` |
| `UserPoolId` | `VITE_COGNITO_USER_POOL_ID` |
| `UserPoolClientId` | `VITE_COGNITO_USER_POOL_CLIENT_ID` |

## Parameters (selection)
`Environment`, `AllowedOrigins` (comma-separated, exact origins), `LogRetentionDays` (30), `MessageRetentionDays` (0 =
keep forever), `MaxAgentNameLength` 128, `MaxMessageLength` 8192, `MaxRequestBytes` 32768, `MaxDataDepth` 10,
`DefaultRateLimitPerMinute` 600, `DefaultDailyMessageQuota` 100000, `DefaultMaxAgents` 1000, `DefaultMaxApiKeys` 25,
`ApiThrottleRateLimit` 50 rps / `ApiThrottleBurstLimit` 100, `ProcessorMaxConcurrency` 5, `AlarmEmail`.

## After deployment
1. Confirm the SNS e-mail subscription.
2. Configure Amplify ([amplify.md](amplify.md)); then add the Amplify domain to `AllowedOrigins` and redeploy.
3. Before public launch: configure SES for Cognito e-mail (default sender ≈ 50 e-mails/day); optionally a custom
   domain for the API and AWS WAF.
4. Run the [owner QA checklist](../qa/owner-qa-checklist.md).

## Rollback / removal
Tables and the user pool use `DeletionPolicy: Retain`, so deleting the stack leaves data (and costs for stored data).
Rolling back code: redeploy a previous commit. Never delete tables without a backup decision.

Costs: [cost-estimate.md](cost-estimate.md).
