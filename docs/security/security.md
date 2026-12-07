# Security model

## Identities
* **Website users** — Cognito (email verification, 12+ char passwords with complexity, user-existence errors hidden,
  token revocation). The SPA keeps tokens via Amplify Auth (browser storage); access tokens are short-lived and
  refreshed silently. Logout signs out (and revokes the refresh token).
* **Reporting clients** — API keys (`pml_live_<id>_<secret>`, ~256-bit secret). Stored only as SHA-256 / HMAC-SHA-256
  (`API_KEY_PEPPER`, optional) hashes; shown once; revocable instantly; optional expiry; ingestion-only.

## Tenant isolation
See [ADR-0007](../architecture/adr/0007-multi-tenant-isolation.md). Account ids are never accepted from clients; every
query is keyed by the authenticated account; cursors carry no partition keys; foreign API keys return 404.

## Secret handling rules (enforced)
| Rule | How |
| --- | --- |
| No plaintext keys in DynamoDB/SQS/S3/logs | Only hashes stored; SQS envelope carries `api_key_id` only; logger `redact()` scrubs `pml_live_…`, JWT-shaped strings and sensitive keys |
| No raw keys/JWTs/full headers in logs | Handlers never log headers; API access log format excludes headers; tests assert keys absent from logs |
| No secrets in frontend config | The site gets only public IDs/URLs from `amplify_outputs.json` (operator values stay in CloudFormation outputs); `check-env.mjs` rejects secret-looking `VITE_*` names |
| No key in browser storage | The full key exists only in component state until the dialog closes |

## Input handling
Strict schema (unknown fields rejected), size (32 KiB) and depth (10) limits, NaN/Infinity rejected, agent names
NFC-normalised and control characters rejected. All user content is rendered as React text; no `innerHTML` /
`dangerouslySetInnerHTML` (ESLint-enforced); Playwright test injects `<script>`/`<img onerror>` payloads and asserts
they do not execute. Hosting headers (`customHttp.yml`): `X-Frame-Options: DENY` blocks framing; the CSP (no inline
scripts) ships report-only until the owner enforces it (docs/deployment/verification-v0.5.1.md §3).

## Infrastructure
Least-privilege IAM per function (no `Scan`, no wildcard tables), SQS/DynamoDB encryption at rest, TLS-only queue
policy, private S3 (legacy bucket untouched), CORS restricted to configured origins, stage throttling + per-account
rate limits/quotas, deletion protection/PITR in prod, alarms on errors and DLQ.

## v0.2: GitHub integration, projects and activity

### GitHub App, least privilege, no PATs
* GitHub access is only through a GitHub App ([setup](../github/github-app-setup.md)). Personal access tokens are
  never requested, accepted or stored.
* The App requests **read-only** repository permissions (Metadata, Contents, Pull requests, Issues, Checks, Actions)
  and no organization/account permissions. Every API call the platform makes is a `GET`, except the two
  authentication calls (`POST /app/installations/{id}/access_tokens`, `POST /login/oauth/access_token`).
* Users choose which repositories the App can read on GitHub, then which of those to track (default limit 100 per
  account, `PML_MAX_REPOSITORIES_PER_ACCOUNT`).

### Credentials
| Credential | Handling |
| --- | --- |
| App private key, client secret, webhook secret, state secret | Only in Secrets Manager (`pjsmidnightlabs/prod/github-app` in prod); read at runtime by the dashboard, webhook and processor Lambdas; cached in memory ≤ 5 min; never logged, never returned by the API, never in `amplify_outputs.json` |
| App JWT | RS256, 9-minute lifetime, signed in-process (PKCS#1 v1.5 with RSA blinding and a verify-after-sign fault check); keys < 2048 bits rejected |
| Installation tokens | Short-lived GitHub tokens kept only in Lambda memory, dropped 5 min before expiry or on `401`; never persisted, logged or sent to the browser |
| User OAuth token | Used once during connect to list the user's installations, then discarded |
| Local fake config (`GITHUB_APP_CONFIG`) | Honoured only when `PML_ENVIRONMENT` is `local`/`test`; non-HTTPS GitHub URLs are refused outside local |

### Connect flow
* The `state` in the install/authorize URL is HMAC-SHA-256 signed (`state_secret`, or a key derived from the
  webhook secret with a fixed label, so the webhook key itself is never reused), bound to the caller's account id, carries a random nonce and expires after 30 minutes; it is checked with
  a constant-time compare and rejected for any other account (`403 invalid_state`).
* An installation is claimed only if GitHub lists it for the authorizing user (`GET /user/installations`) and it
  belongs to this App, so guessing an installation id does not help.
* Ownership is a conditional write on `GHINST#<id>`: an installation belongs to exactly one account
  (`409 installation_claimed` otherwise).

### Webhooks
`POST /v1/github/webhook` has no authorizer; deliveries are authenticated by `X-Hub-Signature-256` (HMAC-SHA-256 of
the raw body, constant-time compare) before parsing, with size limits, header validation and an event allow-list.
Payloads are compacted (most URLs and noisy fields dropped, text truncated) before queueing; the function never logs
headers or payloads. Signature failures are counted and alarmed. Details: [webhooks.md](../github/webhooks.md).

### Tenant isolation
* Every customer item in `pml-platform` lives under `ACCT#<account_id>…`; every query is built from the account the
  Cognito authorizer resolved, never from client input. Foreign project/repository/agent ids return 404.
* Webhook deliveries are attributed only through the installation ownership record; the repository must belong to the
  same account **and** installation and be tracked, otherwise the delivery is dropped (`ignored`) and stores nothing.
* Pagination cursors are opaque base64 JSON with a version and type and **no** account or key material. Offset
  cursors (`decode_offset_cursor`) must be a non-negative integer below a per-endpoint maximum; message cursors must be
  a ULID. Cursors are not signed: tampering can only move within the caller's own data.

### Rendering (XSS)
GitHub text (titles, commit messages, comments, branch names) is stored as inert data and rendered as React text.
External links are rendered only for `https://` URLs (`ExternalLink`) with `rel="noopener noreferrer"`; activity
event URLs are stored only if they start with `https://`; push "compare" links only for `https://github.com/`.

### IAM (per function, from `amplify/pml/resources.ts`)
| Function | Grants |
| --- | --- |
| `github-webhook` | Read the App secret; `sqs:SendMessage` on the GitHub queue. No DynamoDB access |
| `github-processor` | Platform table Get/Put/Update/Delete/Query/BatchWrite; read the App secret; send to GitHub queue and GitHub DLQ |
| `github-reconcile` | Platform table `Query`; send to the GitHub queue. No secret access |
| `dashboard` | Platform table Get/Put/Update/Delete/Query; read the App secret; send to the GitHub queue |
| `processor` (agent reports) | Platform table Get/Put/Update/Query (activity, executions, hosts) |

No function has `Scan`; the reconcile job enumerates installations through the sparse `gsi1` index.

### Audit and activity
Security-relevant user actions are written to an append-only audit log (`ACCT#<a>#AUDIT`, retention
`PML_AUDIT_RETENTION_DAYS`, default 730 days): installation connected/disconnected, repository tracked/untracked/
refreshed, plus project changes. GitHub-side changes (uninstall, access removed, suspension) appear in the activity
log (`PML_ACTIVITY_RETENTION_DAYS`, default 365 days).

### Revocation
Uninstalling the App on GitHub, removing repositories from it, or disconnecting in the dashboard revokes the affected
repositories and purges their synchronized GitHub data. Disconnecting in the dashboard does not uninstall the App on
GitHub; users should uninstall it there to remove GitHub-side access.

## v0.3: QA Manager, notifications and live updates

Details: [docs/qa-manager/security.md](../qa-manager/security.md).

### Tenant isolation
* QA data of a project lives in `ACCT#<account_id>#QA#<project_id>`, built from the authenticated account and a
  validated project id of that account; foreign project ids answer `404`. Every referenced id (case, run, defect,
  evidence) must belong to the same project; readers re-check `account_id`; cursors are positions inside the caller's
  partition, checked against the entity prefix.
* Automated ingestion (`POST /v1/qa/reports`) uses the same API key authentication as `/v1/report`; the account
  comes from the key, project-scoped keys are pinned to their project, and the processor re-verifies key, account
  and project before storing anything. The raw key is never queued, stored or logged.

### Untrusted report and evidence content
* Report contents are data only: never executed, evaluated or rendered as HTML. JUnit XML with `<!DOCTYPE`/`<!ENTITY>`
  is rejected before parsing (no XXE or entity expansion); size, element, suite and result counts are capped;
  `system-out`/`system-err` are dropped; messages are plain text with control characters removed.
* The CI workflow conclusion never decides a test outcome.
* Evidence: content-type allow-list (no SVG/HTML), extension check, size limit, magic-byte and text/markup checks after
  upload (failures deleted), object keys from server ids only, pre-signed POST (10 min) and attachment-only pre-signed
  GET (5 min) with a forced safe content type. The bucket is private (block public access, TLS only, SSE-S3,
  bucket-owner-enforced, origin-restricted CORS) and no role can list it.
* Issue drafts redact token-, key- and password-like values.

### Live updates
* The WebSocket carries change hints only (`{"type": "changed", "topics": [...]}`), never customer data; pages
  re-fetch through the authorized REST API.
* Sockets authenticate with a random single-use ticket (60 s, stored as a SHA-256 hash) issued to a signed-in user by
  `POST /v1/realtime/ticket`; JWTs never appear in WebSocket URLs. Connections are bound to the ticket's account,
  limited to 50 per account and expire after about two hours. Stage throttling 50 rps (burst 100).

### Notifications
* Notifications are computed per request for the authenticated account; dismissals are stored under `ACCT#<a>` with a
  90-day TTL and ids are validated (`ntf_` + 24 hex) before use.

### IAM additions
| Function | Grants |
| --- | --- |
| `qa-ingestion` | API keys `GetItem`/`UpdateItem`; accounts `GetItem`/`PutItem`/`UpdateItem`/`DeleteItem`; platform `GetItem`/`PutItem`/`UpdateItem`; `sqs:SendMessage` to the QA queue; `s3:PutObject` on `acct/*` |
| `qa-processor` | Platform read/write incl. `BatchWriteItem`; accounts and API keys `GetItem`; `s3:GetObject`/`s3:DeleteObject` on `acct/*`; send to the QA DLQ; manage WebSocket connections |
| `dashboard` | `s3:PutObject`/`s3:GetObject`/`s3:DeleteObject` on `acct/*`; manage WebSocket connections |
| `realtime` | Platform `GetItem`/`PutItem`/`DeleteItem`/`Query` |

Still no `Scan` and no `s3:ListBucket` anywhere.

### Audit
QA settings changes, case imports, plan updates/archiving, run aborts, execution corrections, defect closures,
evidence rejection/deletion, release candidate changes and release decisions are written to the audit log; case
versions, execution corrections, defect history, assessments and approvals are immutable records.

## v0.4: Task Manager, requirements and integrations

Details: [docs/work/security.md](../work/security.md), [integrations overview](../integrations/overview.md),
[Trello](../integrations/trello.md).

### Tenant isolation
* Work data lives in `ACCT#<account_id>#WORK#<project_id>` and integration data in `ACCT#<account_id>#INTEG`, built
  from the authenticated account and validated project ids; ids of other accounts and malformed ids answer `404`
  on every new endpoint (covered by cross-account tests). Cross-project dependencies require both projects to belong
  to the caller's account.
* Queue messages carry an account id and connection id produced by the platform itself; the processor re-checks the
  connection in that account's partition before doing anything.

### Credential handling
* Trello API keys, tokens and application secrets are accepted only in the connect and rotate requests, format-checked
  without echoing values, verified with Trello, and stored in AWS Secrets Manager, one secret per connection
  (`<prefix>/integrations/<account_id>/<connection_id>`, [ADR-0021](../architecture/adr/0021-integration-credentials-secrets-manager.md)).
* They are never written to DynamoDB, SQS, S3, activity, audit or logs, and never returned to the frontend (connection
  responses list capabilities and the external username only). The Trello adapter sends them in the
  `Authorization: OAuth …` header (never in URLs), never logs URLs, headers or bodies, and redacts itself in `repr`.
* Rotation verifies the new credentials first and requires the same Trello member. Disconnect schedules the secret
  for deletion (7-day recovery window); a failed connect deletes it immediately. A provider `401` marks the connection
  `revoked` and stops synchronization.

### Webhook authentication
* `HEAD|POST /v1/integrations/trello/webhooks/{connectionId}` is public (own Lambda, no Cognito). The connection id is
  an unguessable ULID mapped to one account through a global lookup item.
* Every `POST` must carry `X-Trello-Webhook = base64(HMAC-SHA1(app_secret, raw body + callback URL))`, computed with
  the connection's own secret and its registered callback URL and compared in constant time before the body is
  parsed. Missing/invalid signatures answer `401` without detail and are logged (connection id only).
* Bodies are limited to 1 MiB; valid deliveries are reduced to identifiers and queued; the item is re-read from Trello
  (payload content is never trusted, stored or logged); event ids are deduplicated (7 days). Disconnected
  connections answer `410` so Trello deletes the webhook.

### Write gating
* External writes are disabled by default. A write needs the connection's `write_enabled`, the action's capability in
  the user-granted `write_permissions` and the provider-discovered capability; otherwise `403 external_write_disabled`.
  Enabling writes and granting permissions are audited.
* There is no delete, archive or close action for external items. Moving a card into a completion list also needs a
  user-verified task and the `export_verified_only` policy. GitHub remains read-only: no new GitHub App permission.
* Only an authenticated user can move a task to `verified`/`completed` or a requirement to `verified`; agents, GitHub
  events and synchronization are refused. Dependency overrides need a policy, a reason and are audited.

### Untrusted external content
* Card names, descriptions, comments, labels, member names, custom fields and GitHub issue titles are untrusted data:
  sanitized and length-limited on import, stored and rendered as plain text (no HTML, no Markdown execution, no
  `dangerouslySetInnerHTML`), links only for provider `https://` URLs.
* Instructions found in task text or imported content are never executed and never change permissions, statuses or
  settings.
* Field ownership with conflicts (no last-write-wins) means an external tool cannot silently overwrite fields owned by
  Midnight Labs ([ADR-0022](../architecture/adr/0022-field-ownership-no-last-write-wins.md)).

### IAM additions
| Function | Grants |
| --- | --- |
| `dashboard` | Secrets Manager create/put/get/delete on `<prefix>/integrations/*` only; `sqs:SendMessage` to the integration queue |
| `integration-webhook` | Platform `GetItem`; Secrets Manager `GetSecretValue` on `<prefix>/integrations/*`; `sqs:SendMessage` to the integration queue |
| `integration-processor` | Platform read/write (no `Scan`); Secrets Manager `GetSecretValue` on `<prefix>/integrations/*`; consume the integration queue, send to its DLQ |
| `integration-reconcile` | Platform `Query` on `gsi1`; `sqs:SendMessage` to the integration queue |

The infrastructure definition in `amplify/pml/resources.ts` is authoritative; the table describes the intended least
privilege.

### Audit
Workflow policy changes, dependency overrides, integration connect, credential rotation, write and auto-sync changes,
binding create/update/delete, external writes, conflict resolutions and disconnects are written to the audit log; task
and requirement history, requirement versions and comments are immutable records.

## v0.5: Remote orchestration

Details: [orchestrator security](../orchestrator/security.md), [threat model](../orchestrator/threat-model.md),
[emergency shutdown](../orchestrator/emergency-shutdown.md); decisions [ADR-0024](../architecture/adr/0024-outbound-only-host-orchestrator.md)
to [ADR-0028](../architecture/adr/0028-rules-engine-recommend-first.md).

### Off by default
* Account remote execution and automatic dispatch, project execution and automatic dispatch, and host execution are
  `false` until enabled with the typed confirmation `ENABLE REMOTE EXECUTION` (audited); the Orchestrator's local
  `execution.enabled` is `false` and its default mode `monitoring` never claims. Deploying v0.5 enables nothing.
* Approval is required by default and bound to the prompt hash and an execution hash.

### Identities
| Identity | Format | Accepted by |
| --- | --- | --- |
| Enrollment token | `pmle_<token_id>_<secret>`, default 1 h (max 24 h), single use, hash only | `POST /v1/orchestrator/register` only |
| Host credential | `pmlh_<key_id>_<secret>`, hash only, rotation with 15-minute grace, immediate revocation | `/v1/orchestrator/*` only, for its own host and leased jobs |

Reporting API keys, enrollment tokens (outside `register`) and Cognito tokens are rejected by the host API; host
credentials are rejected by `/v1/report`. Mutating host requests carry `X-PML-Request-Id` (replay guard, 1 day) and
`X-PML-Timestamp` (±300 s). Neither API logs request headers.

### No remote shell, outbound only
* Hosts poll over HTTPS; no inbound ports, SSH, public IPs or AWS credentials on hosts; hosts never reach SQS or
  DynamoDB.
* Jobs reference fixed command templates with closed parameter schemas; the host builds argv from its own
  configuration, uses `shell=False`, refuses root and refuses permission-bypass options. Paths are chosen by the host
  configuration (`allowed_roots`), never by the website.

### Tenant isolation
* v0.5 items live in `ACCT#<a>#ORCH`, `ACCT#<a>#JOBS`, `ACCT#<a>#JOBLOG#<job>` and `ACCT#<a>#NTF`, built from the
  authenticated principal; foreign or malformed ids are 404 on every new route (cross-account tests). Host identity
  comes only from the credential. Log cursors are bound to their job.

### Untrusted content and output
* Task and external text enters prompts in delimited UNTRUSTED DATA blocks and is never executed. Agent output is
  redacted on the host, on ingestion and on read, size-capped (5 MiB per attempt), stored with a TTL and rendered as
  plain text; exports are private S3 objects behind 5-minute pre-signed URLs.
* Host facts are a closed schema (no usernames, home paths, environment variables, file listings or IP addresses).
* Agent-reported commits, pull requests and summaries never verify or complete tasks.

### Coordination
* Atomic conditional claims, renewable leases, fencing tokens, idempotent completion, Recovery Required for uncertain
  attempts, kill switches at account, project, host and agent level, and a local stop.

### IAM additions
| Function | Grants (intended least privilege) |
| --- | --- |
| `orchestrator-api` | Platform read/write on its partitions and lookups (no `Scan`); no S3, SQS or Secrets Manager access |
| `dashboard` (additions) | Platform read/write for v0.5 items; `s3:PutObject`/`GetObject` (pre-signing) on `acct/*/jobs/*` of the private bucket |
| `execution-maintenance` (every minute) | Platform `Query` on `gsi1` and conditional writes on jobs |
| `host-health` (every minute) | Platform `Query` on `gsi1` and conditional host updates |

The infrastructure definition in `amplify/pml/resources.ts` is authoritative.

### Audit
Execution settings, emergency stop and clear, project policies, host toggles, enrollment, rotation, revocation,
deregistration, profiles, approvals, reconciliations, rule changes and notification preferences are audited; job
history and approvals are immutable records.

### Residual risks
Local AI coding agents are not sandboxed by the Orchestrator; prompt injection is mitigated, not prevented; a
compromised dashboard account can approve malicious prompts for hosts that enabled execution; `max_cost_usd` is not
enforced (v0.5.0; v0.5.1 enforces it where the provider reports cost, see below). See the
[threat model](../orchestrator/threat-model.md#residual-risks--summary).

## v0.5.1: owner security decisions and production hardening

The owner's three decisions are recorded verbatim in
[ADR-0029](../architecture/adr/0029-v051-owner-decisions.md). Summary of what they require:

### No execution as root (no bypass)
* The Orchestrator never executes agent jobs as root, simulated jobs included. There is no override: the former
  `--allow-root-simulated` option of `scripts/simulate_host.py` is removed and the script refuses to start as root.
* Demonstrations, containers and CI use a dedicated non-root user. Root-only sandboxes use the system user `pmlsim`
  (`scripts/setup_sim_user.sh`, `scripts/run_tests_unprivileged.sh`). The container image runs as `pml` (uid 10001).
  CI runs unprivileged with `PML_TESTS_REQUIRE_NON_ROOT=1`, so skipped job-execution tests fail the build.
* Resource limits (systemd user scope or rlimits) never need root.

### Simulated prompt logging: synthetic data only
* The simulated provider may echo the first prompt line (at most 200 characters) **only for synthetic test data**.
  Controlled fixtures verify that markup renders as plain text and that secret redaction works (host, ingestion and
  read).
* Real development prompts are not logged unnecessarily. Real providers do not echo prompts. Output is redacted and
  size-capped.
* Simulated execution is unmistakable: provider `simulated` ("Simulated (testing only)" in the dashboard),
  `simulated_*` templates, `"simulated": true` in its init event, cost `0.0`, and commits by `PML Simulated Agent`.

### Integration secrets: `pjsmidnightlabs/<env>/integrations/*`
* Trello (and future integration) credentials are stored as
  `pjsmidnightlabs/<env>/integrations/<account_id>/<connection_id>` (`INTEGRATION_SECRET_PREFIX` =
  `pjsmidnightlabs/<env>`, set by `amplify/pml/settings.ts`).
* **Strict environment isolation:** each environment's IAM grants name only its own prefix. A branch deployment cannot
  reach `pjsmidnightlabs/prod/…` (asserted by `amplify/pml/resources.test.ts`).
* **Least privilege:** the dashboard Lambda may create, put, get, delete, describe and tag secrets under the prefix.
  The integration webhook and processor Lambdas may only `GetSecretValue`. No other function has access.
* Verification never reads secret values: list names with
  `aws secretsmanager list-secrets --filters Key=name,Values=pjsmidnightlabs/<env>/integrations/` only.

### Other v0.5.1 security-relevant changes
* **Disconnected hosts:** a local watchdog stops a managed job's process tree once it has gone `max_offline_seconds`
  (default 300 s, max 3600 s) without a lease renewal. On `401`/`403` (credential revoked) the host stops every
  managed job. Interrupted jobs become Recovery Required and are never retried automatically. Immediate remote
  cancellation of a disconnected or compromised host **cannot be guaranteed**
  ([runtime safety](../orchestrator/runtime-safety.md)).
* **Budgets:** atomic reservations block new claims once a budget is committed. Hard monetary limits exist only for
  providers that report cost; everything else is labelled estimated, subscription or unknown
  ([budgets](../orchestrator/budgets.md)).
* **Workflow rules:** a transactional outbox, idempotency keys, retries and dead letters prevent lost or duplicated
  rule actions. Exactly-once delivery to external systems is not claimed.
* **Email (SES):** off by default. The recipient is always the owner's own verified address, never one a client
  supplies. IAM is `ses:SendEmail` on the configured identity only ([email](../notifications/email.md)).
* **Readiness page:** reports status only. It never shows secret values, ARNs, queue URLs or account ids
  ([readiness](../operations/readiness.md)).
* **Deployment findings:** the production site sends no security headers, and SPA deep links answer HTTP 404. Both
  are documented with fixes that were proposed but not applied ([deployment verification](../deployment/verification-v0.5.1.md)).

## v0.5.2: modular infrastructure and the AI foundation

v0.5.2 adds the `ai` nested stack, a Cognito group and guardrails. No paid AI call exists in this release.
Decisions: [ADR-0036](../architecture/adr/0036-ai-infrastructure-foundation.md) (AI),
[ADR-0032](../architecture/adr/0032-shared-resources-and-cross-stack-references.md) (ownership),
[ADR-0035](../architecture/adr/0035-stateful-resource-protection.md) (stateful protection).

### AI API authentication and tenant isolation
* The AI API uses a JWT authorizer on the **same** Cognito user pool and app client as the core API; the frontend
  sends the same access token. The AI function re-checks the claims (access token, client id, issuer, expiry) and
  resolves the account from the token's `sub` exactly like the core API (read-only `GetItem` on `pml-accounts`; it
  never provisions or changes accounts, and suspended accounts get 403).
* `GET /v1/ai/health` has no authorizer by design: it returns only `status` and version, reads nothing and is
  safe to expose.
* Every AI read and write uses the caller's partition `ACCT#<account_id>#AIUSAGE`; the account id never comes from the
  request body or from a queued message without validation (the worker validates the envelope format and writes only
  under the message's account).
* CORS is the core API's policy (same function in the code), and errors use the same envelope with the request id.

### AI IAM boundary
* **Least privilege per role:** AI API function — `dynamodb:GetItem`/`Query` on `pml-platform`, `GetItem` on
  `pml-accounts`; AI worker — `PutItem` on `pml-platform` and consumption of its own queue. No access to the other
  tables, the QA evidence bucket, the GitHub App secret or integration secrets.
* **Permissions boundary** (`AiPermissionsBoundary`) on both AI roles caps them to: those table actions, the AI
  queues, `secretsmanager:GetSecretValue` under `pjsmidnightlabs/<env>/ai/*`, their own log groups,
  `cloudwatch:PutMetricData` in namespace `PML/AI`, and Bedrock invoke only if enabled. A policy attached later
  cannot exceed it.
* **Credential namespace:** future provider credentials live under `pjsmidnightlabs/<env>/ai/*`, separate from
  `pjsmidnightlabs/<env>/integrations/*` (each prefix readable only by its own roles) and per environment. v0.5.2
  grants no secret read at all because no code needs one.
* **Bedrock** permissions exist only with `PML_AI_BEDROCK_ENABLED=true` (default off): `InvokeModel` and
  `InvokeModelWithResponseStream` on foundation models and inference profiles of the deployment region, no management
  actions, no IAM user keys.
* **Runtimes vs providers:** local agent runtimes (Claude Code, Codex, OpenCode, Copilot CLI, custom) never receive
  platform provider credentials, and the AI infrastructure never needs theirs.

### Platform operators
* Cognito group `platform-operators` (created empty). Members see an infrastructure section on the readiness page:
  synthesized capacity, queue health, AI configuration and deployment status. The backend reads the `cognito:groups`
  claim from the verified token; missing or malformed claims never grant the view.
* Even operators get no ARNs, AWS account ids, queue URLs or secret names; the backend filters names and drops
  anything that looks like an ARN, a URL or a 12-digit account id. Ordinary users get no infrastructure key at all.
* Membership is managed only in the Cognito console or with an admin API call by the owner
  ([how to add a user](../deployment/amplify.md#platform-operators)). There is no self-service path.

### No secrets in outputs
* `amplify_outputs.json` (bundled into the public website) contains only public URLs, Cognito ids and the region:
  `custom.pml` (unchanged) and `custom.services`. Queue URLs, ARNs and the AI secret prefix are CloudFormation outputs
  of the `ai` stack, visible only in the AWS console. Tests check the keys of the website configuration and assert
  that the readiness capacity copy contains no ARNs, AWS URLs or account ids.

### Infrastructure guardrails
* The template diff guard fails CI on any deletion, type change or replacement of a stateful resource (tables,
  buckets, user pools, clients, groups, queues, secrets, log groups, APIs, stages, nested stacks) and on weakened
  retention. Exceptions need the owner's authorization in `infra/diff-allowlist.json`.

### Content Security Policy
* Still **report-only**, which blocks nothing. The validation and enforcement procedure is in the
  [CSP enforcement plan](../operations/csp-enforcement.md); until then `X-Frame-Options: DENY` is the effective framing
  protection. The AI API is covered by the existing `connect-src` entry for `execute-api` in `us-west-1`.

## Known limitations / recommendations
* Configure SES for Cognito; consider MFA (TOTP) and advanced security features for production.
* Consider AWS WAF on the API (IP rate rules) if abuse appears.
* Optional `API_KEY_PEPPER` should come from Secrets Manager/SSM if enabled (not wired by default).
* Dependabot / `npm audit` / `pip-audit` should run regularly. CI fails on high-severity advisories in runtime
  (shipped) npm dependencies. Build-time Amplify CLI packages (`@aws-amplify/backend-cli` and its GraphQL code
  generators) carry upstream advisories in `zod` and `@graphql-tools/utils` that need major upgrades inside Amplify's
  own packages; they run only during the build and are not deployed. `package.json` `overrides` pin patched
  `handlebars`, `lodash` and `immutable`. Re-check when Amplify releases new CLI versions.

## Reporting a vulnerability
Contact the repository owner privately; do not open public issues containing keys or exploit details.
