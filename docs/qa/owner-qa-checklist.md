# Owner QA checklist (run after an authorized deployment)

Environment: ________  Date: ________  Amplify URL: ____________________

## Accounts
- [ ] Sign up with a new e-mail → confirmation code e-mail arrives → confirm → signed in
- [ ] Sign in with an unconfirmed account redirects to the confirmation page; *Resend code* works
- [ ] Wrong password shows a generic error; forgot/reset password works end to end
- [ ] Refresh the browser on `/agents` → still signed in, page loads (SPA rewrite OK)
- [ ] Leave a tab open > 1 hour → data keeps refreshing (silent token refresh)
- [ ] Sign out → protected pages redirect to sign-in
- [ ] Settings: change display name, date format, freshness threshold; change password

## API keys
- [ ] Create a key → full key shown once with copy button; closing the dialog hides it forever
- [ ] Key list shows only prefix, name, status, created, last used
- [ ] Rotate with grace period → old key works until expiry, new key works
- [ ] Revoke → next report with that key returns 401

## Reporting
- [ ] Integration page curl example (with your key) returns 202 + `message_id`
- [ ] Agent appears on Dashboard/Agents within ~10 s; Dashboard auto-refreshes (60 s) without reload
- [ ] Missing key → 401; invalid JSON → 400; missing `message` → 422; 40 KB body → 413
- [ ] `data` with nested objects/arrays renders in the JSON viewer; `<script>alert(1)</script>` shows as text
- [ ] Python SDK example works with `PML_API_URL`/`PML_API_KEY`

## Exploring
- [ ] Agents: search, status/project filters, sort; filters survive refresh and back button
- [ ] Agent details: latest message/data, history with date range, pagination
- [ ] Messages: text search, agent filter, load more; message detail view
- [ ] Mobile phone: navigation menu, tables/cards readable

## Isolation (two accounts)
- [ ] Account B sees none of account A's agents/messages/keys
- [ ] Opening account A's agent/message URL while signed in as B → "not found"

## Operations
- [ ] SNS alarm e-mail subscription confirmed
- [ ] CloudWatch logs contain no API keys or tokens (search for `pml_live_` and `eyJ`)
- [ ] Legacy S3 bucket objects unchanged (object count/last-modified as before)
- [ ] AWS Budget alert configured

<a id="v02"></a>
## v0.2 — Projects, GitHub, heartbeats, activity (not yet performed)

None of these checks have been performed against a live deployment or the real GitHub yet. Prerequisites: v0.2 is
deployed by Amplify from `main`, the GitHub App is registered and its secret filled in
([GitHub App setup](../github/github-app-setup.md)), you have a test GitHub account/organisation with at least two
repositories, and an API key.

Environment: ________  Date: ________  GitHub App: ____________  Tester: ________

### Deployment
- [ ] Amplify build for `main` succeeded (Backend and Frontend phases)
- [ ] CloudFormation `pml` stack outputs include `PlatformTableName`, `GitHubQueueUrl`, `GitHubAppSecretArn`, `GitHubWebhookUrl`
- [ ] `pml-platform` has deletion protection and PITR; the four original tables are unchanged (item counts as before)
- [ ] Existing agents, messages and API keys still show correctly; a v0.1-style report (`agent`, `message`, `data`) returns 202

### Projects
- [ ] Create a project → URL `/projects/prj_…`, status *Planning*; a second project with the same name (any case) is rejected
- [ ] Edit description, owner, branches and URLs; invalid URL/branch shows a field error
- [ ] Change status through every value; each change appears in Activity and in the Settings audit log
- [ ] Send a report with `status: failed` and a failing build → project status does **not** change
- [ ] Every tab loads: Overview, Agents, Repositories, Branches, Pull Requests, Issues, Builds, Activity, Settings; tab URLs survive refresh
- [ ] Projects list: search, status filter, sort; archive a project → hidden from the list, shown with the archived toggle; restore by changing status
- [ ] Project settings: thresholds outside their ranges and offline < warning are rejected

### GitHub
- [ ] Before the secret is filled in, the GitHub page shows "GitHub App not configured"
- [ ] *Connect GitHub* → GitHub install page → back on `/github/callback` → "Connected 1 GitHub installation"
- [ ] Repeat with an expired/tampered `state` (edit the callback URL) → rejected
- [ ] A second Midnight Labs account cannot claim the same installation ("already connected to another account")
- [ ] Track a repository → status reaches *Synced*; branches, commits, PRs, issues, builds, releases, contributors and workflows tabs show data
- [ ] Repository limit: tracking beyond `PML_MAX_REPOSITORIES_PER_ACCOUNT` is refused
- [ ] Push a commit, open/merge a PR, open/close an issue, run a workflow → changes appear without *Refresh* (webhook) within a minute
- [ ] GitHub App settings → *Recent deliveries*: deliveries return 2xx; a redelivery does not duplicate activity
- [ ] *Refresh* twice within 60 s → second request is refused with a cooldown message
- [ ] Wait for the reconcile schedule (default every 6 h) → the GitHub reconcile Lambda logs "reconciliation queued"
- [ ] PR without check runs shows *Checks unknown* (never passing); mergeability unknown is shown as unknown
- [ ] Remove a repository from the installation on GitHub → it moves to *Access removed* and its data disappears
- [ ] Untrack a repository → its synchronised data is purged
- [ ] Disconnect the installation → repositories revoked, activity shows the disconnect; uninstalling the App on GitHub has the same effect
- [ ] Link/unlink repositories on a project (Settings tab); Branches/PRs/Issues/Builds tabs follow

### Agents, heartbeats and connectivity
- [ ] Report with `status: working`, `git.repository` (tracked), `git.branch` with an open PR → agent detail shows *Reported: working*, the PR and the branch
- [ ] Send `{"agent": "...", "event": "heartbeat"}` every minute → connectivity *Online*; no new rows in the message history
- [ ] Stop heartbeats → *Late* after the warning threshold (default 5 min), *Offline* after the offline threshold (default 15 min); effective status becomes *Offline* and a `heartbeat_lost` warning appears
- [ ] Resume heartbeats → *Online*; one "sending heartbeats again" event (visible only with *Show heartbeats*)
- [ ] Change the heartbeat thresholds in Settings → connectivity updates on the next refresh
- [ ] Free-text status (e.g. `in_progress`, `done`, `something-else`) maps to Working / Completed / Unknown and the original text is shown
- [ ] `session_id` + `execution.started_at` → an execution appears on the agent detail page
- [ ] `project_id` in a report → agent appears on that project's Agents tab; a project-scoped API key used with another `project_id` → 403
- [ ] Agents list filters: project, effective status, connectivity, reported status; filters survive refresh

### Correlation warnings
- [ ] Completed with a commit SHA that was never pushed → `completed_without_push`
- [ ] Completed while its PR has failing checks → `status_inconsistent`; working while its PR is merged → `status_inconsistent`
- [ ] Repository not tracked → `repository_not_connected`; no repository reported → `insufficient_information`
- [ ] `blocked` / `failed` reports → `agent_blocked` / `agent_failed`
- [ ] Open PR with failing checks, conflicts, requested changes, waiting for review > 24 h → the matching `pr_*` warning, once per PR
- [ ] Branch with an open PR and no commits for 7 days → `branch_inactive`
- [ ] Two agents with similar names but no git fields are **not** linked to any repository
- [ ] Dashboard filters (project, repository, agent) narrow tiles, *Needs attention*, builds and recent activity

### Activity and audit
- [ ] Activity shows agent, GitHub and project events newest first; each filter (dates, project, repository, agent, category, severity, text) works and is kept in the URL
- [ ] Heartbeat events are hidden until *Show heartbeats* is checked
- [ ] Next/Previous pagination with > 25 events; no duplicates or gaps between pages
- [ ] *Details* expands and shows the event data as text; GitHub links open github.com in a new tab
- [ ] Settings → Audit log lists project and GitHub changes with actor and time, newest first, paginated

### Mobile (phone width)
- [ ] Menu reaches Dashboard, Projects, Agents, GitHub, Activity, Settings; no horizontal page scrolling
- [ ] Project and repository tabs scroll horizontally; tables are readable; activity filters wrap
- [ ] GitHub connect flow completes on a phone browser

### Security spot checks
- [ ] Unsigned or wrongly signed `POST /v1/github/webhook` → 401; the signature-failure alarm fires after > 10 in 5 minutes
- [ ] Webhook for an installation not connected to any account → acknowledged, nothing stored
- [ ] Account B cannot open account A's project, repository, PR or activity URLs (not found) and sees none of A's data
- [ ] Browser dev tools: no GitHub token, private key, client secret or webhook secret in any response, local storage or `amplify_outputs.json`
- [ ] GitHub titles/commit messages containing `<script>` render as text
- [ ] CloudWatch logs of the GitHub Lambdas contain no tokens, secrets or webhook payloads
- [ ] GitHub App permissions on github.com are read-only
- [ ] GitHub alarms (DLQ, queue age, errors, signature failures) are subscribed to the SNS topic
