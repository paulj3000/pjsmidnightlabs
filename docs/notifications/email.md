# Email notifications (optional, Amazon SES)

Email delivery of notifications is **optional and disabled by default**. Until the platform owner configures an
Amazon SES sending identity, every account shows the status **`not_configured`**, email cannot be turned on, and
nothing is queued or sent. In-app notifications are unaffected.

Nothing in the platform assumes SES production access or a verified identity. The owner performs the steps below in
their own AWS account.

## What users get

* **Account settings** (Notifications → Email notifications): on/off, minimum severity, which types, delivery mode
  (`immediate` or `daily_summary`).
* **Per-project overrides:** turn email off for a project, or give it its own minimum severity or delivery mode.
* **Send test email** (queued, sent by the worker within about a minute).
* **Delivery history** (sent, failed, suppressed, skipped, unknown) kept for `PML_EMAIL_HISTORY_DAYS` (default 30).

Email types (anything else stays in-app only):

| Type | Meaning |
| --- | --- |
| `agent.failed` | An agent reported status `failed` |
| `agent.heartbeat_lost` | A job lease expired before the agent started |
| `host.offline` | A host went offline |
| `job.failed` | A job failed or timed out |
| `job.recovery_required` | A job needs reconciliation |
| `job.awaiting_approval` | A job waits for approval |
| `task.blocked` | A task moved to Blocked |
| `task.ready_for_qa` | A task moved to Ready for QA |
| `defect.critical` | A critical QA defect was logged |
| `github.check_failed` | A GitHub workflow run failed |
| `github.merge_conflict` | A merge conflict (type available; emitted by rules with the `notify` action) |
| `budget.warning` | A budget threshold was exceeded (emitted by the budgets feature) |
| `budget.exhausted` | A budget is exhausted (emitted by the budgets feature) |
| `sync.failed` | An external sync conflict or an external status that could not be applied |
| `rule.failed` | A workflow-rule execution was dead-lettered |

## Recipient

The recipient is **always the account owner's own verified email address**; a client can never supply an address
(any `recipient`/`to`/`email` field is rejected with 422). It is captured server-side each time the owner saves the
email settings:

1. the `email` claim of the signed-in Cognito token when `email_verified` is true, otherwise
2. the address stored on the account when Cognito confirmed the sign-up (PostConfirmation trigger), and only for the
   account's own Cognito user.

If neither exists the save is refused (`recipient_not_verified`). Change of address: verify the new address in
Cognito, sign in again and save the email settings.

## Owner configuration

### 1. Verify a sending identity in SES

In the SES console of the region you will send from, create a **verified identity**: a domain (recommended, with
DKIM; publish the DNS records it shows) or a single email address (click the verification link). Note its ARN, e.g.
`arn:aws:ses:eu-west-1:123456789012:identity/example.com`.

### 2. Sandbox vs production access

New SES accounts are in the **sandbox**: mail can only be sent **to verified addresses**, with low quotas (typically
200 messages per 24 hours, 1 per second). For testing, verify your own address as well. To email any user, request
**production access** in the SES console (Account dashboard → Request production access) and describe the use
(transactional notifications to account owners who opted in). Until it is granted, sends to unverified recipients fail
with `MessageRejected` and appear as `failed` in the delivery history; nothing else breaks.

### 3. Environment variables

Set them as **Amplify build environment variables** (*Amplify console → Hosting → Environment variables*) and
redeploy; `amplify/pml/settings.ts` validates them and the backend sets them on the Lambdas. The sender, identity,
base URL and limits are set on **every** platform function (any function that creates a notification plans its
email); `PML_EMAIL_REGION` and `PML_EMAIL_CONFIGURATION_SET` only on the email worker:

| Variable | Required | Meaning |
| --- | --- | --- |
| `PML_EMAIL_SENDER` | yes | From address, `notifications@example.com` or `PJS Midnight Labs <notifications@example.com>`; must belong to the verified identity. |
| `PML_EMAIL_IDENTITY_ARN` | yes | ARN of the verified SES identity (used as `FromEmailAddressIdentityArn` and to scope IAM). |
| `PML_EMAIL_REGION` | no | SES region if it differs from the Lambda's region. |
| `PML_EMAIL_CONFIGURATION_SET` | no | SES configuration set (bounce/complaint event publishing). |
| `PML_APP_BASE_URL` | no | e.g. `https://app.example.com`; in-app links in emails become absolute links. Without it emails carry no links. |
| `PML_EMAIL_HOURLY_LIMIT` | no | Emails per account per hour (default 20). |
| `PML_EMAIL_DAILY_LIMIT` | no | Emails per account per day (default 100). |
| `PML_EMAIL_HISTORY_DAYS` | no | Delivery history retention in days (default 30). |

If `PML_EMAIL_SENDER` or `PML_EMAIL_IDENTITY_ARN` is missing or malformed, email stays `not_configured`. Both are
configuration, not secrets; no SES credentials are stored anywhere (the Lambda role is used).

### 4. Schedules and IAM

Created by `amplify/pml/resources.ts` **only when** `PML_EMAIL_SENDER` and `PML_EMAIL_IDENTITY_ARN` are set (no
worker, schedule or SES permission otherwise; the worker would also no-op):

* Email worker Lambda, handler `notifications.email_worker.handler`:
  * EventBridge rule **every minute**, input `{}`: sends queued immediate emails.
  * EventBridge rule **once a day** at 07:00 UTC, input `{"mode": "daily_summary"}`: sends the summaries of
    previous days.
* IAM for the email worker only: `ses:SendEmail` on **the configured identity ARN** (and the configuration set ARN if
  one is used); DynamoDB read/write on the platform table and its `gsi1` index. No other function needs SES access:
  notifications only write a queue entry.

## How delivery works

1. A notification is created (`notifications.store.notify`). If SES is configured, the account enabled email and the
   type/severity/project preferences match, an email queue entry (`EMAILQ#`) is written **in the same DynamoDB
   transaction** as the notification (or a daily-summary entry for `daily_summary`). Without SES nothing is read or
   written beyond the in-app notification.
2. The worker claims each due entry with a conditional write (lease 5 minutes), re-checks the current settings, then
   applies **duplicate suppression** (same type and dedupe key/title within 6 hours) and the **rate limits**
   (atomic hourly and daily counters). Suppressed emails are recorded in the history, not retried.
3. It marks the entry `send_started_at`, calls SES, records the result and deletes the entry. Transient SES errors
   (throttling, service errors) are retried up to 3 times with backoff; permanent ones (e.g. `MessageRejected`) are
   recorded as `failed`.
4. **At most once per queued email:** if the worker dies after `send_started_at`, the next run records the delivery
   as `unknown` instead of sending again (a missed email is preferred over a duplicate).

Messages are plain text. Logs and history never contain the full recipient address (history stores a masked form)
or SES error messages (only the error code).

## Costs

SES charges per message sent (at the time of writing USD 0.10 per 1,000 emails, plus data transfer; check current
SES pricing for your region). With the default limits one account sends at most 100 emails per day. The worker runs
every minute (about 43,200 short Lambda invocations per month, mostly empty queries) and once a day; DynamoDB costs
are a few small items per email (queue entry, history entry, counters). Choosing `daily_summary` sends one email per
day per account.

## Routes

| Route | Purpose |
| --- | --- |
| `GET /v1/notifications/email` | Status (`not_configured`, `disabled`, `recipient_missing`, `enabled`), settings, overrides, limits |
| `PUT /v1/notifications/email` | `{enabled, min_severity, types, mode, expected_version}`; audited |
| `PUT /v1/notifications/email/projects/{projectId}` | `{enabled, min_severity?, mode?}`; foreign project → 404; audited |
| `DELETE /v1/notifications/email/projects/{projectId}` | Remove the override; audited |
| `GET /v1/notifications/email/deliveries` | Delivery history (newest first, cursor) |
| `POST /v1/notifications/email/test` | Queue a test email (requires status `enabled`); audited |

Storage (partition `ACCT#<account_id>#NTF`): `EMAILCFG`, `EMAILQ#<ulid>`, `EMAILSUMITEM#<day>#<ulid>`,
`EMAILSUMDAY#<day>`, `EMAILKEY#<hash>`, `EMAILRATE#H|D#<period>`, `EMAILLOG#<ulid>` (all with TTL).

## Not verified

The SES integration is tested against moto (an SES emulator, identity verified in tests only). Sending through a real
SES account, sandbox behaviour and production access have not been exercised by the automated tests.
