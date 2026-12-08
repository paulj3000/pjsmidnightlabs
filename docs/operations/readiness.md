# Production readiness page (v0.5.1)

`GET /v1/readiness` (signed-in user, account-level) and the **Readiness** page (`/readiness`, linked from the
Infrastructure section navigation) show whether this deployment and your account are ready for production use.

## Statuses

| Status | Meaning |
|---|---|
| `healthy` | Set up **and observed working** (a heartbeat, a successful read, passing QA results). |
| `configured` | Set up, but nothing has been observed working yet. Never shown as healthy. |
| `not_configured` | Not set up. Often a deliberate safe default (remote execution off, no email). |
| `unverified` | Could not be checked (no data yet, no permission, optional module not installed). Treat as unknown. |
| `degraded` | Set up, but something observed needs attention. |
| `failed` | Set up but observed broken. |
| `unsupported` | This deployment cannot provide the capability. |

`attention_required` counts `degraded` + `failed` components. Each check is isolated: if one check throws, that
component reads `unverified` with a generic detail (the error is logged, never returned).

## Components

| id | How it is evaluated |
|---|---|
| `application` | Required configuration present (report queue, sign-in, platform table) → `healthy`, because this request was authenticated and your account record was read; missing configuration → `failed`. |
| `github_app` | App credentials not stored → `not_configured`; stored but unusable → `failed`; set up → `configured` (no installation yet, or N installations); suspended/removed installations → `degraded`. Never `healthy` (no live GitHub call is made). |
| `trello` | No connection → `not_configured`; any connection with an error → `degraded`; a successful sync recorded → `healthy`; otherwise `configured`. |
| `orchestrator_api` | A host heartbeat within the account's `offline_after_seconds` → `healthy`; only older heartbeats → `degraded`; no host contact ever → `unverified`. |
| `email` | Uses `notifications.email.readiness(account_id)` when the email module provides it (`healthy` only with `observed: true`), else `owner_config()["configured"]` (the v0.5.1 SES settings), else `is_configured()`, else the presence of generic sender variables → `configured`; none → `not_configured`. |
| `hosts` | Count and online count (`online`/`busy`). All online → `healthy`; some → `degraded`; registered but never seen → `unverified`; none → `not_configured`. |
| `providers` | From host facts: available and `authenticated: true` on an online host → `healthy`; available only → `configured`; none → `degraded`; no hosts → `unverified`. |
| `budgets` | Uses `execution.budgets.get_account_settings` when installed: a daily/monthly limit → `configured` (with the note that only provider-reported costs are hard limits); none → `not_configured`; module absent → `unverified`. |
| `remote_execution` | Off → `not_configured` (safe default); on → `configured` (with approval/dispatch state); emergency stop → `degraded`. |
| `rules` | No rules → `not_configured`; failed or stuck (pending/running > 15 min) executions in the last 24 h → `degraded`; executions without failures → `healthy`; rules but no recent executions → `unverified`. |
| `queues` | `ApproximateNumberOfMessages` of each dead-letter queue whose URL is configured (`DLQ_URL`, `GITHUB_DLQ_URL`, `QA_DLQ_URL`, `INTEGRATION_DLQ_URL`): any message → `degraded` (names the queue by purpose, no counts); all empty → `healthy`; not readable / not configured → `unverified`. |
| `owner_qa` | QA cases tagged `owner-qa` in your active projects (max 50 projects): none → `not_configured` (import [the owner QA plans](../orchestrator/owner-qa-plans.md); the component links the current release's checklist, [v0.7](../qa/v0.7-owner-qa.md)); any `failed`/`blocked` → `failed`; any not yet passed → `unverified`; all passed → `healthy`. |

## Safety

* Tenant-scoped: every read uses the signed-in account; platform-wide facts (configuration, dead-letter queues) are
  reported qualitatively.
* Details never contain secrets, ARNs, AWS account ids, queue URLs, internal host names or e-mail addresses.
* Documentation links are in-app paths (`/docs/…`); the page renders anything else as plain text without a link.

## Infrastructure (amplify/pml/resources.ts, v0.5.1)

* Route `GET /v1/readiness` on the dashboard Lambda (HTTP API, Cognito JWT authorizer, `DASHBOARD_ROUTES_V51`).
* Dashboard Lambda environment: `DLQ_URL`, `GITHUB_DLQ_URL`, `QA_DLQ_URL`, `INTEGRATION_DLQ_URL` (the four
  dead-letter queues) and `QUEUE_URL` (the report queue URL, which the `application` check requires; the dashboard
  has no permission on that queue).
* IAM for the dashboard Lambda: one statement `sqs:GetQueueAttributes` on exactly those four dead-letter queue ARNs
  (no receive, delete or purge; nothing on any other queue). The other checks use tables and the GitHub App secret the
  dashboard Lambda can already read. Covered by `amplify/pml/resources.test.ts`.
* Email: when the owner configures SES, `PML_EMAIL_SENDER` / `PML_EMAIL_IDENTITY_ARN` are set on every function
  (see [email notifications](../notifications/email.md)). The `email` check uses
  `notifications.email.owner_config()["configured"]` (sender and identity set and valid) and reads `configured`;
  without them it reads `not_configured`. It is never `healthy` without an observed delivery. (Fixed in v0.5.1 after
  the first review; `test_email_reports_configured_when_ses_owner_config_is_set` fails against the earlier check
  and passes with the fix.)

## v0.5.2: infrastructure section (platform operators only)

Members of the Cognito group `platform-operators` ([how to add a user](../deployment/amplify.md#platform-operators))
get an extra `infrastructure` object in `GET /v1/readiness` and an **Infrastructure** section on the page. Everyone
else gets no `infrastructure` key at all. The `cognito:groups` claim comes from the verified access token; a member
must sign in again after being added.

| Component | How it is evaluated |
| --- | --- |
| `infra_capacity` | Reads `backend/readiness/infra_capacity.json`, the **synthesized** capacity report shipped with the Lambda (generated by `npm run infra:capacity -- --write`; production scenario). Any stack or API at or above the high threshold, or under a baseline exception → `degraded`; otherwise `configured`. Never `healthy`, because the numbers are not measured from AWS. Missing or unreadable report → `unverified`. Rows: per stack resources / limit / percent / status; per API routes, integrations, authorizers, route limit (adjustable or not) / status; thresholds; warnings. |
| `ai_infrastructure` | From `PML_AI_ENABLED` / `PML_AI_BEDROCK_ENABLED` as seen by the dashboard function: enabled → `configured` (no provider, nothing billed); disabled → `not_configured`; not visible to this function → `unverified`. The AI stack's own settings are reported by `GET /v1/ai/status` on the AI API. In v0.5.2 the dashboard function does not receive these variables (the `pml` stack does not reference the `ai` stack), so this component reads `unverified`. |
| `deployment` | Always `unverified`: the service does not read deployed resource counts from AWS. Deployed counts are confirmed by the owner ([QA-V052-02](../qa/v0.5.2-owner-qa.md)). |
| queues | The existing dead-letter queue check, repeated in the section. |

The section is labelled *Synthesized estimate — not measured from AWS*. Names are filtered: anything that looks like
an ARN, an AWS URL or a 12-digit account id is dropped, and no queue URL, secret name or account id is ever returned,
even to operators. A failure while building the section never fails the page (the section becomes `null`).

At v0.5.2 an operator should see `pml` (461 of 500 resources) and the core HTTP API (271 of 300 routes) flagged as
baseline exceptions, so `infra_capacity` reads `degraded` — that is expected and documented in
[ADR-0034](../architecture/adr/0034-capacity-management.md).
