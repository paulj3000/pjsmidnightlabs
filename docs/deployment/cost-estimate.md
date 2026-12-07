# Cost estimate (us-west-1 / N. California, on-demand, December 2026 — verify with the AWS Pricing Calculator)

> Figures below were derived from us-east-1 list prices. us-west-1 is typically ~10–20% higher for Lambda, DynamoDB,
> SQS and data transfer, so add that margin; the order of magnitude is unchanged.

Per accepted report (approximate): 1 HTTP API request, 1 ingestion Lambda (256 MB arm64, ~30–60 ms), ~4 DynamoDB
reads/writes at ingestion (key read, rate/quota counters), 1 SQS send + batched receive/delete, processor share of a
batch, ~6–10 DynamoDB write units (transactional put + counters + latest update), ~1–2 KB of logs.

| Volume / month | API GW | Lambda | SQS | DynamoDB | Logs | **Total (approx.)** |
| --- | --- | --- | --- | --- | --- | --- |
| 10,000 reports | <$0.01 | free tier | <$0.01 | ~$0.10 | <$0.10 | **< $1** |
| 100,000 | $0.10 | ~$0.10 | $0.05 | ~$0.80 | ~$0.25 | **~$1–2** |
| 1,000,000 | $1.00 | ~$1.00 | $0.50 | ~$7–9 | ~$1–2 | **~$11–14** |
| 10,000,000 | $10 | ~$10 | $5 | ~$70–90 | ~$10–15 | **~$105–130** |

Plus, independent of volume:
* DynamoDB storage $0.25/GB-month (1 M messages ≈ 1 GB); PITR (prod) $0.20/GB-month.
* Cognito: Essentials/Lite tiers include a free MAU allowance (10,000 MAU at the time of writing); SES ≈ $0.10 / 1,000 e-mails.
* Amplify Hosting: build ≈ $0.01/min, hosting $0.023/GB stored + $0.15/GB served (small SPA → typically < $1/month).
* CloudWatch alarms: 13 standard alarms (7 from v0.1 + 6 GitHub alarms in v0.2) at ≈ $0.10 each ≈ $1.30/month; SNS
  e-mail is free at this scale.
* Dashboard polling: every open dashboard tab calls 1–3 endpoints per minute ≈ 130k requests/month per tab left open
  24×7 (≈ $0.30 incl. Lambda/DynamoDB reads).

Cost controls: per-account rate limit and daily quota, stage throttling, `ProcessorMaxConcurrency`, log retention,
optional `MessageRetentionDays` TTL. Consider an AWS Budget alert before going live.

## v0.2 additions (estimates)

All figures are rough estimates on the same price basis as above; verify with the AWS Pricing Calculator.

| Resource | Fixed cost | Usage cost (estimate) |
| --- | --- | --- |
| Secrets Manager (GitHub App secret) | ≈ $0.40/month | $0.05 per 10,000 reads; Lambdas cache the secret for 5 minutes → typically cents |
| CloudWatch alarms (6 new) | ≈ $0.60/month | The signature-failure metric filter publishes one custom metric (≈ $0.30/month beyond the free tier) |
| EventBridge schedule | none | At the default 6 h, ~120 invocations/month — negligible |
| GitHub SQS queue + DLQ | none | ≈ $0.40 per million requests; the second event source mapping long-polls while idle (a few hundred thousand empty receives/month, largely within the 1 M free tier) |
| GitHub Lambdas (arm64) | none | Webhook ~256 MB × tens of ms per delivery; processor 512 MB per delivery/sync; reconcile ~4 runs/day |
| `pml-platform` (on-demand) | none | Writes/reads below; storage $0.25/GB-month (+ PITR in prod) |

Per accepted agent report, v0.2 adds roughly one activity event (written in a transaction with its dedupe guard, so
≈ 4 write units) plus an execution/host update when the report carries `session_id`/`execution`/`host`, and cached
project/repository queries per batch — an estimated +5–7 write units per report on top of the table above.

**Heartbeats** cost about as much as a report (API request, ingestion, SQS, processor, one agent update) but write no
message or activity rows. One agent with a 60-second heartbeat ≈ 43,000 requests/month, so 10 agents ≈ 430,000 —
roughly the cost of the 100,000–1,000,000 report rows above (an estimated $2–6/month). Heartbeats also count toward the
per-account rate limit and daily quota.

**GitHub sync:** each sync of one repository reads at most ~400 recent items (branches 100, commits 30, PRs 50,
issues 50, workflows 50, runs 30, releases 20, tags 30, contributors 30) and upserts them. At the default 6-hour
reconcile interval that is ~120 syncs per repository per month — an estimated $0.03–0.05 per tracked repository per
month in DynamoDB writes plus well under $0.01 of Lambda time. Webhook deliveries add one API request, two short Lambda
invocations, an SQS round trip and a few writes each (≈ $5–10 per million deliveries, estimate). GitHub API calls
themselves are free but rate-limited; rate-limited jobs are delayed, not retried immediately.

**Dashboard polling:** `/v1/overview` and the project overview read projects, repositories, pull requests and (for
up to 100 open PRs) their checks and reviews on every 60-second refresh. With ~10 tracked repositories a tab left open
24×7 is estimated at $0.50–2/month in reads and Lambda time; close idle tabs.

v0.2 cost controls: `PML_MAX_REPOSITORIES_PER_ACCOUNT`, `PML_DEFAULT_MAX_PROJECTS`, `PML_GITHUB_RECONCILE_HOURS`,
`PML_GITHUB_PROCESSOR_MAX_CONCURRENCY`, the three retention settings (TTL deletes are free), the 60-second manual
refresh cooldown and bounded sync sizes.
