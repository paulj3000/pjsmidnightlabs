# Database design (DynamoDB, on-demand)

Table names: production (`main` branch) `pml-<name>`; other Amplify branches and sandboxes get generated names (see the
`pml` nested stack outputs). All tables: SSE enabled; in production also deletion protection, PITR and
`DeletionPolicy/UpdateReplacePolicy: Retain`. Defined in `amplify/pml/resources.ts`.

## pml-accounts — PK `pk` (S); TTL `expires_at`

| Item (`pk`) | Attributes | Purpose |
| --- | --- | --- |
| `ACCOUNT#<account_id>` | account_id, cognito_sub, email, display_name, status, created_at, updated_at, preferences (map), usage_limits (map, optional overrides), agent_count | Account record |
| `USER#<cognito_sub>` | account_id, created_at | Maps a Cognito user to their account; uniqueness guard for idempotent provisioning |
| `USAGE#<account_id>#<YYYY-MM-DD>` | accepted, processed, account_id, usage_date, expires_at (+400 d) | Daily usage / quota |
| `RATE#<account_id>#<epoch-minute>` | count, expires_at (+3 min) | Per-minute rate limit |
| `IDEMP#<account_id>#<sha256(key)>` | message_id, expires_at (+24 h) | Idempotency-Key replay |

## pml-api-keys — PK `key_id`; GSI `account-index` (account_id, created_at)

Attributes: key_id, account_id, name, key_hash, prefix, status (active/revoked), created_at, created_by, last_used_at,
expires_at, revoked_at, revoked_by, rotated_from, rotated_to, rotated_at, project_id (v0.2, optional: a
project-scoped key may only report for that project). The GSI uses `INCLUDE` projection **without** `key_hash`
(and without `project_id`, which the listing reads from the base table with `BatchGetItem`).

## pml-agents — PK `account_id`, SK `agent_id`

`agent_id = "agt_" + sha256(agent_name)[:32]` — deterministic, so the processor never needs a lookup to find an agent,
and names are unique per account (case-sensitive, NFC-normalised, trimmed).

Attributes: agent_name, first_reported_at, first_message_id, last_reported_at, latest_message, latest_message_id,
latest_data_json, latest_status, latest_project, status_message_id, message_count, created_at, updated_at.

v0.2 adds (only written when a client sends them; old items stay valid): `agent_status` (normalised reported status),
`last_heartbeat_at` + `heartbeat_message_id`, and the context fields `project_id`, `assignment`, `session_id`,
`hostname`, `os`, `ai_provider`, `ai_model`, `git_repository`, `git_branch`, `git_commit_sha`, `git_pull_request`,
`git_issue`, `execution_started_at`, `execution_completed_at`, `metadata_json`, ordered by `context_message_id` /
`context_updated_at`. Connectivity and effective status are computed at read time, never stored. Account
`preferences` gain `heartbeat_warning_minutes` (default 5) and `heartbeat_offline_minutes` (default 15).

## pml-messages — PK `account_id`, SK `message_id` (ULID); GSI `agent-index` (agent_key, message_id); TTL `expires_at`

Attributes: agent_id, agent_key (`<account_id>#<agent_id>`), agent_name, api_key_id, received_at, processed_at, message,
message_lc (lower-case, for case-insensitive search), data_json, project, status, source (`api`/`legacy-s3`),
legacy_s3_key, expires_at (only when `MessageRetentionDays > 0`).

## pml-platform (v0.2) — PK `pk`, SK `sk`; GSI `gsi1` (`gsi1pk`, `gsi1sk`, projection ALL); TTL `expires_at`

One single table for projects, GitHub data, executions, hosts, activity and audit
([ADR-0013](adr/0013-platform-single-table.md)). Key layout: `backend/shared/platform_keys.py`. Every customer item
lives in a partition that starts with `ACCT#<account_id>` and also carries `account_id`, which readers re-check
(defence in depth). Number-like sort keys are zero-padded so they sort numerically. Entity attributes:
[entities.md](entities.md).

| `pk` | `sk` | Entity | Expiry (`expires_at`) |
| --- | --- | --- | --- |
| `ACCT#<a>` | `PROJECT#<project_id>` | Project (`prj_` + ULID; `repository_ids` / `agent_ids` string sets, `settings`, `version`) | none |
| `ACCT#<a>` | `PROJNAME#<lower(name)>` | Project name uniqueness guard | none |
| `ACCT#<a>` | `GHINST#<installation_id>` | GitHub installation (login, type, permissions, status) | none |
| `ACCT#<a>` | `REPO#<github_repo_id>` | Repository (`tracked`, `access` active/revoked, `sync_status`) | none |
| `ACCT#<a>` | `HOST#<lower(hostname)>` | Host seen in agent reports (`agent_ids` set) | none |
| `ACCT#<a>#AGENT#<agent_id>` | `EXEC#<session_id \| start:<started_at>>` | Agent execution | activity retention |
| `ACCT#<a>#REPO#<id>` | `BRANCH#<name>` | Branch (soft-deleted with `deleted`) | none |
| `ACCT#<a>#REPO#<id>` | `COMMIT#<sha>` | Commit | GitHub data retention |
| `ACCT#<a>#REPO#<id>` | `PR#<number:010d>` | Pull request | none |
| `ACCT#<a>#REPO#<id>` | `REVIEW#<pr:010d>#<login>` | Latest review per reviewer | none |
| `ACCT#<a>#REPO#<id>` | `ISSUE#<number:010d>` | Issue | none |
| `ACCT#<a>#REPO#<id>` | `WORKFLOW#<id>` | Actions workflow | none |
| `ACCT#<a>#REPO#<id>` | `RUN#<id:020d>` | Workflow run | GitHub data retention |
| `ACCT#<a>#REPO#<id>` | `CHECK#<sha>#<id:020d>` / `SUITE#<sha>#<id:020d>` | Check run / check suite | GitHub data retention |
| `ACCT#<a>#REPO#<id>` | `RELEASE#<id:020d>` / `TAG#<name>` | Release / tag | none |
| `ACCT#<a>#REPO#<id>` | `CONTRIB#<login>` | Contributor | none |
| `ACCT#<a>#ACTIVITY` | `EVT#<ulid>` | Activity event | activity retention |
| `ACCT#<a>#ACTIVITY` | `DEDUPE#<sha256(key)[:40]>` | Dedupe guard written in the same transaction as the event | activity retention |
| `ACCT#<a>#AUDIT` | `EVT#<ulid>` | Audit event (append-only) | audit retention |
| `GHINST#<installation_id>` | `OWNER` | Installation → account (unique claim); sets `gsi1pk = GHINST`, `gsi1sk = <id:020d>` | none |
| `GHDELIVERY#<delivery_id>` | `DELIVERY` | Processed webhook delivery | 7 days |

Retention (build settings, see [deployment](../deployment/amplify.md)): activity `PML_ACTIVITY_RETENTION_DAYS` (365),
audit `PML_AUDIT_RETENTION_DAYS` (730), GitHub data `PML_GITHUB_DATA_RETENTION_DAYS` (180). Items without expiry stay
until the owner removes them: untracking a repository or disconnecting/revoking an installation queues a `purge` job
that deletes the repository partition. DynamoDB TTL deletion is asynchronous, so expired items can remain visible for
a while.

Writes are idempotent and order-tolerant: GitHub entities carry a `version` (usually GitHub's `updated_at`) and an
upsert only applies when it is not older; activity events from retried producers use the `DEDUPE#` guard; executions
and hosts are guarded by message/timestamp ordering; project links use string-set `ADD`.

`gsi1` is sparse: only installation ownership records set `gsi1pk`, so the reconcile job can enumerate installations
without a scan.

## Access patterns

| Pattern | Operation |
| --- | --- |
| Authenticate API key | `GetItem pml-api-keys {key_id}` (consistent) |
| List account API keys | `Query account-index account_id = :a` (newest first) |
| Resolve account for Cognito user | `GetItem pml-accounts USER#sub` → `GetItem ACCOUNT#id` |
| All agents for an account | `Query pml-agents account_id = :a` (bounded by max_agents; sort/filter in Lambda, offset cursor) |
| Agent details | `GetItem pml-agents {account_id, agent_id}` |
| Agent message history | `Query agent-index agent_key = :k [AND message_id BETWEEN ulid(from) AND ulid(to)]` |
| Recent account-wide messages | `Query pml-messages account_id = :a ScanIndexForward=false` |
| Date-range queries | ULID bounds on the sort key (`0000…`/`ZZZZ…` suffixes) |
| Message by id | `GetItem pml-messages {account_id, message_id}` |
| Messages today / 24 h | `Query … Select=COUNT` with ULID lower bound (capped at 20 pages, flagged) |
| Filter by project/status/text | Same queries + `FilterExpression` (bounded to 10 pages per request; cursor continues) |
| Rate limit / quota | `UpdateItem ADD` with condition `count < limit` |
| Projects / installations / repositories / hosts of an account | `Query pml-platform pk = ACCT#a AND begins_with(sk, PROJECT# \| GHINST# \| REPO# \| HOST#)` |
| Repository data (branches, PRs, runs, checks of a commit …) | `Query pk = ACCT#a#REPO#id AND begins_with(sk, <prefix>)` (bounded) |
| Activity timeline | `Query pk = ACCT#a#ACTIVITY`, `sk BETWEEN EVT#ulid(from) AND EVT#ulid(to)`, newest first, filters as `FilterExpression` (≤ 10 pages per request) |
| Audit log | `Query pk = ACCT#a#AUDIT` newest first |
| Agent executions | `Query pk = ACCT#a#AGENT#agent_id` |
| Webhook → account | `GetItem GHINST#id / OWNER` (consistent) |
| Reconcile: all installations | `Query gsi1 gsi1pk = GHINST` |

No `Scan` is used at runtime (IAM policies do not even grant it).

## Pagination

Cursors are base64url JSON `{"v":1,"t":"msg"|"off","p":<position>}`. They never contain account identifiers; the server
rebuilds the `ExclusiveStartKey` from the authenticated account and validates the position format (ULID / bounded int).
