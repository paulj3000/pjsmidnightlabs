# REST API

Machine-readable spec: [openapi.yaml](openapi.yaml). Example payloads: [sample-payloads.md](sample-payloads.md).
Entities and storage: [../architecture/entities.md](../architecture/entities.md). Base URL: the `ApiUrl` stack output
(`https://<id>.execute-api.<region>.amazonaws.com`).

## Authentication

| Route group | Credential |
| --- | --- |
| `POST /v1/report` | `X-API-Key: pml_live_<id>_<secret>` (ingestion only) |
| `POST /v1/qa/reports`, `POST /v1/qa/reports/uploads` (v0.3) | The same `X-API-Key` (ingestion only) |
| `POST /v1/github/webhook` | `X-Hub-Signature-256` HMAC of the raw body with the GitHub App webhook secret (no user credential) |
| `POST /v1/orchestrator/register` (v0.5) | `Authorization: Bearer pmle_<token_id>_<secret>` (single-use enrollment token) + `X-PML-Request-Id`, `X-PML-Timestamp` |
| Other `/v1/orchestrator/*` (v0.5) | `Authorization: Bearer pmlh_<key_id>_<secret>` (host credential); mutating requests also `X-PML-Request-Id` (UUID) and `X-PML-Timestamp` (±300 s) |
| Everything else (`/v1/account`, `/v1/dashboard`, `/v1/agents`, `/v1/messages`, `/v1/api-keys`, `/v1/overview`, `/v1/projects`, `/v1/activity`, `/v1/audit`, `/v1/github/*`, v0.3: `/v1/qa/*` except the two ingestion routes, `/v1/notifications`, `/v1/realtime/ticket`) | `Authorization: Bearer <Cognito access token>` |

API keys never work on dashboard routes, and Cognito tokens never work on `/v1/report` or the QA ingestion routes.
Host credentials work only on `/v1/orchestrator/*`; reporting API keys, enrollment tokens (except on `register`) and
Cognito tokens are rejected there.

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

## QA Manager (v0.3)

Guides: [QA Manager overview](../qa-manager/overview.md). Field-level shapes: `frontend/src/types/qa.ts`; storage:
[database.md](../architecture/database.md). Every `{projectId}` must be a project of the signed-in account, otherwise
`404 not_found`. Writes on a suspended account answer `403 account_suspended`.

Conventions:

* Lists answer `{items}` + `pagination` (`limit`, `next_cursor`); pass `next_cursor` back as `cursor`.
* Versioned entities (settings, plans, cases, runs, executions, defects, regression rules, release candidates) accept
  `expected_version`; a stale value answers `409 version_conflict`.
* Field rule violations answer `422 validation_error` with `details: [{field, issue}]`; unknown fields are rejected.
* On `PATCH`, `null` clears an optional field.

### Automated ingestion (API key)

| Method & path | Body | Response |
| --- | --- | --- |
| `POST /v1/qa/reports` | JSON report (`suite` required; `results`, `suites`, `totals`, `junit_xml` or `upload_id`), optional `Idempotency-Key` header | `202 {"success": true, "report_id": "aqr_…", "status": "queued"}`; a replay adds `"duplicate": true` |
| `POST /v1/qa/reports/uploads` | `{"format"?: "json"\|"junit", "project_id"?, "content_length"?}` (≤ 4 KiB) | `201 {upload_id, project_id, max_bytes, upload: {url, fields, expires_at}}` |

* Inline bodies ≤ 200 KiB; uploaded reports ≤ 20 MiB. The upload grant is valid 10 minutes; the upload id must be used
  by one report within 24 hours.
* Unscoped keys must send `project_id`; a project-scoped key rejects any other project (`403 key_project_mismatch`).
* 60 requests per minute per key across both routes (`429 rate_limited`, `Retry-After`). Idempotency keys are kept
  24 hours in their own namespace.
* At most 5,000 results are stored per report (totals count all). Reports are kept 180 days.
* The outcome is `failed` when any result failed or errored, `passed` when at least one passed and none failed, else
  `no_tests`. It is computed from the results only, never from `workflow.conclusion`. Pass rate = passed ÷
  (total − skipped).

| Status | `error.code` | Cause |
| --- | --- | --- |
| 400 | `invalid_json` / `invalid_body` / `invalid_idempotency_key` / `upload_incomplete` | Malformed body or header; uploaded object missing or of the wrong size |
| 401 | `missing_api_key` / `invalid_api_key` / `api_key_revoked` / `api_key_expired` | Key problems |
| 403 | `key_project_mismatch` / `account_suspended` / `account_unavailable` | Scope or account state |
| 404 | `not_found` | Unknown project or upload |
| 409 | `upload_already_used` | The upload id was already used by a report |
| 413 | `payload_too_large` | Inline body > 200 KiB (use the upload flow) |
| 415 | `unsupported_media_type` | Content-Type is not JSON |
| 422 | `validation_error` | Field rules (see [automated-results.md](../qa-manager/automated-results.md)) |
| 429 | `rate_limited` | Over 60 requests per minute for the key |
| 503 | `service_unavailable` | Temporary dependency failure; safe to retry |

### Dashboard routes

| Method & path | Query / body | Response `data` |
| --- | --- | --- |
| `GET /v1/qa/overview` | `project_id`, `repository`, `subsystem`, `environment`, `release`, `test_type`, `severity`, `from`, `to` (window ≤ 366 days, default 30 days) | Account-wide QA overview |
| `GET /v1/qa/projects/{projectId}/summary` | — | Project QA summary |
| `GET /v1/qa/agents/{agentId}` | — | QA activity linked to the agent |
| `GET`, `PUT /v1/qa/projects/{projectId}/settings` | `require_verification_to_close`, `default_gates`, `evidence_retention_days`, `expected_version` | QA settings |
| `GET`, `POST /v1/qa/projects/{projectId}/plans` | List: `status` (comma list or `all`), `q`, `sort` (`updated`/`created`/`name`/`priority`), `limit` (≤ 100), `cursor`. Create: plan fields, `name` required | Plans / `201` plan |
| `GET`, `PATCH /v1/qa/projects/{projectId}/plans/{planId}` | Plan fields | Plan detail (cases, runs) / plan |
| `POST /v1/qa/projects/{projectId}/plans/{planId}/archive` | — | Plan |
| `POST /v1/qa/projects/{projectId}/plans/{planId}/duplicate` | — | `201` new plan (runs stay on the source) |
| `PUT /v1/qa/projects/{projectId}/plans/{planId}/cases` | `case_ids` (required), `pinned_versions`, `expected_version` | Plan detail |
| `GET`, `POST /v1/qa/projects/{projectId}/cases` | List: `status` (`active`/`archived`/`all`), `test_type`, `priority`, `q`, `tag`, `feature`, `sort` (`updated`/`created`/`title`/`priority`), `limit` (≤ 200), `cursor`. Create: case fields, `title` required | Cases / `201` case |
| `POST /v1/qa/projects/{projectId}/cases/import` | `{"format": "json"\|"csv", "content": "<document>"}` (≤ 1 MiB) | Import result (`created`, `updated`, `skipped`, `errors`, `case_ids`) |
| `GET /v1/qa/projects/{projectId}/cases/export` | `format` (`json` default, `csv`) | Export of the active cases |
| `GET`, `PATCH /v1/qa/projects/{projectId}/cases/{caseId}` | Case fields, `change_note` | Case (content changes create a new version) |
| `POST /v1/qa/projects/{projectId}/cases/{caseId}/archive` | — | Case |
| `GET /v1/qa/projects/{projectId}/cases/{caseId}/versions[/{version}]` | — | Version list / one version |
| `GET`, `POST /v1/qa/projects/{projectId}/runs` | List: `plan_id`, `status` (`in_progress`/`completed`/`aborted`), `environment`, `commit_sha`, `limit` (≤ 100), `cursor`. Create: `plan_id` (required), `name`, `repository`, `branch`, `commit_sha`, `build_id`, `environment`, `tester`, `notes`, `case_ids` | Runs / `201` run detail |
| `GET`, `PATCH /v1/qa/projects/{projectId}/runs/{runId}` | `notes`, `status: "aborted"`, `expected_version` | Run detail / run |
| `POST /v1/qa/projects/{projectId}/runs/{runId}/complete` | — | Run detail (`409 run_not_in_progress`) |
| `GET`, `PUT /v1/qa/projects/{projectId}/runs/{runId}/executions/{caseId}` | `steps` (`[{index, result?, actual_result?, notes?, evidence_ids?}]`), `result`, `notes`, `evidence_ids`, `expected_version` | Execution |
| `POST …/executions/{caseId}/finalize` | Optional save fields | Execution (result derived from the steps unless given) |
| `POST …/executions/{caseId}/correct` | `result` and `reason` (required) | Execution (correction kept in its history) |
| `GET`, `POST /v1/qa/projects/{projectId}/defects` | List: `status`, `severity` (comma lists), `open=true`, `assignee`, `case_id`, `run_id`, `q`, `sort` (`updated`/`created`/`severity`/`priority`/`key`), `limit` (≤ 200), `cursor`. Create: defect fields, `title` required | Defects / `201` defect |
| `GET`, `PATCH /v1/qa/projects/{projectId}/defects/{defectId}` | Defect fields; `status` must be an allowed transition; `note` | Defect detail (history, `allowed_transitions`) |
| `POST /v1/qa/projects/{projectId}/defects/{defectId}/retest` | `run_id`, `case_id`, `note` | Defect detail (`409 invalid_state` unless ready for retest / retesting) |
| `GET /v1/qa/projects/{projectId}/defects/{defectId}/github` | — | Synchronised GitHub data for the defect's issue, pull requests and fix commit |
| `GET /v1/qa/projects/{projectId}/defects/{defectId}/issue-draft` | — | Issue title, body and new-issue URL (nothing is written to GitHub) |
| `GET /v1/qa/projects/{projectId}/evidence` | `run_id`, `case_id`, `defect_id`, `limit` (≤ 200), `cursor` | Evidence, newest first |
| `POST /v1/qa/projects/{projectId}/evidence/uploads` | `filename`, `content_type`, `size` (required), `kind`, `run_id`, `case_id`, `step_index`, `defect_id`, `description` | `201` evidence + pre-signed POST (10 minutes) |
| `POST /v1/qa/projects/{projectId}/evidence/{evidenceId}/complete` | — | Evidence after size/content checks (`409 upload_missing` / `evidence_rejected`) |
| `POST /v1/qa/projects/{projectId}/evidence/{evidenceId}/download` | — | `{url, expires_at}` (5 minutes, attachment) |
| `DELETE /v1/qa/projects/{projectId}/evidence/{evidenceId}` | — | `{deleted}` |
| `GET /v1/qa/projects/{projectId}/automated/reports` | `suite`, `branch`, `commit_sha`, `environment`, `outcome`, `limit` (≤ 100, default 25), `cursor` | Reports, newest first |
| `GET /v1/qa/projects/{projectId}/automated/reports/{reportId}` | — | Report with suites |
| `GET /v1/qa/projects/{projectId}/automated/reports/{reportId}/results` | `status` (comma list), `limit` (≤ 200), `cursor` | Results |
| `GET /v1/qa/projects/{projectId}/automated/summary` | `branch` | Latest report and trend per suite |
| `GET`, `POST /v1/qa/projects/{projectId}/regression/rules` | `name` (required), `description`, `file_patterns`, `repositories`, `subsystems`, `features`, `tags`, `case_ids`, `depends_on_rule_ids`, `enabled` | Rules / `201` rule |
| `PATCH`, `DELETE /v1/qa/projects/{projectId}/regression/rules/{ruleId}` | Rule fields + `expected_version` (DELETE: `expected_version` query) | Rule / `{deleted}` |
| `GET`, `POST /v1/qa/projects/{projectId}/regression/recommendations` | List: `limit` (≤ 50, default 20), `cursor`. Create: `repository`, `pull_number`, `commit_sha`, `changed_files` | Recommendations / `201` recommendation |
| `GET /v1/qa/projects/{projectId}/regression/recommendations/{recId}` | — | Recommendation |
| `POST …/recommendations/{recId}/decision` | `decision` (`approve`/`reject`), `plan_name`, `case_ids`, `note` | Recommendation (approval creates a regression plan) |
| `GET`, `POST /v1/qa/projects/{projectId}/releases` | List: `status`, `limit` (≤ 100, default 25), `cursor`. Create: `name` (required), `version_label`, `environment`, `commits` (`[{repository, commit_sha, pull_number?}]`), `gates`, `notes` | Release candidates / `201` release candidate |
| `GET`, `PATCH /v1/qa/projects/{projectId}/releases/{rcId}` | Release fields + `expected_version` | Release candidate detail / release candidate |
| `POST /v1/qa/projects/{projectId}/releases/{rcId}/assess` | — | New readiness assessment |
| `GET /v1/qa/projects/{projectId}/releases/{rcId}/assessments` | — | Assessment history |
| `POST /v1/qa/projects/{projectId}/releases/{rcId}/decision` | `decision` (`approve`/`reject`), `notes` | Approval record (approval needs a `ready_for_approval` assessment) |

Enumerations: environments `dev`, `staging`, `prod`; priorities `critical`, `high`, `medium`, `low`; defect
severities add `informational`; execution results `not_run`, `passed`, `failed`, `blocked`, `skipped`,
`not_applicable`; readiness statuses `not_assessed`, `in_progress`, `blocked`, `ready_for_approval`, `approved`,
`rejected`. Defect statuses and transitions: [defects.md](../qa-manager/defects.md).

## Notifications (v0.3)

| Method & path | Response `data` |
| --- | --- |
| `GET /v1/notifications` | `{items, count, dismissed_count}`. Items are the current warnings (same objects as `attention` above) plus a stable `notification_id` (`ntf_` + 24 hex characters, derived from the warning code and its subject) |
| `POST /v1/notifications/{notificationId}/dismiss` | `{notification_id, dismissed: true}`; an id that is not `ntf_` + 24 hex answers `404` |

Notifications are computed on each request; only dismissals are stored. A dismissal applies to the whole account,
hides the notification while the same condition persists and expires after 90 days. A different warning about the
same subject gets a new id and shows up again.

## Realtime (v0.3)

`POST /v1/realtime/ticket` → `201 {ticket, expires_in: 60}`. Open `wss://<RealtimeUrl>?ticket=<ticket>` within 60
seconds; a ticket can be used once. The access token never appears in the WebSocket URL. The socket carries hints
only: `{"type": "changed", "topics": [...], "at": "<ISO-8601>"}` with topics `activity`, `agents`, `messages`,
`projects`, `github`, `qa`, `notifications`, `dashboard`, `account`. Clients re-fetch through the REST API. Any
message sent by the client is answered with `{"type": "pong"}`. An account can hold at most 50 connections; extra
connection attempts are refused. While connected, the dashboard polls every 5 minutes as a safety net; without a live
connection it polls every 60 seconds.

## Task Manager, requirements and milestones (v0.4)

Guides: [Task Manager](../work/task-manager.md), [Kanban](../work/kanban.md), [requirements](../work/requirements.md),
[milestones](../work/milestones.md), [dependencies](../work/dependencies.md),
[defect-to-task](../work/defect-to-task.md). Field-level shapes: `frontend/src/types/work.ts`; contract:
[docs/work/api-contract.md](../work/api-contract.md); OpenAPI tags `Tasks`, `Requirements`, `Milestones`.

Same conventions as the QA Manager routes: Cognito access token; the account comes only from the token; every
`{projectId}` (and every id) of another account, or malformed, is `404 not_found`; versioned entities (settings, tasks,
requirements, milestones) take `expected_version` and answer `409 version_conflict` when stale; field rule violations
are `422 validation_error`; unknown fields are rejected; lists answer `{items}` + `pagination` (`limit` ≤ 100, default
25, `next_cursor`).

| Method & path | Query / body | Response `data` |
| --- | --- | --- |
| `GET`, `PUT /v1/projects/{projectId}/work/settings` | `require_verification_before_completion`, `allow_dependency_override`, `disabled_transitions` (`[[from, to]]`), `require_acceptance_criteria_for_qa`, `wip_limits`, `subsystems`, `components`, `expected_version` | Workflow policy (defaults with version 1 when never saved; changes audited) |
| `GET`, `POST /v1/projects/{projectId}/tasks` | List: `status` (comma list), `type`, `priority`, `assigned_agent_id`, `assigned_agent_group`, `assigned_developer`, `subsystem`, `component`, `milestone_id`, `repository`, `label`, `requirement_id`, `parent_task_id`, `blocked=true`, `include_archived=true`, `q`, `sort` (`priority`, `updated_at`, `created_at`, `due_date`, `number`, `status`; `-` prefix descending; default `-updated_at`), `limit`, `cursor`. Create: task fields, `title` required, `status` one of backlog/planning/ready_for_development | Tasks / `201` task |
| `POST /v1/projects/{projectId}/tasks/bulk` | `task_ids` (≤ 100), `action` (`transition` + `to`/`reason`/`override`; `assign` + assignment fields; `set_priority`; `set_milestone`; `add_labels`/`remove_labels` + `labels`; `archive` + `reason`) | `{results: [{task_id, ok, error?}], succeeded, failed}` |
| `GET`, `PATCH /v1/projects/{projectId}/tasks/{taskId}` | Task fields and link lists (`pull_requests`, `commits`, `issues`, `requirement_ids`, `defect_ids`, `test_case_ids`, `test_plan_ids`), `expected_version` | Task detail (`subtasks`, `dependencies`, `blocked_by`, `allowed_transitions`, `requirements`, `milestone`) |
| `POST /v1/projects/{projectId}/tasks/{taskId}/transition` | `to` (required), `reason`, `override`, `expected_version` | Task detail. Errors: `409 invalid_transition`, `403 user_action_required`, `409 dependencies_incomplete`, `409 acceptance_criteria_required`, `409 acceptance_criteria_unmet` |
| `POST /v1/projects/{projectId}/tasks/{taskId}/duplicate` | — | `201` new task |
| `GET /v1/projects/{projectId}/tasks/{taskId}/history` | `limit`, `cursor` | History entries, newest first |
| `GET`, `POST /v1/projects/{projectId}/tasks/{taskId}/comments` | Create: `body` (≤ 10,000), `attachments` | Comments oldest first / `201` comment |
| `GET /v1/tasks` | `assigned_agent_id`, `assigned_developer`, `status`, `project_id`, `limit`, `cursor` | Tasks across the account (bounded) |
| `GET`, `POST /v1/projects/{projectId}/tasks/{taskId}/dependencies` | Create: `task_id` (prerequisite), `project_id` (same account), `type` (`prerequisite` default, `blocks`, `related`) | `{prerequisites, dependents}` / `201` edge. Errors: `409 dependency_cycle` (details carry the path), `dependency_exists`, `dependency_limit_reached`, `dependency_graph_too_large` |
| `DELETE /v1/projects/{projectId}/tasks/{taskId}/dependencies/{prerequisiteTaskId}` | — | `{deleted: true}` |
| `GET /v1/projects/{projectId}/dependency-graph` | — | `{nodes, edges: [{from, to, type, satisfied}], truncated}`; `from` is the prerequisite |
| `GET`, `POST /v1/projects/{projectId}/task-views` | Create: `name`, `filters`, `sort`, `layout` (`list`/`board`) | Views / `201` view (≤ 50 per project, `409 view_limit_reached`) |
| `DELETE /v1/projects/{projectId}/task-views/{viewId}` | — | `{deleted: true}` |
| `GET`, `POST /v1/projects/{projectId}/requirements` | List: `status`, `type`, `priority`, `q`, `limit`, `cursor`. Create: `title` (required), `description`, `business_justification`, `acceptance_criteria`, `type`, `priority`, `test_case_ids`, `defect_ids`, `repositories` | Requirements / `201` requirement (`REQ-<n>`, version 1) |
| `GET`, `PATCH /v1/projects/{projectId}/requirements/{requirementId}` | Requirement fields, `expected_version` | Detail (tasks, test cases, defects, allowed transitions, history); content changes create a new version |
| `POST /v1/projects/{projectId}/requirements/{requirementId}/transition` | `to`, `reason`, `expected_version` | Requirement. `verified` needs linked tasks verified/completed and passing linked test cases (`409 verification_incomplete`) |
| `GET /v1/projects/{projectId}/requirements/{requirementId}/versions[/{version}]` | — | Version list / one immutable version |
| `GET /v1/projects/{projectId}/requirements/{requirementId}/traceability` | — | `{requirement, tasks: [{task, pull_requests, automated, manual, verified}], test_cases, defects, verdict, explanation}` |
| `GET /v1/projects/{projectId}/traceability` | `include_archived=true` | `{items, truncated}` (≤ 500 requirements) |
| `GET`, `POST /v1/projects/{projectId}/milestones` | List: `status` (comma list), `q`, `limit`, `cursor`. Create: `name` (required), `description`, `target_date`, `status`, `requirement_ids`, `test_plan_ids`, `depends_on`, `completion_criteria`, `release_candidate_id` | Milestones with `progress` / `201` milestone (`MS-<n>`) |
| `GET`, `PATCH /v1/projects/{projectId}/milestones/{milestoneId}` | Milestone fields, `expected_version` | Milestone with `progress` (`MilestoneProgress` with `explanation`), `tasks`, `requirements`, `dependencies` |
| `GET /v1/projects/{projectId}/work/overview` | — | Task dashboard: status counts, `sync_failures`, `requirements` coverage, `milestones`, `links` |
| `GET /v1/work/overview` | — | The same across the account (bounded; `projects_included`, `truncated`) |
| `POST /v1/qa/projects/{projectId}/defects/{defectId}/corrective-task` | `priority`, `assigned_agent_id`, `assigned_developer`, `milestone_id`, `acceptance_criteria` (extra, ≤ 20) | `{task, created}`: `201` new, `200` existing; `409 corrective_task_in_progress` |
| `GET /v1/projects/{projectId}/tasks/{taskId}/retest` | — | `{recommend, reasons, defects}` |
| `POST /v1/projects/{projectId}/tasks/{taskId}/request-retest` | `note` | Recommendation + `moved`, `skipped` (`409 task_not_ready_for_retest`) |
| `GET /v1/projects/{projectId}/tasks/{taskId}/github` | — | Linked and detected pull requests, commits, branches and issues with synchronized state |
| `GET /v1/projects/{projectId}/tasks/{taskId}/github-issue-draft` | — | `{title, body, labels, repository, new_issue_url}` (nothing is written to GitHub) |

Enumerations: task types `feature`, `bug`, `defect`, `enhancement`, `refactoring`, `technical_debt`, `documentation`,
`infrastructure`, `security`, `testing`, `research`, `integration`, `release`, `maintenance`; priorities `critical`,
`high`, `medium`, `low`, `backlog` (requirements: without `backlog`); task statuses and transitions:
[task-manager.md](../work/task-manager.md#lifecycle); requirement types and statuses:
[requirements.md](../work/requirements.md). Only a signed-in user can move a task to `verified`/`completed` or a
requirement to `verified`.

## Integrations (v0.4)

Guides: [overview](../integrations/overview.md), [Trello](../integrations/trello.md),
[GitHub Issues](../integrations/github-issues.md), [synchronization policies](../integrations/synchronization-policies.md).
Shapes: `frontend/src/types/integrations.ts`. Responses never contain a credential. Connection, binding and conflict
ids of another account are `404`.

| Method & path | Query / body | Response `data` |
| --- | --- | --- |
| `GET /v1/integrations` | — | `{items}` connections |
| `POST /v1/integrations/trello` | `name`, `api_key`, `token`, `app_secret` (optional; needed for webhooks) | `201` connection (`write_enabled: false`). `400 invalid_credentials`, `502 provider_error`, `503 provider_rate_limited`, `409 limit_reached` |
| `GET`, `PATCH /v1/integrations/{connectionId}` | `name`, `write_enabled`, `write_permissions` (subset of discovered `create_item`, `update_item`, `move_item`, `comment`), `auto_sync`, `expected_version` | Connection (changes audited) |
| `POST /v1/integrations/{connectionId}/credentials` | `token` (required), `api_key`, `app_secret` | Connection (verified first; `409 account_mismatch` for another Trello member) |
| `POST /v1/integrations/{connectionId}/disconnect` | — | Connection `disconnected` (webhooks removed, writes off, secret scheduled for deletion; tasks kept) |
| `GET /v1/integrations/{connectionId}/containers` | — | `{items: [{external_id, name, url, closed, bound_project_id}]}` boards |
| `GET /v1/integrations/{connectionId}/containers/{containerId}` | — | Board with `lists`, `labels`, `members`, `custom_fields`, `bound_project_id` |
| `GET`, `POST /v1/integrations/{connectionId}/bindings` | Create: `container_id`, `project_id` (required), mapping fields as in PATCH | Bindings / `201` binding (initial import queued; `409 already_bound`) |
| `GET`, `PATCH`, `DELETE /v1/integrations/{connectionId}/bindings/{bindingId}` | `list_status_map`, `label_priority_map`, `label_type_map`, `field_ownership`, `status_sync_policy`, `allowed_move_lists`, `completion_lists`, `import_comments`, `import_members`, `expected_version` | Binding / `{deleted: true}` (never deletes external data) |
| `POST /v1/integrations/{connectionId}/bindings/{bindingId}/sync` | — | `202` queued sync run |
| `GET /v1/integrations/{connectionId}/sync-runs` | `binding_id`, `limit`, `cursor` | Runs, newest first (90 days) |
| `GET /v1/integrations/conflicts` | `project_id`, `status` (`open`/`resolved`), `limit`, `cursor` | Conflicts |
| `POST /v1/integrations/conflicts/{conflictId}/resolve` | `resolution` (`keep_midnight_labs`, `keep_external`, `dismiss`), `expected_version` | Conflict (audited; `409 conflict_resolved`) |
| `POST /v1/projects/{projectId}/tasks/{taskId}/external-actions` | `connection_id`, `action` (`create_card` + `binding_id`, `list_id?`; `update_card`; `move_card` + `list_id`; `comment` + `body`; `link_pull_request` + `repository`, `number`; `qa_comment` + `execution_id` or `note`) | `{action, external_id, url, status: "done"}`; `403 external_write_disabled` unless enabled, granted and discovered |
| `POST /v1/qa/projects/{projectId}/defects/{defectId}/external-actions` | Same as for tasks | Same |
| `GET /v1/projects/{projectId}/github-issues` | `repo_id`, `state` (`open` default, `closed`, `all`), `linked`, `q`, `limit`, `cursor` | Synchronized issues with `linked_task` |
| `POST /v1/projects/{projectId}/tasks/import/github-issues` | `repo_id`, `numbers` (1–50) | `{created, existing, skipped}` (deduplicated per project) |

### Trello webhook receiver

`HEAD` and `POST /v1/integrations/trello/webhooks/{connectionId}` are **public** (no Cognito token) and served by their
own Lambda.

* `HEAD` → `200` for a known connection (Trello's check when a webhook is created), `404` for an unknown or malformed
  id, `410` for a disconnected connection (Trello then deletes the webhook).
* `POST` must carry `X-Trello-Webhook: base64(HMAC-SHA1(application secret, raw body + callback URL))`, verified with
  the connection's own secret and the exact registered callback URL, in constant time, before the body is parsed.
  Missing or invalid → `401` (no detail). Body > 1 MiB → `413`.
* A valid delivery answers `200 {"success": true, "status": "accepted"}` (queued, identifiers only) or `"ignored"`
  (inactive connection or unsupported payload). Payloads and headers are never stored or logged.

## Remote orchestration (v0.5)

Guides: [overview](../orchestrator/overview.md), [jobs and approvals](../orchestrator/jobs-and-approvals.md),
[security](../orchestrator/security.md), [threat model](../orchestrator/threat-model.md). Contract:
[docs/orchestrator/api-contract.md](../orchestrator/api-contract.md). Shapes: `frontend/src/types/orchestrator.ts`.
OpenAPI tags `Execution`, `Hosts`, `Agents`, `Jobs`, `Rules`, `Notifications` and `Orchestrator API`.

Same conventions as v0.4: Cognito access token; account only from the token; foreign or malformed ids are `404`;
versioned entities take `expected_version` (`409 version_conflict`); unknown fields are `422`; lists are bounded.
Enabling anything that allows remote execution needs `confirm: "ENABLE REMOTE EXECUTION"` (`422
confirmation_required`) and is audited. Everything is off by default.

### Execution settings and policies

| Method & path | Body | Response `data` |
| --- | --- | --- |
| `GET`, `PUT /v1/execution/settings` | `remote_execution_enabled`, `automatic_dispatch_enabled`, `require_approval`, `reapprove_on_prompt_change`, heartbeat/offline thresholds, `lease_seconds`, `max_attempts`, warning percentages, `log_retention_days`, `confirm`, `expected_version` | `ExecutionSettings` |
| `POST /v1/execution/emergency-stop` | `reason` | Settings with `emergency_stop: true`; cancel requested on every leased job |
| `POST /v1/execution/emergency-stop/clear` | `reason`, `confirm` | Settings |
| `GET`, `PUT /v1/projects/{projectId}/execution-policy` | `execution_enabled`, `kill_switch`, `automatic_dispatch_enabled`, `allowed_repositories`, `allowed_providers`, `require_approval`, `confirm`, `expected_version` | Project policy |

### Hosts

| Method & path | Body / query | Response `data` |
| --- | --- | --- |
| `GET /v1/hosts` | — | `{items}` hosts with computed `status`, utilization, slots, warnings |
| `POST /v1/hosts/enrollment-tokens` | `name`, `ttl_seconds` (300–86,400, default 3,600), `project_ids` | `201 {token_id, token, expires_at, install_command}` — `token` shown once |
| `GET /v1/hosts/enrollment-tokens` | — | Active tokens (no secrets) |
| `DELETE /v1/hosts/enrollment-tokens/{tokenId}` | — | `{deleted: true}` |
| `GET`, `PATCH /v1/hosts/{hostId}` | `display_name`, `tags`, `maintenance`, `enabled`, `execution_enabled` (+ `confirm`), `max_concurrent`, `supported_project_ids`, `thresholds`, `expected_version` | Host |
| `POST /v1/hosts/{hostId}/revoke-credentials` | — | Host (all credentials revoked) |
| `POST /v1/hosts/{hostId}/deregister` | — | Host (revoked, disabled, jobs cancelled) |
| `GET /v1/hosts/{hostId}/heartbeats` | — | Samples (≤ 1 per 5 min, 7 days) |
| `GET /v1/hosts/{hostId}/audit` | `limit`, `cursor` | Host audit trail |
| `GET /v1/hosts/{hostId}/worktrees` | — | Reported worktrees (no paths) |
| `GET /v1/infrastructure/overview` | — | Hosts by status, slots, running agents, jobs, utilization, versions, warnings, recent activity |

### Agents, execution profiles and prompt templates

| Method & path | Notes |
| --- | --- |
| `GET`, `POST /v1/agent-profiles`; `GET`, `PATCH /v1/agent-profiles/{agentProfileId}` | Name, projects, host, provider, execution profile, role, capabilities, languages, repositories, limits, branch strategy, `env_refs` (names only), `approval_policy`, `enabled` |
| `GET`, `POST /v1/execution-profiles`; `GET`, `PATCH /v1/execution-profiles/{executionProfileId}` | Provider, `command_template` (fixed), `parameters` (closed schema per template), `env_allowlist`, limits; `copilot_cli` needs `acknowledge_unverified: true`. No command field exists |
| `GET`, `POST /v1/prompt-templates`; `GET`, `PATCH /v1/prompt-templates/{templateId}` | `name`, `kind`, `body` with `{{variable}}` placeholders only; built-ins are read-only (`409 builtin_read_only`) |
| `GET /v1/prompt-templates/{templateId}/versions` | Immutable versions |
| `POST /v1/prompt-templates/{templateId}/render` | `{project_id, task_id, agent_profile_id?, constraints?}` → `{prompt, variables, missing}` |

### Jobs

| Method & path | Body / query | Notes |
| --- | --- | --- |
| `GET /v1/jobs` | `status`, `project_id`, `host_id`, `agent_profile_id`, `task_id`, `limit`, `cursor` | Bounded list |
| `GET /v1/jobs/overview` | — | Counts per status and recent jobs |
| `POST /v1/projects/{projectId}/tasks/{taskId}/jobs` | `agent_profile_id`, `template_id?`, `prompt?`, `base_branch?`, `target_branch?`, `scheduled_at?` | `201` draft |
| `GET`, `PATCH /v1/jobs/{jobId}` | `prompt`, branches, `priority`, `scheduled_at`, `expected_version` | Editing re-hashes and invalidates approval |
| `POST /v1/jobs/{jobId}/submit` · `approve` (`prompt_hash`) · `reject` | — | `409 prompt_changed` on a stale hash |
| `POST /v1/jobs/{jobId}/dispatch` (`host_id?`) · `GET …/dispatch-preview` | — | Deterministic host choice; reasons per host |
| `POST /v1/jobs/{jobId}/cancel` · `reschedule` (`scheduled_at`) · `retry` | — | Retry from failed, timed_out, interrupted, expired |
| `POST /v1/jobs/{jobId}/reconcile` | `resolution` (`mark_failed`, `retry`, `mark_completed_manually`, `cancel`), `note` | `recovery_required` only |
| `GET /v1/jobs/{jobId}/history` | — | Status history, approvals, attempts |
| `GET /v1/jobs/{jobId}/events` | `after`, `attempt`, `stream`, `level`, `q`, `limit` ≤ 500 | Redacted events; `after` cursor bound to the job |
| `GET /v1/jobs/{jobId}/log-download` | — | `{url, expires_at, events, bytes}` (private S3, 5 minutes) |
| `GET /v1/projects/{projectId}/command-center` | — | Project operations view; failed sections listed in `unavailable` |

### Rules, recommendations and notifications

| Method & path | Notes |
| --- | --- |
| `GET`, `POST /v1/rules`; `GET`, `PATCH /v1/rules/{ruleId}` | `trigger`, `conditions`, `action`, `parameters`, `mode` (`recommend` default; `automatic` only for `notify`, `reevaluate_blocked`, `flag_jobs`), `project_id`, `enabled`; ≤ 50 per account |
| `GET /v1/rules/catalogue` | Triggers, condition keys, actions, parameter schemas |
| `POST /v1/rules/{ruleId}/dry-run` | `{event}` → planned outcome, no writes |
| `GET /v1/rules/{ruleId}/executions` | Execution history (90 days) |
| `GET /v1/recommendations` | `status` (`pending` default), `project_id`, `limit`, `cursor` |
| `POST /v1/recommendations/{recommendationId}/apply` · `dismiss` | Applied with the signed-in user as actor |
| `GET /v1/notifications` | Adds stored notifications with `unread`; filters `project_id`, `severity`, `status` (`unread`/`all`) |
| `POST /v1/notifications/{notificationId}/read` · `POST /v1/notifications/read-all` | Stored notifications |
| `GET`, `PUT /v1/notifications/preferences` | `{muted_types, min_severity, email}`; `email: true` is `422` (not available) |

### Orchestrator API (hosts)

Own Lambda, no Cognito. `Authorization: Bearer pmlh_…` (host credential), except `register`
(`Bearer pmle_…`). Mutating requests need `X-PML-Request-Id` (UUID; a repeated id is `409 duplicate_request`, except
`complete`, which is idempotent per attempt) and `X-PML-Timestamp` (±300 s). Body limit 64 KiB (events 2 MiB; complete
and worktrees 256 KiB; `413` above). A disabled host may heartbeat, read config, report and finish leased jobs, but not
claim (`403 host_disabled`).

| Method & path | Body | Response `data` |
| --- | --- | --- |
| `POST /v1/orchestrator/register` | Host facts | `201 {host_id, credential, config}` |
| `GET /v1/orchestrator/config` | — | Host configuration (can pause claiming; never enables local execution) |
| `POST /v1/orchestrator/heartbeat` | Facts + `cpu_percent`, `memory_percent`, `disk_percent`, `running_jobs`, `agents`, `conflicts`, `errors` | `{status, config_version, cancel_job_ids, emergency_stop}` |
| `POST /v1/orchestrator/jobs/claim` | `{max_jobs: 1}` | `{jobs: [JobAssignment]}` (empty when nothing is eligible) |
| `POST /v1/orchestrator/jobs/{jobId}/lease` | `lease_id`, `fence`, `status?`, `stage?` | `{lease_expires_at, cancel_requested}`; `409 stale_lease` |
| `POST /v1/orchestrator/jobs/{jobId}/events` | `lease_id`, `fence`, `attempt`, `events` (≤ 200) | `{accepted, duplicates}` |
| `POST /v1/orchestrator/jobs/{jobId}/complete` | `lease_id`, `fence`, `attempt`, `outcome`, `exit_code?`, `summary?`, `commits?`, `pull_requests?`, `branch?`, `usage?`, `side_effects_possible?`, `worktree?` | `{status}` |
| `POST /v1/orchestrator/worktrees` | `{worktrees: [WorktreeReport]}` (≤ 200) | `{accepted}` |
| `POST /v1/orchestrator/credentials/rotate` | — | `{credential, expires_previous_at}` (old credential valid 15 minutes) |
| `POST /v1/orchestrator/unregister` | — | `{status: "deregistered"}` |

Host API errors: `401 missing_host_credential`, `invalid_host_credential`, `reporting_key_rejected`,
`host_deregistered`, `invalid_enrollment_token`, `enrollment_token_expired|used|revoked`; `400` request-id and
timestamp errors (`missing_request_id`, `invalid_request_id`, `missing_timestamp`, `invalid_timestamp`);
`403 host_disabled`; `409 duplicate_request`, `stale_lease`; `413 payload_too_large`; `422 validation_error`.

## Pagination

Responses include `next_cursor` (null at the end). Pass it back unchanged as `cursor`. Cursors are opaque and only
valid for the caller's own account and for the endpoint that issued them. Filtered message and activity queries
examine a bounded number of pages per request, so a page may contain fewer items than `limit` while `next_cursor` is
still set (`search_scope` / `scan_complete` tell the UI).
