# GitHub App setup

v0.2 reads GitHub data through a **GitHub App** registered by the platform owner. Users never create personal access
tokens; they install the App on the accounts/organizations they choose and pick repositories in the dashboard. Every
GitHub request the platform makes is read-only.

Until the App is registered and its credentials are stored, the dashboard shows "GitHub App not configured" and
everything else (agents, projects, activity) works normally.

> One GitHub App per deployment. Each Amplify environment has its own API URL, webhook secret and Secrets Manager
> secret, and a GitHub App has exactly one webhook URL. Register a separate App for production and for every
> development branch/sandbox you want to test (see [Dev vs prod](#dev-vs-prod-apps)).

## 0. Deploy first

Deploy the backend (Amplify build of the branch) before registering the App.

> **Shortcut:** the help page at `/docs/github-integration` on your deployed site (and the GitHub page while the
> App is not configured) shows the exact **Homepage URL**, **Callback URL** and **Webhook URL** for that
> deployment, each with a copy button. Open it on the domain users will sign in from.

The deployment creates:

| Value | Where to find it |
| --- | --- |
| Webhook URL (`<api>/v1/github/webhook`) | `custom.pml.github_webhook_url` in `frontend/amplify_outputs.json`, or the `GitHubWebhookUrl` output of the `pml` nested stack (CloudFormation console) |
| Secrets Manager secret | Production: `pjsmidnightlabs/prod/github-app`. Other branches/sandboxes: generated name, see the `GitHubAppSecretArn` stack output |
| Webhook secret | The `webhook_secret` key inside that secret (48 random alphanumeric characters generated at deploy time) |
| App origin | The website origin, e.g. `https://<branch>.<amplify-app-id>.amplifyapp.com` or your custom domain |

Read the generated webhook secret (you paste it into GitHub in step 1; do not store it anywhere else):

```bash
SECRET_ID=pjsmidnightlabs/prod/github-app   # or the GitHubAppSecretArn output for non-prod
aws secretsmanager get-secret-value --secret-id "$SECRET_ID" \
  --query SecretString --output text | jq -r .webhook_secret
```

## 1. Register the App

GitHub → *Settings* (personal account or organization) → *Developer settings* → *GitHub Apps* → *New GitHub App*.

| Field | Value |
| --- | --- |
| GitHub App name | e.g. `PJS Midnight Labs` (prod) / `PJS Midnight Labs (dev)`. The URL slug GitHub derives from it is the `app_slug` |
| Homepage URL | `<app origin>` |
| Callback URL | `<app origin>/github/callback`. Add one entry per origin users connect from (custom domain, Amplify domain; `http://localhost:5173/github/callback` only for a dev App) |
| Expire user authorization tokens | Either. The user token is used once during connect and discarded |
| **Request user authorization (OAuth) during installation** | **Enabled — required.** The connect flow needs the OAuth `code` GitHub sends back with the installation (see below) |
| Enable Device Flow | Disabled |
| Setup URL | Leave empty. GitHub disables it when OAuth during installation is enabled; users return to the Callback URL |
| Redirect on update | Optional. If enabled, users who change the installation on GitHub return to `/github/callback`; re-connecting an installation the same account already owns is harmless |
| Webhook → Active | Enabled |
| Webhook URL | The webhook URL from step 0 |
| Webhook secret | The `webhook_secret` from step 0 (exact value) |
| SSL verification | Enabled |
| Where can this GitHub App be installed? | *Only on this account* for a private/dev App; *Any account* if other users connect their own accounts/organizations |

Why OAuth during installation is required: `POST /v1/github/installations` (called by `/github/callback`) requires a
`code`, exchanges it for a user token, and accepts only installations of this App that `GET /user/installations`
returns for that user. Without the code nobody could prove they control an installation id. The code and user token
are never stored. The callback also needs GitHub to pass back the `state` parameter of the install URL.

### Repository permissions (all read-only)

Derived from the REST endpoints in `backend/github/sync.py` / `service.py` and the webhook handlers in
`backend/github/events.py`. Grant **nothing else**; no write permission is used anywhere.

| Permission | Access | Used for |
| --- | --- | --- |
| Metadata | Read-only (mandatory) | `GET /repos/{repo}`, `/contributors`, `/installation/repositories`; `repository` events |
| Contents | Read-only | `/branches`, `/commits`, `/commits/{sha}`, `/releases`, `/tags`; `push`, `create`, `delete`, `release` events |
| Pull requests | Read-only | `/pulls`, `/pulls/{n}`, `/pulls/{n}/reviews`; `pull_request`, `pull_request_review` events |
| Issues | Read-only | `/issues`; `issues`, `issue_comment` events |
| Checks | Read-only | `/commits/{sha}/check-runs`; `check_run`, `check_suite` events |
| Actions | Read-only | `/actions/workflows`, `/actions/runs`; `workflow_run` events (a 404 here is tolerated and shown as no runs) |

Organization permissions and account permissions: **none**.

### Webhook events to subscribe

Exactly the allow-list in `backend/github/webhook.py` (`SUPPORTED_EVENTS`); anything else is answered `202 ignored`.

| Event | Handler effect |
| --- | --- |
| Push | Branch head/commits/tags; activity "pushed N commits" |
| Pull request | PR state; activity for opened/closed/merged/reopened/ready/draft/review requested |
| Pull request review | Review state (submitted/edited/dismissed) |
| Issues | Issue state; activity for opened/closed/reopened |
| Issue comment | Activity for new comments (debug severity) |
| Workflow run | Run status; activity when completed |
| Check run | Check status; activity for failed checks |
| Check suite | Suite status |
| Release | Releases; activity when published |
| Create / Delete | Branches and tags |
| Repository | Rename/archive/transfer/visibility; `deleted` revokes the repository |

`installation` and `installation_repositories` are delivered to every App automatically (no checkbox). The platform
uses them for uninstall, suspend/unsuspend, permission acceptance and repositories added/removed.

Create the App.

## 2. Collect credentials

On the App's settings page:

| Secret key | Where |
| --- | --- |
| `app_id` | *App ID* (numeric) |
| `app_slug` | The last path segment of the public page `https://github.com/apps/<app_slug>` |
| `client_id` | *Client ID* (`Iv…`). Also used as the JWT issuer |
| `client_secret` | *Generate a new client secret* (shown once) |
| `private_key` | *Private keys → Generate a private key* (downloads a `.pem`) |

Key requirements (`backend/github/app_auth.py`): RSA, at least 2048 bits, PKCS#1 (`BEGIN RSA PRIVATE KEY`, what
GitHub generates) or unencrypted PKCS#8 (`BEGIN PRIVATE KEY`). Newlines may be real newlines or `\n` escapes.

## 3. Store them in Secrets Manager

The secret is a JSON object. Keys read by `backend/github/config.py`:

```json
{
  "app_id": "<APP_ID>",
  "app_slug": "<app-slug>",
  "client_id": "<CLIENT_ID>",
  "client_secret": "<CLIENT_SECRET>",
  "private_key": "-----BEGIN RSA PRIVATE KEY-----\n<...>\n-----END RSA PRIVATE KEY-----\n",
  "webhook_secret": "<generated at deploy; keep as is>",
  "state_secret": "<optional, see below>"
}
```

* `app_id`, `app_slug`, `client_id`, `client_secret`, `private_key` are all required for `configured: true`.
* `webhook_secret` must be at least 16 characters, otherwise webhooks are disabled (`webhooks_enabled: false`, the
  webhook endpoint answers 503).
* `state_secret` (optional, recommended) signs the OAuth `state`. When absent, the `webhook_secret` (or, failing that,
  the `client_secret`) is not used directly: a separate signing key is derived from it (HMAC with a fixed label), so
  no key serves two purposes. Rotating the webhook secret still invalidates in-progress connections in that case.

Merge the values into the existing secret without putting them in shell history or on disk longer than needed:

```bash
SECRET_ID=pjsmidnightlabs/prod/github-app
umask 077; WORK=$(mktemp -d)
aws secretsmanager get-secret-value --secret-id "$SECRET_ID" --query SecretString --output text > "$WORK/current.json"
read -rs -p 'Client secret: ' CLIENT_SECRET; echo
jq --arg app_id '<APP_ID>' --arg app_slug '<app-slug>' --arg client_id '<CLIENT_ID>' \
   --arg client_secret "$CLIENT_SECRET" --rawfile private_key ./<downloaded>.private-key.pem \
   --arg state_secret "$(openssl rand -hex 32)" \
   '. + {app_id:$app_id, app_slug:$app_slug, client_id:$client_id, client_secret:$client_secret,
         private_key:$private_key, state_secret:$state_secret}' \
   "$WORK/current.json" > "$WORK/new.json"
aws secretsmanager put-secret-value --secret-id "$SECRET_ID" --secret-string "file://$WORK/new.json"
rm -rf "$WORK"; unset CLIENT_SECRET
```

Then delete the downloaded `.pem` (GitHub keeps only the public part; generate a new key if you ever need one).

Lambdas cache the secret for **5 minutes** per execution environment, so changes take up to 5 minutes to apply. A
failed Secrets Manager read is treated as "not configured" and retried after about 30 seconds. A `private_key` that
does not parse is reported as unusable: `GET /v1/github` returns `configured: false` with a `setup_hint` naming
`private_key`, and connect links are not offered.

## 4. Verify

1. `GET /v1/github` (dashboard API, signed in) — or open the dashboard's GitHub page:

   ```json
   { "configured": true, "webhooks_enabled": true, "app_slug": "<app-slug>",
     "install_url": "https://github.com/apps/<app-slug>/installations/new?state=…",
     "authorize_url": "https://github.com/login/oauth/authorize?…", "installations": [] }
   ```

   While anything required is missing, `configured` is `false`, the URLs are `null` and `setup_hint` points back to
   this document. The response never contains credentials.
2. GitHub → App settings → *Advanced* → *Recent Deliveries*: the `ping` sent when the App was created (or a
   *Redeliver*) should show `200` with `{"success": true, "status": "pong"}`. `401` means the webhook secret in GitHub
   and in Secrets Manager differ; `503` means `webhook_secret` is missing/too short.
3. Run the manual procedure in [testing-with-a-real-github-app.md](testing-with-a-real-github-app.md).

## Connect flow (what users see)

1. *GitHub → Connect GitHub* opens `install_url` (contains a `state` HMAC-signed with the server secret, bound to the
   caller's account, valid 30 minutes).
2. The user installs the App and selects repositories; GitHub redirects to `/github/callback?code=…&state=…&installation_id=…&setup_action=…`.
3. The callback page posts these to `POST /v1/github/installations`. The backend verifies the state, exchanges the
   code, lists the user's installations of this App and records ownership with a conditional write
   (`GHINST#<id>` → one account). The browser never receives a GitHub token.
4. The user chooses repositories to track; each is synced through the API, then kept current by webhooks.

If an organization requires owner approval, GitHub returns with `setup_action=request` and no code; the page says
approval is pending. After approval, start *Connect GitHub* again with a GitHub user that can access the installation.

## Rotation

| Credential | Procedure | Impact |
| --- | --- | --- |
| Private key | Generate a second key in GitHub → update `private_key` → wait ≥ 5 min → delete the old key in GitHub | None. Cached installation tokens (≤ 1 h) stay valid until they expire |
| Client secret | Generate a new client secret in GitHub → update `client_secret` → wait ≥ 5 min → delete the old one | None if done in this order. If `state_secret` and `webhook_secret` are both empty it also signs `state` |
| Webhook secret | Generate (`openssl rand -hex 32`) → update `webhook_secret` → immediately set the same value in the App's webhook settings | GitHub holds a single secret, so deliveries fail with 401 for up to ~5 min (cache). Redeliver them from *Recent Deliveries*; reconciliation repairs anything missed. Without `state_secret`, open connect links stop working |
| `state_secret` | Replace with a new random value | Connect links issued in the last 30 min fail with `invalid_state`; users start again |

Rotate immediately if a credential may have leaked. Updating the secret is the only change needed; no redeploy.

## Uninstall and revocation

| Trigger | Platform behaviour |
| --- | --- |
| App uninstalled on GitHub (`installation.deleted`) | Installation marked `revoked`, ownership record deleted, every repository of that installation set to `access: revoked`, untracked, and purge jobs queued; activity "GitHub App was uninstalled" |
| Repositories removed from the installation (`installation_repositories.removed`) | Those repositories are revoked and purged; activity "Access to … was removed" |
| Repository deleted (`repository.deleted`) | Repository revoked and purged |
| Installation suspended / unsuspended | Status `suspended` (syncs skipped) / `active` again |
| Webhook missed | *Refresh* on the installation (`POST /v1/github/installations/{id}/refresh`) revokes repositories no longer returned by GitHub; a sync that gets 404 revokes the repository |
| User disconnects in the dashboard (`DELETE /v1/github/installations/{id}`) | Ownership released, installation `disconnected`, repositories revoked and synchronized data purged. **The App stays installed on GitHub** — uninstall it there to remove GitHub-side access |
| User untracks a repository | Synchronized data purged; repository stays available to track again |

Purges delete the repository's synchronized partition (branches, commits, PRs, issues, runs, checks, releases, tags,
contributors). Activity events and audit records are kept until their own retention expires.

## Dev vs prod apps

| | Production | Development / branch |
| --- | --- | --- |
| App | Its own App (e.g. `PJS Midnight Labs`) | A separate App per environment (e.g. `PJS Midnight Labs (dev)`), *Only on this account* |
| Callback | Production origin(s) | Branch origin; `http://localhost:5173/github/callback` if you run the site locally against that backend |
| Webhook URL / secret | Production stack output / secret | That environment's own output / secret |
| Secret name | `pjsmidnightlabs/prod/github-app` (retained on stack deletion) | Generated; deleted with the environment |
| Repositories | Real | A sandbox repository only |

Never reuse the production private key or secrets in another environment. Local development (`scripts/local_api.py`)
does not need any App: it uses the offline fake GitHub and `GITHUB_APP_CONFIG`, which the backend honours only when
`PML_ENVIRONMENT` is `local` or `test`.
