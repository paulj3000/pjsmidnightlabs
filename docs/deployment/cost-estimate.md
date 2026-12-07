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
* CloudWatch alarms: 7 standard alarms ≈ $0.70/month; SNS e-mail is free at this scale.
* Dashboard polling: every open dashboard tab calls 1–3 endpoints per minute ≈ 130k requests/month per tab left open
  24×7 (≈ $0.30 incl. Lambda/DynamoDB reads).

Cost controls: per-account rate limit and daily quota, stage throttling, `ProcessorMaxConcurrency`, log retention,
optional `MessageRetentionDays` TTL. Consider an AWS Budget alert before going live.
