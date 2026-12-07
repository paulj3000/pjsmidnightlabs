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
| Amplify Backend phase fails (access denied) | Service role lacks `AmplifyBackendDeployFullAccess` | Add the policy to the app's service role ([amplify.md](../deployment/amplify.md)) |
| Backend phase fails on a `PML_*` value | Invalid optional environment variable | Fix or remove it; the error names the variable |
| Frontend build: "amplify_outputs.json was not generated" | Backend phase did not run or failed | Check the Backend section of the build log first |

## Inspecting / redriving the DLQ

```bash
aws sqs receive-message --queue-url <EventsDeadLetterQueueUrl> --max-number-of-messages 10 \
  --message-attribute-names All --visibility-timeout 30
```

Messages carry a `failure_reason` attribute when the processor rejected them as permanently invalid. After fixing the
cause, redrive with *SQS console → DLQ → Start DLQ redrive* (or `aws sqs start-message-move-task --source-arn <dlq-arn>`).
Reprocessing is safe: the processor is idempotent by `message_id`.

## v0.2: GitHub, agents and correlation

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| GitHub page: "GitHub App not configured" (`GET /v1/github` → `configured: false`, `setup_hint`) | One of `app_id`, `app_slug`, `client_id`, `client_secret`, `private_key` missing in the App secret, or the secret could not be read | Complete [github-app-setup.md](../github/github-app-setup.md); wait up to 5 min (secret cache) |
| "Webhooks are not configured" notice (`webhooks_enabled: false`) | `webhook_secret` missing or < 16 chars | Restore a random `webhook_secret` and set the same value in the App |
| `503 github_not_configured` on GitHub routes | As above | As above |
| `configured: false` with a `setup_hint` saying the credentials are "not usable (private_key)"; log `GitHub App private_key is not usable` | `private_key` is not a parseable RSA ≥ 2048-bit PKCS#1/unencrypted PKCS#8 PEM (the JWT cannot be signed) | Re-store the `.pem` exactly as downloaded (`jq --rawfile`); takes effect within 5 minutes |
| Callback: `403 invalid_state` | Link older than 30 min, tampered, started while signed in as a different account, or `state_secret`/`webhook_secret` rotated meanwhile | Start *Connect GitHub* again from the same account |
| Callback: "GitHub did not return an authorization…" | *Request user authorization (OAuth) during installation* disabled, or callback URL not registered for this origin | Enable it; add `<origin>/github/callback` to the App's callback URLs |
| Callback: `403 github_oauth_failed` | Code already used/expired, wrong `client_id`/`client_secret` | Start again; re-check the secret |
| Callback: `403 installation_not_accessible` / "No installation of the GitHub App was found…" | The GitHub user cannot access that installation, or `app_id`/`app_slug` in the secret do not match the App | Use a GitHub user with access; fix the secret |
| Callback: "already connected to another account" (`409 installation_claimed`) | Installation is owned by another Midnight Labs account | That account must *Disconnect* it first |
| Callback: "needs approval by an organization owner" (`setup_action=request`) | Org requires owner approval for App installs | Owner approves on GitHub; then *Connect GitHub* again |
| Repository `sync_status: rate_limited` | GitHub rate limit; job re-queued with delay | Wait (up to 15 min per attempt); after 8 attempts the job is dead-lettered. Track fewer repositories or raise `PML_GITHUB_RECONCILE_HOURS` |
| Repository `sync_status: error` (`GitHub error <status>`) | GitHub 4xx/5xx; retried up to 5 times, then DLQ | Check `github-processor` logs; *Refresh* later |
| *Refresh*: `429 sync_cooldown` | Refresh requested < 60 s ago | Wait for `Retry-After` |
| `503 github_rate_limited` on a dashboard GitHub action | App installation rate limit hit by an interactive call | Wait for `Retry-After` |
| `502 github_error` | GitHub returned an error to an interactive call | Retry later; check GitHub status |
| Repository shows `revoked` | App uninstalled, repository removed from installation, deleted on GitHub, or 404 during sync | Re-grant access on GitHub, *Refresh* the installation, track again |
| GitHub changes not appearing (webhooks not arriving) | Deliveries failing at the webhook: `401` (secret mismatch, see `github-webhook-signature-failures`), `503` (not configured / queue), wrong webhook URL, or events not subscribed | App → *Advanced* → *Recent Deliveries* shows the response code; fix and *Redeliver*. Reconciliation (every `PML_GITHUB_RECONCILE_HOURS`) repairs state meanwhile |
| Deliveries return `202` but nothing changes | Delivery `ignored`: installation not connected, repository not tracked, or repository belongs to another installation | Check `github message processed` `outcome` for the `delivery_id`; connect/track |
| `github-dlq-not-empty` | Permanent failure (`failure_reason`) or 5 transient failures | See [webhooks.md](../github/webhooks.md#inspecting-and-redriving-the-github-dlq) |
| Agent shows **Offline** but its last report said `working` | Status shown is effective status: connectivity (time since last heartbeat or report) wins once it passes `heartbeat_offline_minutes` (default 15; `late` after `heartbeat_warning_minutes`, default 5). Warning `heartbeat_lost` | Have the agent send `"event": "heartbeat"` more often than the warning threshold, or raise the thresholds in account preferences / project settings |
| Correlation `not_reported` | Agent did not send that `git.*` field (`repository`, `branch`, `commit_sha`, `pull_request`, `issue`) | Report the identifiers; names are never used to guess |
| Correlation `not_connected` | `git.repository` (`owner/name`) is not a tracked, active repository in this account | Track the repository; check spelling |
| Correlation `not_found` | Identifier not in synchronized data: not pushed yet, sync pending, outside the sync window (e.g. only recent commits) or expired by `PML_GITHUB_DATA_RETENTION_DAYS` | Push; *Refresh*; wait for the next webhook |
