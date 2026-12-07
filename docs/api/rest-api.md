# REST API

Machine-readable spec: [openapi.yaml](openapi.yaml). Example payloads: [sample-payloads.md](sample-payloads.md).
Entities and storage: [../architecture/entities.md](../architecture/entities.md). Base URL: the `ApiUrl` stack output
(`https://<id>.execute-api.<region>.amazonaws.com`).

## Authentication

| Route group | Credential |
| --- | --- |
| `POST /v1/report` | `X-API-Key: pml_live_<id>_<secret>` (ingestion only) |
| `POST /v1/github/webhook` | `X-Hub-Signature-256` HMAC of the raw body with the GitHub App webhook secret (no user credential) |
| Everything else (`/v1/account`, `/v1/dashboard`, `/v1/agents`, `/v1/messages`, `/v1/api-keys`, `/v1/overview`, `/v1/projects`, `/v1/activity`, `/v1/audit`, `/v1/github/*`) | `Authorization: Bearer <Cognito access token>` |

API keys never work on dashboard routes, and Cognito tokens never work on `/v1/report`.

## Reporting

```http
POST /v1/report
Content-Type: application/json
X-API-Key: pml_live_xxxx
Idempotency-Key: optional-unique-string        (optional, ≤ 128 chars, replay window 24 h)

{"agent": "Builder Agent", "message": "Started PJS-142", "status": "in_progress", "data": {"project": "PJS", "ticket": "PJS-142"}}
```

| Field | Required | Rules |
| --- | --- | --- |
| `agent` | yes | String, 1–128 chars after trimming, no control characters |
| `message` | yes, except heartbeats | String, 1–8,192 chars. Optional when `event` is `heartbeat` (defaults to `"Heartbeat"`) |
| `status` | no | String, 1–64 chars, no control characters. Becomes the agent's latest status and drives the status filter. Normalised to a canonical status (see below); the original text is kept |
| `data` | no | JSON object of arbitrary key/value pairs, depth ≤ 10. `data.project` drives the project filter; `data.status` is honoured only when no top-level `status` is sent (older clients) |
| `event` | no (v0.2) | `"message"` (default) or `"heartbeat"`. A heartbeat updates connectivity (`last_heartbeat_at`) and optional status/context but adds **no** message to the history |
| `project_id` | no (v0.2) | `prj_` + 26 lowercase alphanumerics. An existing project is linked to the agent automatically; unknown ids are ignored |
| `assignment` | no (v0.2) | String, 1–500 chars |
| `session_id` | no (v0.2) | 1–128 chars of `A-Z a-z 0-9 . _ : @ / -`. Groups reports into an execution |
| `host` | no (v0.2) | `{hostname?, os?}` — hostname must be a valid host name (≤ 253 chars); `os` ≤ 100 chars |
| `ai` | no (v0.2) | `{provider?, model?}` — `provider` ≤ 64 chars, `model` ≤ 128 chars |
| `git` | no (v0.2) | `{repository?, branch?, commit_sha?, pull_request?, issue?}` — `repository` is `owner/name` (a `https://github.com/` prefix and `.git` suffix are stripped); `branch` a valid branch name (`refs/heads/` stripped); `commit_sha` 7–40 hex chars (lower-cased); `pull_request`/`issue` positive integers (`"#42"` accepted) |
| `execution` | no (v0.2) | `{started_at?, completed_at?}` ISO-8601 timestamps; `completed_at` must not be earlier than `started_at` |
| `metadata` | no (v0.2) | Flat object, ≤ 50 keys; keys 1–64 of `A-Z a-z 0-9 _ . -`; values strings (≤ 500 chars), numbers, booleans or null |

Any other top-level field is rejected (`422`, "place custom values inside 'data'"). Unknown keys inside `host`, `ai`,
`git` and `execution` are rejected too. All v0.2 fields are optional, so v0.1 reports remain valid unchanged.

Canonical statuses: `unknown`, `online`, `offline`, `idle`, `assigned`, `working`, `testing`, `reviewing`, `blocked`,
`completed`, `failed`. Common synonyms are mapped (`in_progress`/`running` → `working`, `done`/`success` → `completed`,
`error` → `failed`, `waiting`/`paused` → `blocked`, `queued`/`pending` → `assigned` …); anything unrecognised becomes
`unknown`.

If the API key is scoped to a project (`project_id` on the key), the key's project is always applied; a report that
names a different `project_id` is rejected with `403 key_project_mismatch`.

`202 {"success": true, "message_id": "01J…", "status": "accepted"}` — the message is queued; it appears in the
dashboard a few seconds later. A replayed `Idempotency-Key` returns the original `message_id` with `"duplicate": true`.

| Status | `error.code` | Cause |
| --- | --- | --- |
| 400 | `invalid_json` | Body is not a JSON object / invalid JSON / NaN / not UTF-8 |
| 400 | `invalid_idempotency_key` | `Idempotency-Key` empty or longer than 128 chars |
| 401 | `unauthorized` | Missing, malformed, unknown, revoked or expired key (same message for all) |
| 403 | `account_suspended` / `account_unavailable` | Account suspended or missing |
| 403 | `key_project_mismatch` | Project-scoped key used with another `project_id` |
| 413 | `payload_too_large` | Body > 32 KiB |
| 415 | `unsupported_media_type` | Content-Type is not JSON |
| 422 | `validation_error` | Any field rule above violated (`error.details` lists `{field, issue}`) |
| 429 | `rate_limited` / `quota_exceeded` | Per-minute rate or daily quota (heartbeats count too); `Retry-After` header |
| 503 | `service_unavailable` | Temporary dependency failure; safe to retry |

## Dashboard API

JSON; success `{"success": true, "data": …, "pagination"?: {…}}`; errors `{"success": false, "error": {"code",
"message", "details"?}, "request_id"?}`.

### v0.1 routes

| Method & path | Description |
| --- | --- |
| `GET /v1/account` | Current account (id, email, display_name, preferences, limits, usage today) |
| `PATCH /v1/account` | Update `display_name`, `preferences.{freshness_minutes,timezone,date_format,heartbeat_warning_minutes,heartbeat_offline_minutes}` |
| `GET /v1/dashboard` | Totals (agents, active agents, messages today / 24 h, last report), recent messages, freshness |
| `GET /v1/agents` | `q`, `status`, `project`, `effective_status` (comma list), `connectivity`, `project_id`, `repository` (`owner/name`), `sort` (`last_reported`/`message_count`/`name`/`first_reported`/`last_seen`/`status`), `order`, `limit` (≤ 200), `cursor` |
| `GET /v1/agents/{agent_id}` | Agent details (latest message, latest data, counts, first/last report, v0.2 status and context — see below) |
| `GET /v1/agents/{agent_id}/messages` | Messages for one agent; `from`, `to` (ISO-8601), `q`, `status`, `project`, `order`, `limit`, `cursor` |
| `GET /v1/messages` | Account-wide messages; same filters plus `agent_id` |
| `GET /v1/messages/{message_id}` | One message with full data (v0.2 adds `session_id` and `git`) |
| `GET /v1/api-keys` | Keys (prefix, name, status, created, last used, expiry, `project_id`) — never secrets |
| `POST /v1/api-keys` | `{"name", "expires_at"?, "project_id"?}` → `201` with `api_key` shown once. `project_id` (v0.2) scopes the key to one of your projects |
| `POST /v1/api-keys/{key_id}/rotate` | `{"grace_period_minutes"?: 0-10080, "name"?, "expires_at"?}` → new key shown once (keeps the project scope) |
| `DELETE /v1/api-keys/{key_id}` | Revoke (immediate) |

v0.2 agent fields (every agent object): `agent_status` (canonical reported status or null), `connectivity`
(`online`/`late`/`offline`/`unknown`, from the last heartbeat or report against the account's
`heartbeat_warning_minutes` (default 5) and `heartbeat_offline_minutes` (default 15)), `effective_status` (`offline`
when silent past the offline threshold unless the reported status is `completed`/`failed`/`offline`; otherwise the
reported status, or `online`), `last_heartbeat_at`, `last_seen_at`, `project_id`, `assignment`, `session_id`, `host`,
`ai`, `git`, `execution`, `metadata`.

### Overview and agents (v0.2)

| Method & path | Query / body | Response `data` |
| --- | --- | --- |
| `GET /v1/overview` | `project_id`, `repo_id`, `agent_id` (all optional filters) | `generated_at`, `filters`, `totals` (projects, active_projects, connected_repositories, agents, agents_online/working/idle/blocked/offline/failed, open_pull_requests, pull_requests_awaiting_review, builds_passing/failing/other), `attention` (≤ 50 warnings, most severe first), `recent_activity` (10 events), `builds` (≤ 10 latest runs), `options` (projects, repositories, agents for filter pickers) |
| `GET /v1/agents/{agentId}/correlation` | — | `agent`, `correlation` (see below), `related_github_activity` (≤ 15 GitHub events for the agent's repository), `projects` (`{project_id, name, status}`) |
| `GET /v1/agents/{agentId}/executions` | — | `items`: up to 50 executions, most recently updated first (`execution_key`, `session_id`, `assignment`, `status`, `reported_status`, `started_at`, `completed_at`, `updated_at`, `last_message`, `hostname`, `project_ids`, `git`, `ai`) |

`correlation` = `{repository, branch, commit, pull_request, issue, workflow_runs (≤ 10), match, warnings, project_ids}`.
`match.<repository|branch|commit|pull_request|issue>` is one of `explicit` (reported and found in synchronised GitHub
data), `derived` (open PR found through the reported branch), `not_found`, `not_connected` (repository not tracked),
`not_reported`. Only identifiers the agent reported are used; agent names are never matched.

Warning object: `{code, severity (error|warning|info|debug), message, agent_id?, repo_id?, pr_number?, branch?, url?}`.
Codes: `heartbeat_lost`, `agent_blocked`, `agent_failed`, `insufficient_information`, `repository_not_connected`,
`completed_without_push`, `status_inconsistent`, `pr_checks_failing`, `pr_merge_conflicts`, `pr_awaiting_review`,
`pr_changes_requested`, `branch_inactive`. The overview, project overview and agent correlation endpoints drop `debug`
warnings and de-duplicate per subject. Agent pull-request warnings use the thresholds of the agent's project (its
reported `project_id`, else the first related project), falling back to the account defaults.

### Projects (v0.2)

| Method & path | Query / body | Response `data` |
| --- | --- | --- |
| `GET /v1/projects` | `status` (comma list), `include_archived` (`1`/`true`; ignored when `status` is set), `q` (name/description substring), `repo_id`, `agent_id`, `sort` (`name`/`updated`/`created`/`status`, default `updated`), `order`, `limit` (≤ 200, default 50), `cursor` | `{items: Project[], statuses: [...]}` + `pagination` (`limit`, `total`, `next_cursor`) |
| `POST /v1/projects` | Project fields (below); `name` required | `201` Project |
| `GET /v1/projects/{projectId}` | — | Project |
| `PATCH /v1/projects/{projectId}` | Any project field, plus optional `expected_version` (optimistic concurrency). `null`/`""` clears an optional field | Project (`version` incremented) |
| `POST /v1/projects/{projectId}/archive` | — | Project with `status: archived`, `archived_at` set |
| `GET /v1/projects/{projectId}/overview` | — | `project`, `settings` (effective), `repositories`, `agents` (each with `correlation`, `warnings`, `explicitly_linked`, connectivity re-computed with the project thresholds), `branches` (≤ 300), `pull_requests` (≤ 300), `issues` (≤ 300), `builds` (`passing`, `failing`, `other`, `latest`), `warnings` (≤ 100), `summary` (counts) |
| `PUT /v1/projects/{projectId}/repositories/{repoId}` | — | Project (repo must be tracked and accessible) |
| `DELETE /v1/projects/{projectId}/repositories/{repoId}` | — | Project |
| `PUT /v1/projects/{projectId}/agents/{agentId}` | — | Project |
| `DELETE /v1/projects/{projectId}/agents/{agentId}` | — | Project |

Project fields: `name` (1–100, unique per account, case-insensitive), `description` (≤ 5000, multi-line), `status`
(`planning` (default), `active_development`, `testing`, `ready_for_release`, `production`, `on_hold`, `archived`),
`owner` (≤ 200; defaults to the creator), `default_development_branch`, `default_production_branch` (valid branch
names), `website_url`, `development_url`, `production_url` (http(s), ≤ 2048), `metadata` (≤ 50 keys; string/number
values ≤ 500 chars, stored as strings), `settings` (`heartbeat_warning_minutes` 1–1440, `heartbeat_offline_minutes`
1–10080 and ≥ warning, `branch_inactive_days` 1–365, `review_waiting_hours` 1–720). Read-only: `project_id`,
`account_id`, `repository_ids`, `agent_ids`, `created_at`, `updated_at`, `archived_at`, `created_by`, `version`.
Status is only ever changed by users. There is no delete route; archive instead.

| Status | `error.code` | Cause |
| --- | --- | --- |
| 400 | `invalid_status` / `invalid_sort` / `invalid_order` / `invalid_limit` / `invalid_cursor` | Bad list query |
| 403 | `account_suspended` | Write on a suspended account |
| 404 | `not_found` | Unknown project, repository, agent, or (unlink) not linked |
| 409 | `duplicate_name` | Another project already has this name |
| 409 | `project_limit` | Account project limit reached (default 200) |
| 409 | `version_conflict` | `expected_version` stale or concurrent update |
| 409 | `association_limit` | > 50 repositories or > 200 agents on one project |
| 409 | `repository_not_tracked` | Linking a repository that is not tracked or whose access was revoked |
| 422 | `validation_error` | Field rules / unknown or read-only fields |

### Activity and audit (v0.2)

| Method & path | Query | Response `data` |
| --- | --- | --- |
| `GET /v1/activity` | `from`, `to` (ISO-8601), `q` (≤ 200; title/summary/agent/repo/actor substring), `type` (comma list of type prefixes, ≤ 10), `category` (`agent`, `github`, `project`, `system`, `qa`, `deployment`, `ai`, `trello`), `severity` (`debug`, `info`, `success`, `warning`, `error`), `project_id`, `repo_id`, `agent_id`, `include_heartbeats` (`1`/`true`), `limit` (≤ 200, default 50), `cursor` | `{items: ActivityEvent[]}` newest first + `pagination` (`limit`, `next_cursor`, `scan_complete`) |
| `GET /v1/audit` | `limit` (≤ 200, default 50), `cursor` | `{items: [{event_id, occurred_at, actor, action, target_type, target_id, details}]}` newest first |

`agent.heartbeat` events are excluded unless `include_heartbeats` is set or `type` includes `agent.heartbeat`. Filtered
activity queries read at most 10 pages per request; a page may hold fewer than `limit` items while `next_cursor` is set.
Errors: `400 invalid_date`, `invalid_query`, `invalid_category`, `invalid_severity`, `invalid_cursor`, `invalid_limit`.

### GitHub (v0.2, read-only GitHub App)

| Method & path | Query / body | Response `data` |
| --- | --- | --- |
| `GET /v1/github` | — | `{configured, webhooks_enabled, app_slug, installations[], install_url, authorize_url, setup_hint?}`. URLs carry a signed `state` (valid 30 min) bound to the account; null when the App is not configured |
| `POST /v1/github/installations` | `{"code", "state", "installation_id"?, "setup_action"?}` from the GitHub callback | `201 {connected: [ids], skipped: [{installation_id, reason}], installations[]}` |
| `DELETE /v1/github/installations/{installationId}` | — | `{installation_id, status: "disconnected", repositories_revoked}`; synchronised data of its repositories is purged asynchronously |
| `POST /v1/github/installations/{installationId}/refresh` | — | `{items: Repository[]}` — re-reads the repositories the installation can access (missing ones are revoked) |
| `GET /v1/github/repositories` | `scope` (`tracked` (default), `available`, `all`), `q` | `{items: Repository[]}` sorted by `full_name` |
| `POST /v1/github/repositories` | `{"repo_ids": ["123", …]}` (1–50) | `202 {tracked: [ids]}` — already-tracked ids are skipped; an initial sync is queued |
| `GET /v1/github/repositories/{repoId}` | — | Repository + `counts` (branches, open/draft/closed pull requests, open/closed issues) + `latest_run` |
| `DELETE /v1/github/repositories/{repoId}` | — | Repository with `tracked: false`; its synchronised data is purged asynchronously |
| `POST /v1/github/repositories/{repoId}/sync` | — | `202` Repository with `sync_status: "queued"` (at most once per 60 s) |
| `GET /v1/github/repositories/{repoId}/pulls/{number}` | — | Pull request with `checks` and `review` |
| `GET /v1/github/repositories/{repoId}/{resource}` | `resource` ∈ `branches`, `commits`, `pulls`, `issues`, `runs`, `checks`, `releases`, `tags`, `contributors`, `workflows`; `limit` (≤ 200, default 50), `cursor`; `state` (`open` (default for pulls/issues), `closed`, `all`); `branch` (commits, runs); `draft` (`true`/`false`, pulls); `status`, `conclusion` (runs); `sha` (checks, **required**, 7–40 hex) | `{items}` + `pagination` (`limit`, `total`, `next_cursor`). Open pulls include `checks`/`review`; others have them null |

Repository object: `repo_id` (string), `installation_id`, `full_name`, `name`, `owner`, `private`, `html_url`,
`description`, `default_branch`, `archived`, `language`, `pushed_at`, `tracked`, `access` (`active`/`revoked`),
`sync_status` (`never`, `queued`, `syncing`, `ok`, `error`, `rate_limited`, `revoked`), `last_synced_at`,
`last_sync_error`, `sync_retry_at`, `last_event_at`.

Pull request object: `number`, `title`, `state`, `draft`, `merged`, `merged_at`, `closed_at`, `created_at`,
`updated_at`, `author`, `head_ref`, `head_sha`, `base_ref`, `html_url`, `mergeable`, `mergeable_state`,
`requested_reviewers`, `labels`, `merge_state` (`conflicts`/`clean`/`blocked`/`behind`/`draft`/`unknown`), `checks`
(`{state: success|failure|pending|unknown, total, failed, pending, passed}`), `review` (`{decision:
approved|changes_requested|review_required, approvals, changes_requested, requested, reviews}`).

| Status | `error.code` | Cause |
| --- | --- | --- |
| 400 | `invalid_scope` / `invalid_state` / `invalid_sha` / `invalid_limit` / `invalid_cursor` | Bad query |
| 403 | `invalid_state` | Connect `state` missing, forged, expired or for another account |
| 403 | `github_oauth_failed` | GitHub rejected the authorization code |
| 403 | `installation_not_accessible` | The authorizing user cannot administer the requested installation |
| 404 | `not_found` | Unknown installation, repository, pull request or resource |
| 409 | `installation_claimed` | Requested installation already belongs to another account |
| 409 | `installation_inactive` | Refresh on a suspended/disconnected installation |
| 409 | `repository_inaccessible` | Tracking a repository without an active installation |
| 409 | `repository_limit` | Tracked repository limit (default 100) |
| 409 | `repository_not_tracked` | Sync of an untracked/revoked repository |
| 422 | `validation_error` | Body rules (`code`, `installation_id`, `repo_ids`) |
| 429 | `sync_cooldown` | Manual sync requested < 60 s ago; `Retry-After` |
| 502 | `github_error` | GitHub returned an error |
| 503 | `github_not_configured` / `github_rate_limited` / `github_unavailable` | App credentials missing; GitHub rate limit (`Retry-After`); GitHub queue not configured |

### GitHub webhook receiver

`POST /v1/github/webhook` — called by GitHub only. Headers: `X-GitHub-Event`, `X-GitHub-Delivery` (8–64 hex/`-`),
`X-Hub-Signature-256: sha256=<hex>`. The signature is checked in constant time over the raw body before parsing.
Handled events: `push`, `pull_request`, `pull_request_review`, `issues`, `issue_comment`, `workflow_run`, `check_run`,
`check_suite`, `release`, `create`, `delete`, `installation`, `installation_repositories`, `repository`.

| Status | Body | Meaning |
| --- | --- | --- |
| 200 | `{"success": true, "status": "pong"}` | `ping` event |
| 202 | `{"success": true, "status": "accepted"}` | Supported event queued for processing |
| 202 | `{"success": true, "status": "ignored"}` | Valid but unsupported event |
| 400 | `invalid_body` / `invalid_headers` / `invalid_json` | Missing body, bad event/delivery header, non-object JSON |
| 401 | `invalid_signature` | Missing or wrong signature |
| 413 | `payload_too_large` | Body > 5 MiB (configurable) |
| 503 | `service_unavailable` | Webhook secret not configured or dependency failure |

Deliveries are processed asynchronously and idempotently (by delivery id, kept 7 days). Deliveries for unknown
installations, untracked repositories or a repository owned by another installation are acknowledged and dropped.

## Pagination

Responses include `next_cursor` (null at the end). Pass it back unchanged as `cursor`. Cursors are opaque and only
valid for the caller's own account and for the endpoint that issued them. Filtered message and activity queries
examine a bounded number of pages per request, so a page may contain fewer items than `limit` while `next_cursor` is
still set (`search_scope` / `scan_complete` tell the UI).
