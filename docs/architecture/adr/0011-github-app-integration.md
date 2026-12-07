# ADR-0011: Read-only GitHub App with webhooks and scheduled reconciliation

* Status: Accepted (v0.2)

## Context
v0.2 shows repositories, branches, pull requests, issues, builds and releases next to the agents working on them.
The platform is multi-tenant, so each account must connect only GitHub accounts/organisations it controls, and a
leaked credential must not allow writes to anyone's code.

## Options considered
1. **Personal access tokens pasted by users.** Long-lived, tied to a person, usually broader than needed, and we would
   have to store and protect every user's token.
2. **OAuth App.** Acts as the user with the user's full access; scopes are coarse (`repo` grants write), tokens are
   long-lived, and organisation owners control it poorly.
3. **GitHub App (chosen).** Installed per user/organisation on selected repositories with fine-grained permissions,
   short-lived installation tokens, one webhook endpoint for all installations, and higher rate limits per installation.

## Decision
* One GitHub App per deployment, requesting **read-only** permissions. The repository client only issues `GET`
  requests; the only non-GET calls are minting installation tokens and the OAuth code exchange.
* Credentials (`app_id`, `app_slug`, `client_id`, `client_secret`, `private_key`, `webhook_secret`, optional
  `state_secret`) live in one Secrets Manager secret, created by the stack with a random `webhook_secret` and filled in
  by the owner ([setup](../../github/github-app-setup.md)). Only the dashboard, webhook and GitHub processor Lambdas can
  read it; nothing reaches the browser. Installation tokens are cached in memory only and never stored or logged.
* **Connect flow:** `GET /v1/github` returns an install URL with an HMAC-signed `state` bound to the account (30-minute
  expiry). GitHub redirects to `/github/callback` with a user authorization `code`. The backend verifies the state,
  exchanges the code for a user token, asks GitHub which installations of this App that user can access
  (`GET /user/installations`) and claims only those; the user token is discarded immediately. A conditional write on
  `GHINST#<id>` makes each installation belong to exactly one account.
* Users then choose which repositories to **track** (per-account limit `PML_MAX_REPOSITORIES_PER_ACCOUNT`). Only
  tracked repositories are synchronised.
* **Webhooks** are the incremental sync: `POST /v1/github/webhook` verifies `X-Hub-Signature-256` over the raw body in
  constant time, compacts the payload and queues it; it has no database access and never calls GitHub. The GitHub
  processor resolves the account from the installation id and drops anything it cannot attribute to a tracked
  repository of that installation. Deliveries are de-duplicated by delivery id; entity writes are version-guarded.
* **Reconciliation** repairs missed deliveries: an EventBridge rule (every `PML_GITHUB_RECONCILE_HOURS`, default 6)
  queues a bounded sync of every tracked repository, spread over up to 15 minutes. Initial sync and manual *Refresh*
  (60-second cooldown) use the same job. Rate-limited jobs are re-queued with a delay.
* GitHub work uses its own SQS queue and DLQ so GitHub bursts never delay agent reports.
* Untracking, disconnecting or GitHub revoking access marks the repository revoked/untracked and purges its
  synchronised data.

## Consequences
+ Read-only, least-privilege access with short-lived tokens; no user GitHub credentials are stored.
+ Data stays fresh from webhooks without polling, and the schedule bounds staleness when deliveries are lost.
− The owner must register the App and fill in the secret after the first deploy; until then the GitHub page shows
  "not configured".
− A GitHub App has a single webhook URL, so only one deployment (normally production) receives webhooks for a given
  App; other environments rely on reconciliation and manual refresh, or need their own App.
− Synchronised data is bounded (recent items only) and eventually consistent; mergeability and checks may be unknown.
