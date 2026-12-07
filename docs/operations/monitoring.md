# Monitoring

All alarms publish to the `AlarmTopicArn` SNS topic (e-mail subscription if `AlarmEmail` is set).

| Alarm (`pjsmidnightlabs-<env>-…`) | Condition | Meaning / first action |
| --- | --- | --- |
| `dlq-not-empty` | DLQ visible messages > 0 | Permanently failed or repeatedly failing events. Inspect DLQ (see troubleshooting) |
| `queue-backlog` | Oldest message age > 300 s | Processor failing/throttled; check processor errors & concurrency |
| `processor-errors` | Lambda errors > 0 | Unhandled exception in processor (record-level failures are not Lambda errors) |
| `ingestion-errors` | Lambda errors > 0 | Bug or dependency failure in `/v1/report` |
| `dashboard-errors` | Lambda errors > 0 | Dashboard API failures |
| `processor-throttles` | Throttles > 0 | Raise `ProcessorMaxConcurrency` or account concurrency |
| `api-5xx` | > 5 5xx in 5 min | API Gateway/Lambda failures |
| `github-dlq-not-empty` | GitHub DLQ visible messages > 0 | Deliveries/sync jobs dead-lettered; check `failure_reason` ([webhooks.md](../github/webhooks.md#inspecting-and-redriving-the-github-dlq)) |
| `github-queue-backlog` | Oldest GitHub job > 1,800 s (2 periods) | Processor failing or GitHub rate limits delaying syncs |
| `github-webhook-errors` | Lambda errors > 0 | Unhandled exception in `/v1/github/webhook` (rejected signatures are not errors) |
| `github-processor-errors` | Lambda errors > 0 | Unhandled exception in the GitHub processor (record-level failures are not Lambda errors) |
| `github-reconcile-errors` | Lambda errors > 0 in 1 h | Scheduled reconciliation failed (EventBridge retries twice) |
| `github-webhook-signature-failures` | > 10 invalid signatures in 5 min | Webhook secret mismatch (after rotation?) or forged requests |

## Logs
Log groups `/aws/lambda/pjsmidnightlabs-<env>-{ingestion,processor,dashboard,post-confirmation}` and the API access log
group, retention `LogRetentionDays`. Logs are JSON with `level`, `message`, `request_id`, `account_id`, `message_id`,
`key_id` where relevant — never raw keys, tokens or headers.

Useful Logs Insights queries:

```
fields @timestamp, level, message, account_id, message_id | filter level = "ERROR" | sort @timestamp desc | limit 50
fields @timestamp, status, routeKey, responseLatency | filter status >= 400 | stats count() by status, routeKey
```

### v0.2 log groups

| Function | Prod log group | Logs |
| --- | --- | --- |
| GitHub webhook | `/aws/lambda/pjsmidnightlabs-prod-github-webhook` | `webhook accepted` / `webhook ignored` (`github_event`, `delivery_id`, `installation_id`, `bytes`), `webhook signature invalid` |
| GitHub processor | `/aws/lambda/pjsmidnightlabs-prod-github-processor` | `github message processed` (`kind`, `github_event`, `delivery_id`, `outcome`), `github message dead-lettered` (`reason`), `github message will be retried` (`error`) |
| GitHub reconcile | `/aws/lambda/pjsmidnightlabs-prod-github-reconcile` | `reconciliation queued` (`accounts`, `repositories`) |

Non-production log groups have generated names. All use the same retention (`PML_LOG_RETENTION_DAYS`, default 30).
None of them contain GitHub tokens, secrets, webhook headers or payloads.

```
fields @timestamp, kind, github_event, outcome | filter message = "github message processed" | stats count() by kind, outcome
fields @timestamp, sqs_message_id, reason, error | filter message like /dead-lettered|will be retried/ | sort @timestamp desc
fields @timestamp, delivery_id, github_event | filter message = "webhook signature invalid" or message = "webhook ignored"
```

Custom metric: `PjsMidnightLabs / GitHubWebhookSignatureFailures-<env>` (metric filter on the webhook log group).

### v0.2 data retention

| Data | Retention |
| --- | --- |
| Activity events | `PML_ACTIVITY_RETENTION_DAYS` (default 365 days, DynamoDB TTL) |
| Audit events | `PML_AUDIT_RETENTION_DAYS` (default 730 days) |
| GitHub commits, workflow runs, check runs/suites | `PML_GITHUB_DATA_RETENTION_DAYS` (default 180 days) |
| Webhook delivery dedupe records | 7 days |
| GitHub queue / DLQ messages | 4 / 14 days |

## Metrics to watch
SQS `NumberOfMessagesSent` vs `NumberOfMessagesDeleted`, Lambda duration p95, DynamoDB `ThrottledRequests`, usage per
account (`USAGE#` items, shown on the Settings page).

GitHub: GitHub queue `ApproximateAgeOfOldestMessage`, repositories with `sync_status` `error`/`rate_limited` (GitHub
page), and the processor `outcome` mix (many `ignored:repository not tracked` is normal; many `rate_limited` is not).
