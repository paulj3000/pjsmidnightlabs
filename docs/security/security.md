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
