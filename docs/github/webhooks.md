# GitHub webhook pipeline

Webhooks are the incremental sync; API syncs (initial, manual refresh, scheduled reconciliation) fill gaps. Both
write through the same order-tolerant store (`backend/github/store.py`).

```
GitHub ──POST──▶ API Gateway  /v1/github/webhook  (no authorizer)
                     │
                     ▼
             github-webhook Lambda ── verify HMAC, filter, compact ──▶ SQS  pjsmidnightlabs-github-events
                                                                         ▲      │ (5 receives)
 dashboard (track / refresh / untrack / disconnect) ── sync / purge ─────┤      ▼
 github-reconcile Lambda (every githubReconcileHours) ── sync ───────────┘   SQS  …-github-events-dlq
                                                                                ▲
             github-processor Lambda ◀── batches of 5 ── queue ── permanent ─────┘
                     │
                     ▼
             DynamoDB pml-platform (account-scoped items, activity events)
```

Queue names are the production names; other environments get generated names (stack outputs `GitHubQueueUrl`,
`GitHubDeadLetterQueueUrl`).

## 1. API route

`POST /v1/github/webhook` on the shared HTTP API, `HttpNoneAuthorizer` (GitHub cannot send Cognito tokens). The
stage throttle (`PML_API_THROTTLE_RATE_LIMIT` / `_BURST_LIMIT`) applies. The access log format contains no headers,
query strings or bodies.

## 2. Webhook Lambda (`github.webhook.handler`)

256 MB, 10 s timeout. Permissions: read the GitHub App secret, `sqs:SendMessage` on the GitHub queue. It never calls
GitHub and never writes DynamoDB.

Order of checks:

| Step | Rule | Response on failure |
| --- | --- | --- |
| Configuration | `webhook_secret` present and ≥ 16 chars | `503` |
| Body size | Raw body ≤ `MAX_WEBHOOK_BYTES` (default 5 MiB; base64 bodies are decoded first, oversize rejected before decoding) | `413 payload_too_large` |
| Signature | `X-Hub-Signature-256` must be `sha256=` + HMAC-SHA-256 of the **raw bytes** with `webhook_secret`, compared with `hmac.compare_digest` (constant time), before anything is parsed | `401 invalid_signature` + log `webhook signature invalid` |
| Headers | `X-GitHub-Event` `^[a-z_]{1,64}$`, `X-GitHub-Delivery` `^[0-9a-fA-F-]{8,64}$` | `400 invalid_headers` |
| `ping` | — | `200 {"status": "pong"}` |
| Allow-list | `push`, `pull_request`, `pull_request_review`, `issues`, `issue_comment`, `workflow_run`, `check_run`, `check_suite`, `release`, `create`, `delete`, `installation`, `installation_repositories`, `repository` | other events: `202 {"status": "ignored"}` |
| JSON | Body must be a JSON object | `400 invalid_json` |

Accepted deliveries are **compacted** before queueing: `_links`, `enterprise`, `organization`, `head_repository`,
`performed_via_github_app`, `reactions`, `body_html`, `body_text`, `avatar_url`, `gravatar_id`, `node_id` and every
`*_url` except `html_url` are dropped; strings are cut to 2,000 characters; lists to 50 items (`commits` to 20); depth
to 8. If the compacted message is still larger than 240 KiB it is replaced by a `resync` message for the repository.
Response: `202 {"status": "accepted"}`. SQS/AWS failures return `503` (GitHub shows the delivery as failed).

Logs contain only `github_event`, `delivery_id`, `installation_id` and byte count — never headers, signatures,
secrets or payload content.

## 3. GitHub queue

| Setting | Value |
| --- | --- |
| Visibility timeout | 720 s (6 × processor timeout) |
| Retention | 4 days (DLQ: 14 days) |
| Long polling | 20 s |
| Encryption / transport | SQS-managed SSE, TLS enforced |
| Redrive | To the GitHub DLQ after `maxReceiveCount` 5 |

Separate from the agent-report queue so GitHub bursts never delay agent reports.

Message kinds (all produced by the platform; browsers cannot enqueue directly):

| `kind` | Producer | Fields |
| --- | --- | --- |
| `webhook` | webhook Lambda | `event`, `delivery_id`, `installation_id`, `payload` (compacted) |
| `resync` | webhook Lambda (oversized delivery) | `event`, `delivery_id`, `installation_id`, `repo_id` |
| `sync` | dashboard (track → `initial`, refresh → `manual`), reconciliation (`reconcile`), resync (`oversized_webhook`), rate-limit re-queue | `account_id`, `repo_id`, `reason`, optional `attempt` |
| `purge` | untrack, disconnect, revocation, uninstall, purge continuation | `account_id`, `repo_id` |

## 4. Processor Lambda (`github.processor.handler`)

512 MB, 120 s timeout, batch size 5, batching window 2 s, partial batch responses, max concurrency
`PML_GITHUB_PROCESSOR_MAX_CONCURRENCY` (default 2). Permissions: platform table Get/Put/Update/Delete/Query/BatchWrite,
read the App secret, send to the GitHub queue and DLQ.

### Attribution (tenant isolation)

A `webhook` is applied only if all of these hold, otherwise it is acknowledged as `ignored:<reason>` and nothing is
stored:

1. `installation.id` has an ownership record `GHINST#<id>` (written only by the OAuth-verified connect flow).
2. For repository events: the repository exists in **that** account, belongs to the **same** installation, is tracked
   and not revoked.

`installation` / `installation_repositories` events update the owning account's installation and repository list.

### Idempotency and ordering

* **Delivery dedupe** — before applying, the processor checks `GHDELIVERY#<delivery_id>`; after applying (including
  ignored outcomes) it writes that record (TTL 7 days). A redelivery with the same `X-GitHub-Delivery` is skipped as
  `duplicate`.
* **Version guards** — SQS standard queues do not preserve order. Entity upserts are conditional on a `version`
  (GitHub `updated_at`; workflow runs `updated_at#run_attempt`; check runs `status-rank#completed_at`), so an older
  delivery never overwrites newer state (outcomes `pull_request_stale`, `workflow_run_stale`).
* **Activity dedupe** — activity events carry a dedupe key derived from the delivery id, written in the same
  transaction as the event.

The dedupe check and the record write are not one atomic step: two copies processed concurrently may both be applied.
The version guards and activity dedupe keep that harmless.

### Syncs, rate limits and retries

* `sync` reads a bounded slice of the repository (e.g. 100 branches, 30 default-branch commits, 50 PRs with details
  for 20 open ones, 50 issues, 30 runs, 20 releases, 30 tags). Every call is a `GET`.
* GitHub `403`/`429` with `Retry-After` or `x-ratelimit-remaining: 0` → the repository shows `rate_limited` and the
  job is re-queued with a delay of `min(900 s, Retry-After or reset time)`; after 8 attempts it is dead-lettered.
* Manual refresh has a 60 s per-repository cooldown (`429 sync_cooldown`). Dashboard routes that hit a GitHub limit
  return `503 github_rate_limited` with `Retry-After`.
* Installation tokens are minted with an RS256 App JWT (9-minute lifetime) and cached in memory until 5 minutes before
  expiry; a `401` clears the cached token and retries once.

| Failure | Handling |
| --- | --- |
| Not JSON, not an object, missing delivery id, invalid `account_id`/`repo_id`, unknown kind, App not configured, rate limited > 8 times | **Permanent**: sent to the DLQ immediately with a `failure_reason` message attribute |
| GitHub 5xx / network, other GitHub errors, DynamoDB/SQS errors, unexpected exceptions | **Transient**: reported as a batch item failure, retried after the visibility timeout; after 5 receives SQS moves it to the DLQ (no `failure_reason`) |
| Repository no longer tracked / installation inactive | `skipped:…` (acknowledged) |
| Repository returns 404 during sync | Repository revoked and purged; acknowledged |

`purge` deletes at most 5,000 items per job and queues a continuation; it does nothing if the repository was tracked
again in the meantime.

## 5. Reconciliation (`github.reconcile.handler`)

EventBridge `rate(PML_GITHUB_RECONCILE_HOURS hours)` (default 6, range 1–24), 2 retry attempts, 60 s timeout. It lists
owned installations from the sparse `gsi1` index and queues a `sync` (`reason: reconcile`) for every tracked,
non-revoked repository, spread with SQS delays of `(n × 7 s) mod 900 s`. Permissions: platform table `Query`, send to
the GitHub queue. This repairs missed or failed deliveries; it does not detect uninstalls by itself (the next sync's
404 does).

## Failure modes

| Situation | Effect | Recovery |
| --- | --- | --- |
| Secret mismatch / rotation window | `401` to GitHub, signature-failure metric rises | Fix secret; redeliver from GitHub *Recent Deliveries*; reconciliation catches up |
| `webhook_secret` missing or Secrets Manager read failed | `503` to GitHub (failed read cached 5 min) | Fix secret; redeliver |
| Queue send fails | `503` to GitHub | Redeliver; reconciliation |
| Delivery for unconnected installation / untracked repo | `ignored`, nothing stored | Connect/track; initial sync loads current state |
| Oversized delivery | Replaced by a repository resync | None needed |
| Processor bug or persistent AWS error | Retries, then DLQ; `github-dlq-not-empty` alarm | Fix, then redrive |
| Rate limit exhausted | Jobs delayed (queue age grows); `github-queue-backlog` alarm after 30 min | Wait; reduce tracked repositories or raise reconcile interval |

GitHub itself does not retry failed deliveries automatically; use *Redeliver* in the App's *Advanced* tab, or rely on
the next reconciliation.

## Inspecting and redriving the GitHub DLQ

```bash
aws sqs receive-message --queue-url <GitHubDeadLetterQueueUrl> --max-number-of-messages 10 \
  --message-attribute-names All --visibility-timeout 30
```

* With `failure_reason`: rejected as permanent. Redriving an invalid message only dead-letters it again — fix the
  cause first (e.g. configure the App for `GitHub App not configured`, wait out rate limits) or delete it.
* Without `failure_reason`: failed 5 times transiently. Check `github-processor` logs (`sqs_message_id`) and fix.

Redrive: *SQS console → GitHub DLQ → Start DLQ redrive*, or

```bash
aws sqs start-message-move-task --source-arn <github-dlq-arn>
```

Reprocessing is safe: webhooks are deduplicated by delivery id and version-guarded; syncs and purges are idempotent.
Messages expire from the DLQ after 14 days; any data they carried is restored by the next reconciliation.

## Metrics and alarms

| Alarm (`pjsmidnightlabs-<env>-…`) | Condition |
| --- | --- |
| `github-dlq-not-empty` | GitHub DLQ visible messages > 0 (5 min, max) |
| `github-queue-backlog` | Oldest GitHub job > 1,800 s for 2 × 5 min |
| `github-webhook-errors` | Webhook Lambda errors > 0 (5 min) |
| `github-processor-errors` | Processor Lambda errors > 0 (5 min) |
| `github-reconcile-errors` | Reconcile Lambda errors > 0 (1 h) |
| `github-webhook-signature-failures` | Metric `PjsMidnightLabs/GitHubWebhookSignatureFailures-<env>` (metric filter on `message = "webhook signature invalid"` in the webhook log group) sum > 10 in 5 min |

See [monitoring.md](../operations/monitoring.md) and [troubleshooting.md](../operations/troubleshooting.md).
