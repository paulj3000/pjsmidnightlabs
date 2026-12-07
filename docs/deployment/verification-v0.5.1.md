# Production deployment verification (v0.5.1 task #14)

Verification of the production deployment of `main` at `fac6f82` (v0.5), performed on **2026-12-07 between
15:36 and 15:41 UTC**, using read-only actions only: HTTPS `GET`/`HEAD`/`OPTIONS` without credentials, a headless
browser on public pages, and `List*`/`Describe*`/`Get*` AWS calls. Nothing was signed in to, signed up, enrolled,
posted, created or changed. No secret values were requested.

Helper scripts (safe to rerun at any time):

- `scripts/verify_deployment.sh web [baseUrl]` — public website, security headers, SPA deep links, caching,
  deployed-version markers, API route presence (401 vs 404 without credentials) and CORS preflight.
- `scripts/verify_deployment.sh aws [region] [branch]` — read-only AWS inventory for the owner (needs the IAM
  policy in [Read-only IAM policy](#read-only-iam-policy-for-verification)).
- `node scripts/verify_deployment.mjs [baseUrl] [screenshotDir]` — rendered smoke test of public pages at desktop
  (1440×900) and mobile (390×844) with screenshots (needs the repo's `playwright` package and Chromium).

## Summary

| Area | Result |
| --- | --- |
| Website reachable over HTTPS, valid certificate | **Verified** |
| Deployed frontend is `fac6f82` (v0.5) | **Verified by inference** from the bundle (see below) |
| Public docs pages render (desktop + mobile) | **Verified** (content renders; HTTP status is wrong, see next row) |
| SPA deep links | **Gap**: every deep link answers `301` → trailing slash → **`404`** (body is `index.html`, so browsers still render) |
| Security headers (HSTS, CSP, nosniff, XFO, Referrer-Policy, Permissions-Policy) | **Gap: none are sent** (fix committed in `customHttp.yml`, see §3; not yet observed live) |
| Static asset caching | **Gap (performance)**: hashed assets are `max-age=0` |
| www / apex | Both serve the site with `200`; no canonical redirect |
| HTTP → HTTPS redirect | Not testable from this environment |
| API reachable, v0.2–v0.5 routes deployed (401 without token), unknown routes 404 | **Verified** (sampled routes) |
| CORS: site origins allowed, foreign origin not allowed | **Verified** |
| Cognito user pool exists (public OIDC discovery) | **Verified** |
| Amplify build status, deployed commit id, CloudFormation outputs, route count (243), Lambdas, DynamoDB, SQS/DLQ depth, alarms, Secrets Manager namespace, custom domain config | **Not verified**: the available AWS credentials have no access (exact errors below). Owner steps below. |

## 1. What was verified

### 1.1 TLS and hosting

```
$ curl -v https://pjsmidnightlabs.com/        (2026-12-07T15:38Z)
SSL connection using TLSv1.3 / TLS_AES_128_GCM_SHA256, ALPN h2
subject: CN=*.pjsmidnightlabs.com      SAN: *.pjsmidnightlabs.com, pjsmidnightlabs.com
issuer:  C=US; O=Amazon; CN=Amazon RSA 2048 S23
validity: 2026-12-07 04:28:22 GMT – 2027-06-23 05:28:22 GMT
```

The certificate is an ACM (Amazon-issued) certificate covering apex and all subdomains; it was issued on the day of
verification (consistent with a recent domain association or renewal). Responses come from CloudFront
(`via: ... cloudfront.net`, `x-amz-cf-pop: IAD89-P1`) in front of the Amplify Hosting S3 origin (`server: AmazonS3`),
i.e. Amplify Hosting with the custom domain attached.

### 1.2 Home page, redirects and caching (15:36:36Z)

| Request | Result |
| --- | --- |
| `GET https://pjsmidnightlabs.com/` | `200`, `text/html`, 621 bytes, `cache-control: public, max-age=0, s-maxage=31536000`, `last-modified: Mon, 07 Dec 2026 13:52:07 GMT` |
| `GET https://www.pjsmidnightlabs.com/` | `200`, same ETag (`55c599b0…`) — served directly, **no redirect to the apex** |
| `GET http://pjsmidnightlabs.com/` | Not testable: the sandbox only allows HTTPS through its proxy (`curl: (6) Could not resolve host`). Amplify/CloudFront redirects HTTP to HTTPS by default; the owner check is below. |
| `GET /assets/index-aCKTobTg.js` | `200`, `text/javascript`, gzip, `cache-control: public, max-age=0, s-maxage=31536000` |
| `GET /favicon.svg` | `200`, `image/svg+xml` |
| `GET /robots.txt` | `404` (body is `index.html`) — no robots.txt is published |
| `GET /amplify_outputs.json` | `404` — the outputs file is not served separately (it is compiled into the bundle, as designed) |

`max-age=0` on content-hashed `/assets/*` files means every browser load revalidates every chunk (304 round
trips). Not a security issue; fix with the `assets/**` header below.

### 1.3 SPA deep links

```
GET /docs                       -> 301 Location: /docs/                       -> 404 (body: index.html)
GET /docs/orchestrator/overview -> 301 Location: /docs/orchestrator/overview/ -> 404
GET /docs/integrations/trello   -> 301 Location: /docs/integrations/trello/   -> 404
GET /agents/abc                 -> 301 Location: /agents/abc/                 -> 404
GET /nonexistent-xyz            -> 301 Location: /nonexistent-xyz/            -> 404
```

The 404 response body is the SPA's `index.html`, so a browser still loads the app and React Router renders the
right page (confirmed by the rendered smoke test). But every deep link is reported as **HTTP 404** to browsers,
crawlers, link previewers and uptime monitors, and every URL gains a trailing slash. This is the behaviour of
Amplify Hosting when the SPA rewrite in `deploy/amplify-rewrites.json` (non-file paths → `/index.html` with **200**)
is **not** configured; the current rule set most likely contains only a `404` fallback (inference — the rule list
needs Amplify read access).

Note on docs URLs: the orchestrator overview lives at `/docs/orchestrator` (`/docs/orchestrator/overview` is
not a docs route; the SPA shows its docs fallback there).

### 1.4 Deployed version (inference)

The deployed entry bundle `/assets/index-aCKTobTg.js` (339,842 bytes; `last-modified 13:52:07 UTC`, 20 minutes after
the `fac6f82` commit time 13:32:31 UTC) and its lazy chunks were searched:

| Marker | Introduced by | Found |
| --- | --- | --- |
| `Remote orchestration` (5×), `Orchestrator` (11×), lazy chunks `EnrollHost-*`, `HostDetail-*`, `JobDetail-*`, `NewJob-*`, `OrchestratorDashboard-*`, `ExecutionProfiles-*`, `PromptTemplates-*` | v0.5 | yes |
| `Readiness` (chunk `Readiness-Bb0mjbmz.js`) | v0.3 | yes |
| `Trello`, `ConnectTrello-*`, `Kanban`/tasks docs | v0.4 | yes |
| `JobDetail` chunk: `useState(!1)` + `…getJob(e,n),\`job:${e}\`,i?5e3:6e4` (fast polling while a dispatched job awaits claim) | **`fac6f82`** ("fix job page polling") | yes |
| `NewJob` chunk: `e.builtin&&!e.name.endsWith(\`(built-in)\`)?\` (built-in)\`` | **`fac6f82`** ("template label") | yes |

Both `fac6f82`-specific changes are present, so the deployed frontend was built from `fac6f82` or later. `fac6f82`
is the head of `origin/main`, so **the deployed frontend is `fac6f82` (inference; the Amplify job's `commitId` is the
authoritative proof — see owner steps)**. The string `ENABLE REMOTE EXECUTION` is not in the entry bundle; it lives
in a lazy chunk (`utils/orchestratorLabels.ts`), which was not downloaded — not a discrepancy.

Configuration compiled into the bundle (from `amplify_outputs.json`; public by design, no secrets present):

| Key | Value |
| --- | --- |
| Region | `us-west-1` |
| Cognito user pool | `us-west-1_GZZZEbQkX` (password policy min length 12, MFA off, e-mail username) |
| HTTP API (`api_url`) | `https://ofb532uo9h.execute-api.us-west-1.amazonaws.com` |
| Realtime (`realtime_url`) | `wss://vseqb33ohj.execute-api.us-west-1.amazonaws.com/prod` |

External origins referenced by the bundle and CSS: only the two `execute-api` hosts above, `gravatar.com` (avatars),
and documentation links (`github.com`, `react.dev`, `reactrouter.com`, `tailwindcss.com`). No `eval`/`new Function`.
Cognito endpoints are built at runtime by the Amplify library (`cognito-idp.us-west-1.amazonaws.com`,
`cognito-identity.us-west-1.amazonaws.com`).

### 1.5 API Gateway (no credentials) — 15:37:49Z

The API host was reachable through the session proxy.

| Request | Status | Meaning |
| --- | --- | --- |
| `GET /v1/account` | `401 {"message":"Unauthorized"}` | v0.1 route deployed, Cognito JWT authorizer active |
| `GET /v1/qa/overview` | `401` | v0.3 route deployed |
| `GET /v1/projects/x/tasks` | `401` | v0.4 route deployed |
| `GET /v1/execution/settings` | `401` | v0.5 dashboard route deployed |
| `GET /v1/orchestrator/config` | `401 {"success":false,"error":{"code":"missing_host_credential",…}}`, `x-content-type-options: nosniff` | v0.5 Orchestrator API deployed; Lambda authenticates the host credential itself |
| `GET /v1/this-route-does-not-exist` | `404 {"message":"Not Found"}` | control |
| `HEAD /v1/integrations/trello/webhooks/verify-probe-nonexistent` | `404` | inconclusive (an unknown connection and a missing route both answer 404) |

This samples route presence only; the full count (243 expected for v0.5) needs `apigateway:GET` (owner steps).
Public `POST` routes (`/v1/report`, `/v1/github/webhook`, `/v1/qa/reports`, Orchestrator register/heartbeat, Trello
webhook `POST`) were deliberately **not** called.

CORS preflight (`OPTIONS /v1/account`, `Access-Control-Request-Method: GET`, headers `authorization,content-type`):

| Origin | Result |
| --- | --- |
| `https://pjsmidnightlabs.com` | `204`, `access-control-allow-origin: https://pjsmidnightlabs.com`, methods `DELETE,GET,OPTIONS,PATCH,POST,PUT`, headers `authorization,content-type`, `max-age 600` |
| `https://www.pjsmidnightlabs.com` | `204`, allowed |
| `https://evil.example.com` | `204` with **no** `access-control-allow-origin` (correctly not allowed) |
| `http://localhost:5173` | `204` with no allow-origin (correctly not allowed in production) |

### 1.6 Cognito (public)

`GET https://cognito-idp.us-west-1.amazonaws.com/us-west-1_GZZZEbQkX/.well-known/openid-configuration` → `200`
(issuer/authorize/logout endpoints for the pool, PKCE `S256`); `.well-known/jwks.json` → `200`. The user pool named
in the bundle exists and is the JWT issuer. Pool settings (deletion protection, e-mail sender/SES) need AWS access.

### 1.7 Rendered smoke test (Playwright, Chromium, deviceScaleFactor 1) — 15:38:27Z

`node scripts/verify_deployment.mjs https://pjsmidnightlabs.com <dir>`; screenshots in the verification
scratch directory (`home-*.png`, `docs-*.png`, `docs-orchestrator-*.png`, `docs-tasks-*.png`, `docs-trello-*.png`,
each `-desktop` and `-mobile`).

| Page | Desktop / mobile | Title | Notes |
| --- | --- | --- | --- |
| `/` | 200 / 200 | Pjs Midnight Labs | renders, no page errors, no horizontal overflow |
| `/docs` | 404 / 404 (after 301) | Documentation · Pjs Midnight Labs | renders; only console error is the document's own 404 |
| `/docs/orchestrator` | 404 / 404 | Remote orchestration overview · Docs · Pjs Midnight Labs | v0.5 content ("Pjs Midnight Labs v0.5 can hand an approved development task …") |
| `/docs/tasks` | 404 / 404 | Task Manager · Docs · Pjs Midnight Labs | renders |
| `/docs/integrations/trello` | 404 / 404 | Trello integration · Docs · Pjs Midnight Labs | renders |

No JavaScript exceptions, no failed sub-requests, no page-level horizontal overflow at 390 px. Observations: on
mobile the docs navigation fills the first screen before the article starts; the architecture diagram on
`/docs/orchestrator` is wider than the column on desktop (it scrolls inside its code block).

A client-side CSP dry run was also done: the proposed CSP below was injected into responses in the browser only
(Playwright request interception — nothing changed on the server) for `/`, `/docs`, `/docs/orchestrator`, `/signup`;
**no CSP violations** were reported. Signed-in pages (API, Cognito, WebSocket, Gravatar) could not be exercised
without an account; they must be checked by the owner after applying the headers.

## 2. What could not be verified, and why

### 2.1 AWS account access

The credentials in this environment belong to `arn:aws:iam::008331939914:user/learning-dev`
(`sts get-caller-identity`, 15:38:50Z). Every read-only call was denied; there is no evidence that account
`008331939914` hosts Midnight Labs (the denials name this account only because they are evaluated against the caller).
Calls were stopped once this was clear (us-west-1 is the region named in the bundle; us-east-1 was also tried for
Amplify/CloudFormation):

```
amplify:ListApps            (us-west-1, us-east-1)  AccessDeniedException ... no identity-based policy allows the amplify:ListApps action
cloudformation:ListStacks   (us-west-1, us-east-1)  AccessDenied ... no identity-based policy allows the cloudformation:ListStacks action
lambda:ListFunctions        (us-west-1)  AccessDeniedException ... on resource: *
apigateway:GET /apis, /apis/ofb532uo9h (us-west-1)  AccessDeniedException ... no identity-based policy allows the apigateway:GET action
dynamodb:ListTables         (us-west-1)  AccessDeniedException
sqs:listqueues              (us-west-1)  AccessDenied
cloudwatch:DescribeAlarms   (us-west-1)  AccessDenied
secretsmanager:ListSecrets  (us-west-1)  AccessDeniedException
cognito-idp:ListUserPools   (us-west-1)  AccessDeniedException
cognito-idp:DescribeUserPool us-west-1_GZZZEbQkX    AccessDeniedException
```

Therefore **not verified**: Amplify build/job status and deployed commit id, backend deployment status,
CloudFormation outputs (`IntegrationWebhookUrl`, `OrchestratorApiUrl`, `IntegrationSecretPrefix`, …), route count,
Lambda inventory, DynamoDB settings, SQS/DLQ depth, CloudWatch alarm states, Secrets Manager namespace, Amplify
custom-domain and rewrite/header configuration, Cognito pool settings.

### 2.2 Other limits

- HTTP → HTTPS redirect: the sandbox network only permits HTTPS.
- Signed-in pages, realtime WebSocket, public `POST` endpoints: not exercised (would require an account or would
  create records).
- Lazy chunks were sampled (JobDetail, NewJob, Readiness), not all downloaded.

## 3. Security headers, rewrites and redirects

**Finding (2026-12-07, before this change): the site sends no security headers at all** — no
`Strict-Transport-Security`, `Content-Security-Policy`, `X-Content-Type-Options`, `X-Frame-Options`/`frame-ancestors`,
`Referrer-Policy` or `Permissions-Policy`. `deploy/amplify-custom-headers.yml` existed but had never been applied in
the Amplify console. Without `X-Frame-Options`/`frame-ancestors` the dashboard (emergency stop, approvals, API key
creation) could be framed for clickjacking. The old file also had two defects: `connect-src` lacked the realtime
`wss:` endpoint (applying it would have broken live updates) and `object-src 'none'` was missing.

### 3.1 Headers: committed in `customHttp.yml` (applies on the next build; not yet observed live)

The headers now live in **`customHttp.yml` at the repository root**, the file Amplify Hosting reads at build time
for every branch, so no console paste is needed. `deploy/amplify-custom-headers.yml` is only a pointer to it.
`amplify/pml/hosting.test.ts` (part of `npm run test:infra`) checks the file.

| Pattern | Header | Value / reason |
| --- | --- | --- |
| `**/*` | `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` — **no `preload`** (only after confirming every subdomain is HTTPS-only; preload is hard to undo) |
| `**/*` | `X-Content-Type-Options` | `nosniff` |
| `**/*` | `X-Frame-Options` | `DENY` — the effective clickjacking protection while the CSP is report-only |
| `**/*` | `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `**/*` | `Permissions-Policy` | camera, microphone, geolocation, payment, usb, display-capture, sensors, midi, autoplay, xr all `()` (denied) |
| `**/*` | `Content-Security-Policy-Report-Only` | see below |
| `assets/**` | `Cache-Control` | `public, max-age=31536000, immutable` (Vite content-hashed file names) |
| `index.html` | `Cache-Control` | `no-cache` (always revalidated, so a deploy is picked up immediately) |

CSP (report-only), derived from what the app actually loads (`frontend/index.html` has no external scripts, styles or
fonts; the built bundle references only the API, the realtime WebSocket and Gravatar; Amplify Auth calls Cognito;
QA evidence uploads `POST` to a pre-signed S3 URL):

```
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
img-src 'self' data: https://gravatar.com https://www.gravatar.com https://secure.gravatar.com;
font-src 'self';
connect-src 'self' https://*.execute-api.us-west-1.amazonaws.com wss://*.execute-api.us-west-1.amazonaws.com
  https://cognito-idp.us-west-1.amazonaws.com https://cognito-identity.us-west-1.amazonaws.com
  https://*.s3.amazonaws.com https://*.s3.us-west-1.amazonaws.com;
object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'
```

* `style-src 'unsafe-inline'` stays because React inline `style` attributes are used; revisit with hashes later.
* Evidence and job-log **downloads** open the pre-signed URL in a new tab (navigation, not governed by `connect-src`).
* Report-only means violations are only logged in the browser console (`[Report Only] Refused to …`); nothing is
  blocked and no report endpoint is configured. `frame-ancestors` is ignored in report-only mode.
* **Enforcing** the CSP is an owner decision after one signed-in session (dashboard, live updates, avatar, a QA
  evidence upload) shows no report-only violations: rename the key to `Content-Security-Policy` in `customHttp.yml`.
* If the app is ever deployed outside `us-west-1`, the region in `connect-src` must change with it.
* `scripts/verify_deployment.sh web` accepts either header: it reports *CSP present in report-only mode* while the
  CSP is report-only and *CSP enforced* afterwards. A passing check therefore does **not** mean anything is blocked.
  The enforcement procedure is in [CSP enforcement plan](../operations/csp-enforcement.md).

Owner checks after the first build that contains `customHttp.yml`:

1. *Amplify console → Hosting → Custom headers*: leave empty or identical to `customHttp.yml`, so there is a single
   source of truth.
2. `curl -sI https://pjsmidnightlabs.com/ | grep -iE 'strict-transport|x-frame|x-content-type|referrer|permissions|content-security|cache-control'`
   — expect the six security headers and `cache-control: no-cache`.
3. `curl -sI https://pjsmidnightlabs.com/assets/<a file name from index.html>` — expect
   `cache-control: public, max-age=31536000, immutable`.
4. Sign in, open the dashboard, a page with live updates and a QA defect with evidence; the browser console must show
   no `[Report Only] Refused to …` messages.

### 3.2 Owner console steps still required (not applied by this change)

These cannot be expressed in `customHttp.yml` and remain **manual steps in the Amplify console**. Nothing here has
been applied or verified.

| # | Step | Where |
| --- | --- | --- |
| H2 | Add the SPA rewrite from `deploy/amplify-rewrites.json` (non-file paths → `/index.html`, status **200**) and place it **above** any `/<*>` → `/index.html` **404** rule. Fixes the `301`-to-trailing-slash and `404` status on deep links such as `/docs/orchestrator`. | Amplify console → Hosting → Rewrites and redirects → *Manage redirects* → *Open text editor* |
| H3 | Choose one canonical host and redirect the other with **301**, e.g. `https://www.pjsmidnightlabs.com/<*>` → `https://pjsmidnightlabs.com/<*>` (or the reverse). Both origins stay in the API's CORS list either way. | Same page, or *Domain management* → redirect `www` to the apex |
| H4 | Optional: publish `frontend/public/robots.txt` (currently 404 → index.html) | repository |
| H5 | Optional, later: HSTS `preload` once every subdomain is HTTPS-only | `customHttp.yml` |
| H6 | Optional, later: enforce the CSP ([CSP enforcement plan](../operations/csp-enforcement.md)) | `customHttp.yml` |

After H2/H3 and a build with `customHttp.yml`, rerun `scripts/verify_deployment.sh web` (expected: no failures; the CSP
check passes with a note while the CSP is report-only).

## 4. Owner verification steps

### Read-only IAM policy for verification

Attach to a dedicated user/role in the Midnight Labs account (replace `<ACCOUNT_ID>`). It allows only
list/describe/get calls and explicitly denies reading secret values and every write.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AmplifyRead",
      "Effect": "Allow",
      "Action": [
        "amplify:ListApps", "amplify:GetApp", "amplify:ListBranches", "amplify:GetBranch",
        "amplify:ListJobs", "amplify:GetJob", "amplify:ListDomainAssociations", "amplify:GetDomainAssociation",
        "amplify:ListBackendEnvironments"
      ],
      "Resource": "*"
    },
    {
      "Sid": "StacksRead",
      "Effect": "Allow",
      "Action": [
        "cloudformation:ListStacks", "cloudformation:DescribeStacks",
        "cloudformation:ListStackResources", "cloudformation:DescribeStackEvents"
      ],
      "Resource": "*"
    },
    {
      "Sid": "ApiGatewayRead",
      "Effect": "Allow",
      "Action": "apigateway:GET",
      "Resource": ["arn:aws:apigateway:us-west-1::/apis", "arn:aws:apigateway:us-west-1::/apis/*"]
    },
    {
      "Sid": "ServicesRead",
      "Effect": "Allow",
      "Action": [
        "cognito-idp:ListUserPools", "cognito-idp:DescribeUserPool", "cognito-idp:ListUserPoolClients",
        "lambda:ListFunctions", "lambda:GetFunctionConfiguration",
        "dynamodb:ListTables", "dynamodb:DescribeTable", "dynamodb:DescribeContinuousBackups",
        "dynamodb:DescribeTimeToLive",
        "sqs:ListQueues", "sqs:GetQueueAttributes",
        "cloudwatch:DescribeAlarms",
        "sns:ListSubscriptionsByTopic",
        "logs:DescribeLogGroups",
        "secretsmanager:ListSecrets"
      ],
      "Resource": "*"
    },
    {
      "Sid": "NeverReadSecretValues",
      "Effect": "Deny",
      "Action": ["secretsmanager:GetSecretValue", "secretsmanager:BatchGetSecretValue"],
      "Resource": "*"
    }
  ]
}
```

(`sts:GetCallerIdentity` needs no permission. `secretsmanager:ListSecrets` cannot be resource-scoped; it returns
names and metadata only.)

Run everything below with that identity (`export AWS_REGION=us-west-1`), or simply run
`scripts/verify_deployment.sh aws us-west-1 main`.

### 4.1 Amplify build and deployed commit

Console: *Amplify → Pjs Midnight Labs app → main* — the latest deployment must be **Deployed** (green) for commit
`fac6f82`; open it and check both the **Backend** (ampx pipeline-deploy) and **Frontend** phases succeeded.

```bash
APP=$(aws amplify list-apps --query "apps[?contains(name,'midnight')].appId | [0]" --output text)
aws amplify list-jobs --app-id "$APP" --branch-name main --max-items 5 \
  --query 'jobSummaries[].[jobId,status,commitId,endTime]' --output table
# expected: newest job SUCCEED with commitId fac6f82ec7723a6fbf9514b19503492d9bcb7dfb (or a later main commit)
aws amplify get-app --app-id "$APP" --query 'app.{domain:defaultDomain,customHeaders:customHeaders,customRules:customRules}'
# expected after H2: customRules has the 200 SPA rewrite first; customHeaders empty (or identical to customHttp.yml)
```

### 4.2 Custom domain

Console: *Amplify → App settings → Domain management*: `pjsmidnightlabs.com` **Available**, SSL configured, both
the apex and `www` verified.

```bash
aws amplify list-domain-associations --app-id "$APP" \
  --query 'domainAssociations[].{domain:domainName,status:domainStatus,sub:subDomains[].[subDomainSetting.prefix,verified]}'
curl -sI http://pjsmidnightlabs.com/ | head -3        # expect 301 to https://
```

### 4.3 CloudFormation outputs (backend)

```bash
aws cloudformation describe-stacks \
  --query "Stacks[?starts_with(StackName,'amplify-')].[StackName,StackStatus,LastUpdatedTime]" --output table
PML=$(aws cloudformation describe-stacks \
  --query "Stacks[?starts_with(StackName,'amplify-') && contains(StackName,'-pml')] | [0].StackName" --output text)
aws cloudformation describe-stacks --stack-name "$PML" --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output table
```

Expected: every `amplify-…` stack `UPDATE_COMPLETE`/`CREATE_COMPLETE`; outputs include
`OrchestratorApiUrl = https://ofb532uo9h.execute-api.us-west-1.amazonaws.com/v1/orchestrator`,
`IntegrationWebhookUrl = https://ofb532uo9h.execute-api.us-west-1.amazonaws.com/v1/integrations/trello/webhooks/{connectionId}`,
`IntegrationSecretPrefix = pjsmidnightlabs/prod/integrations/`, `PlatformTableName = pml-platform`, the four queue
URLs and their DLQ URLs, `AlarmTopicArn`, `RealtimeUrl`.

### 4.4 Cognito

```bash
aws cognito-idp describe-user-pool --user-pool-id us-west-1_GZZZEbQkX \
  --query 'UserPool.{status:Status,deletionProtection:DeletionProtection,emailSending:EmailConfiguration.EmailSendingAccount,mfa:MfaConfiguration}'
```

Expected: `deletionProtection: ACTIVE`; before public launch `emailSending: DEVELOPER` (SES) rather than
`COGNITO_DEFAULT`.

### 4.5 API Gateway routes and CORS

```bash
aws apigatewayv2 get-routes --api-id ofb532uo9h --query 'length(Items)'          # expected: 243 for v0.5, 274 for v0.5.1
aws apigatewayv2 get-routes --api-id ofb532uo9h --query "Items[?starts_with(RouteKey,'POST /v1/orchestrator')].RouteKey"
aws apigatewayv2 get-api --api-id ofb532uo9h --query CorsConfiguration           # AllowOrigins: the two site origins (+ amplifyapp.com URL)
aws apigatewayv2 get-stages --api-id ofb532uo9h --query 'Items[].[StageName,DefaultRouteSettings]'
```

### 4.6 Lambda, DynamoDB, SQS, alarms, secrets

```bash
aws lambda list-functions --query "Functions[?starts_with(FunctionName,'pjsmidnightlabs-prod-')].[FunctionName,Runtime,LastModified]" --output table
# expected: python3.13 runtimes; LastModified at/after the fac6f82 build (2026-12-07 ~13:4x UTC)

for t in pml-accounts pml-api-keys pml-agents pml-messages pml-platform; do
  aws dynamodb describe-table --table-name $t --query 'Table.[TableName,TableStatus,DeletionProtectionEnabled]' --output text
  aws dynamodb describe-continuous-backups --table-name $t \
    --query 'ContinuousBackupsDescription.PointInTimeRecoveryDescription.PointInTimeRecoveryStatus' --output text
done                                   # expected: ACTIVE True / ENABLED

for q in $(aws sqs list-queues --queue-name-prefix pjsmidnightlabs --query 'QueueUrls[]' --output text); do
  echo "$q $(aws sqs get-queue-attributes --queue-url $q --attribute-names ApproximateNumberOfMessages \
    --query Attributes.ApproximateNumberOfMessages --output text)"
done                                   # expected: 8 queues (agent-events, github-events, qa-reports, integration-sync, each + -dlq); every *-dlq = 0

aws cloudwatch describe-alarms --alarm-name-prefix pjsmidnightlabs-prod- \
  --query 'MetricAlarms[].[AlarmName,StateValue]' --output table    # expected: all OK (INSUFFICIENT_DATA acceptable for idle metrics), none ALARM

aws secretsmanager list-secrets --filters Key=name,Values=pjsmidnightlabs/prod/ \
  --query 'SecretList[].Name' --output text
# expected: pjsmidnightlabs/prod/github-app and only pjsmidnightlabs/prod/integrations/* for integration tokens
# (approved namespace). Never run get-secret-value for verification.
```

### 4.7 Public website, security headers and docs

```bash
scripts/verify_deployment.sh web https://pjsmidnightlabs.com      # exit code = number of failures; target 0
node scripts/verify_deployment.mjs https://pjsmidnightlabs.com ./deploy-screenshots
```

Expected result on the v0.5 deployment (before `customHttp.yml`, H2 and H3): 13 failures (6 missing headers, 6 deep
links answering 404, asset caching); all API, CORS and version-marker checks pass. After a build with `customHttp.yml`
and H2: no failures expected (the CSP check passes in report-only mode with a note; report-only blocks nothing).

## 5. Evidence timestamps (UTC, 2026-12-07)

| Time | Action |
| --- | --- |
| 15:36:36 | Website status, redirects and headers (`curl -D -`) |
| 15:37:24 | CORS preflight against `ofb532uo9h.execute-api.us-west-1.amazonaws.com` |
| 15:37:49 | API route probes without credentials, CORS origin matrix |
| 15:38:00 | TLS certificate details; Trello webhook `HEAD` probe |
| 15:38:27 | Playwright rendered smoke test, desktop + mobile |
| 15:38:50 | AWS `sts get-caller-identity` and read-only calls (all denied) |
| 15:40:27 | `scripts/verify_deployment.sh web` full run: 13 failures as listed |
