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
they do not execute. CSP (`deploy/amplify-custom-headers.yml`) blocks inline scripts and framing.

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
