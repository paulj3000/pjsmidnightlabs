# Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `401 unauthorized` from `/v1/report` | Wrong/revoked/expired key, missing `X-API-Key`, whitespace in key | Create a new key; check the env var |
| `422 validation_error` | Field rules (see `error.details`) or unknown top-level field | Send only `agent`, `message`, `data` |
| `413` | Body > 32 KiB | Trim `data`; store large artifacts elsewhere and link |
| `429` | Rate limit / daily quota | Honour `Retry-After`; raise limits per account if appropriate |
| Report accepted but not visible | Processor backlog or failure | Check `queue-backlog` / DLQ alarms, processor logs for the `message_id` |
| Dashboard "Could not load…" | Expired session, CORS origin missing, API down | Sign in again; add origin to `AllowedOrigins`; check `dashboard-errors` |
| Sign-up e-mail not received | Cognito default e-mail limit / spam | Configure SES; use *Resend code* |
| Blank page on deep link | Amplify SPA rewrite missing | Apply `deploy/amplify-rewrites.json` |
| Build fails "Missing VITE_…" | Amplify env vars not set | Set the five variables from stack outputs |

## Inspecting / redriving the DLQ

```bash
aws sqs receive-message --queue-url <EventsDeadLetterQueueUrl> --max-number-of-messages 10 \
  --message-attribute-names All --visibility-timeout 30
```

Messages carry a `failure_reason` attribute when the processor rejected them as permanently invalid. After fixing the
cause, redrive with *SQS console → DLQ → Start DLQ redrive* (or `aws sqs start-message-move-task --source-arn <dlq-arn>`).
Reprocessing is safe: the processor is idempotent by `message_id`.
