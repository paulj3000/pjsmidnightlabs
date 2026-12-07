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

## Logs
Log groups `/aws/lambda/pjsmidnightlabs-<env>-{ingestion,processor,dashboard,post-confirmation}` and the API access log
group, retention `LogRetentionDays`. Logs are JSON with `level`, `message`, `request_id`, `account_id`, `message_id`,
`key_id` where relevant — never raw keys, tokens or headers.

Useful Logs Insights queries:

```
fields @timestamp, level, message, account_id, message_id | filter level = "ERROR" | sort @timestamp desc | limit 50
fields @timestamp, status, routeKey, responseLatency | filter status >= 400 | stats count() by status, routeKey
```

## Metrics to watch
SQS `NumberOfMessagesSent` vs `NumberOfMessagesDeleted`, Lambda duration p95, DynamoDB `ThrottledRequests`, usage per
account (`USAGE#` items, shown on the Settings page).
