# Testing with a real GitHub App (manual procedure)

> **Status: this procedure has NOT yet been performed.** All automated tests (`backend/tests/test_github.py`,
> `test_webhooks.py`, `test_app_auth.py`, frontend tests) run against the offline fake GitHub
> (`backend/tests/fake_github.py`); no automated test talks to github.com or AWS. The steps below are the owner's
> checklist for the first end-to-end test against real GitHub in a **development** environment. Record the date,
> environment and result of each step when it is run.

Never use the production App, production secret or a repository with real data for this.

## Prerequisites

* A deployed non-production environment (Amplify branch or sandbox) with its stack outputs `GitHubWebhookUrl`,
  `GitHubAppSecretArn`, `GitHubQueueUrl`, `GitHubDeadLetterQueueUrl`.
* A signed-in dashboard account in that environment, plus a **second** account for the isolation check.
* A GitHub account you control (personal, or a throwaway organization) and AWS CLI access to the environment.

## 1. Create a dev App

Follow [github-app-setup.md](github-app-setup.md) with:

* Name e.g. `PJS Midnight Labs (dev-<branch>)`, *Only on this account*.
* Callback `<branch origin>/github/callback`; OAuth during installation **enabled**.
* Webhook URL / secret from this environment's outputs / secret.
* Exactly the read-only permissions and events listed there.

Store the credentials in this environment's secret, wait 5 minutes.

| Check | Expected |
| --- | --- |
| `GET /v1/github` | `configured: true`, `webhooks_enabled: true`, `install_url` points at the dev App |
| App → *Advanced* → *Recent Deliveries* → redeliver `ping` | `200`, `{"status": "pong"}` |

## 2. Sandbox repository

Create a private repository (e.g. `<you>/pml-sandbox`) with a README, one GitHub Actions workflow (e.g. a job that
runs `exit 0`) and a second branch. Create one issue.

## 3. Install and connect

1. Dashboard → *GitHub* → *Connect GitHub*. Install the App on **only** the sandbox repository.
2. GitHub returns to `/github/callback`.

| Check | Expected |
| --- | --- |
| Callback page | "Connected 1 GitHub installation(s)…" |
| *GitHub* page | Connection listed with `active` status and read-only permissions |
| Available repositories | Only `pml-sandbox` |
| Activity / Audit | `github.installation.connected` activity; `github.installation_connected` audit |
| Browser dev tools | No GitHub token in responses, storage or URLs other than the one-time `code`/`state` |
| Replay the same callback URL | Rejected (`github_oauth_failed`: the code is single-use) |
| Open the callback URL signed in as the second account | `invalid_state` |

## 4. Track and initial sync

Track `pml-sandbox`.

| Check | Expected |
| --- | --- |
| Repository status | `queued` → `ok` within a minute; `last_synced_at` set |
| Repository pages | Branches (default first), commits, the issue, workflows/runs, contributors |
| *Refresh* twice quickly | Second request rejected with the 60 s cooldown message |
| `github-processor` logs | `github message processed` with `outcome: synced:…`; no tokens or payloads |

## 5. Webhook events

Perform each action on GitHub and check the dashboard (allow a few seconds):

| Action | Expected in dashboard / activity |
| --- | --- |
| Push a commit to a branch | Branch head updated, commit listed, activity "pushed 1 commit to …" |
| Create and delete a branch | Branch appears; then disappears, activity "Branch … deleted" |
| Open a PR | PR listed as open, activity "PR #n opened" |
| Workflow runs on the PR | Run listed; activity on completion with its conclusion |
| Make a check fail (e.g. `exit 1`) | PR checks state shows failure; activity "Check … failure" |
| Approve or request changes (second GitHub user if available) | PR review state updated |
| Comment on the issue; close it | Comment activity; issue `closed` |
| Merge the PR | Activity "PR #n merged" |
| Publish a release | Release listed; activity "Release … published" |
| App → *Recent Deliveries* → *Redeliver* any of the above | `202`; no duplicate activity event (outcome `duplicate`) |
| Send a request with a wrong signature (e.g. `curl` with `X-Hub-Signature-256: sha256=00`) | `401`; `webhook signature invalid` log line without headers/payload |

## 6. Agent correlation

Send an agent report with `git.repository = "<you>/pml-sandbox"`, `git.branch` of an open PR and its head
`git.commit_sha`. The agent page should show repository/branch/commit `explicit` and the PR `derived`. A report with
an unpushed SHA shows `not_found`; one with an untracked repository shows `not_connected`.

## 7. Isolation

Signed in as the second account:

* `GET /v1/github/repositories?scope=all` is empty; `GET /v1/github/repositories/<sandbox repo id>` returns 404.
* Connecting the same installation (if that GitHub user can access it) is refused: "already connected to another
  account".

## 8. Revoke and verify cleanup

1. On GitHub, remove `pml-sandbox` from the installation → activity "Access to … was removed"; repository shows
   `revoked`; its branches/commits/PRs are purged.
2. Re-add it and track again → full resync.
3. Suspend, then unsuspend the installation → status `suspended` then `active`.
4. Uninstall the App → activity "GitHub App was uninstalled"; installation `revoked`; all its repositories revoked and
   purged; further deliveries for that installation are `ignored`.
5. Dashboard disconnect path: reinstall, connect, then *Disconnect* → installation `disconnected`, data purged, the
   App still installed on GitHub until you uninstall it there.

| Final check | Expected |
| --- | --- |
| GitHub DLQ | Empty; `github-dlq-not-empty` not in alarm |
| `github-webhook-signature-failures` | Only the deliberate failure from step 5 |
| Activity / Audit | Every step above recorded; no secrets in any text |

## 9. Clean up

Delete the dev App (or its private keys and client secrets), the sandbox repository and, if no longer needed, the
environment. Record results and any discrepancies in the release notes before marking this procedure as performed.
