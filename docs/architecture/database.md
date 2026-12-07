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

## pml-platform (v0.3): QA Manager, notifications and live updates

QA data of one project lives in one partition built from the authenticated account and a validated project id
([ADR-0014](adr/0014-qa-manager-single-table.md)); layout in `backend/qa/keys.py`, entity details in
[entities.md](entities.md#v03-entities-qa-manager-notifications-live-updates).

| `pk` | `sk` | Entity | Expiry (`expires_at`) |
| --- | --- | --- | --- |
| `ACCT#<a>#QA#<p>` | `SETTINGS` | QA settings (policy, default gates, evidence retention) | none |
| `ACCT#<a>#QA#<p>` | `SEQ#defect` | Defect number counter (`DEF-<n>`) | none |
| `ACCT#<a>#QA#<p>` | `PLAN#<plan_id>` / `PLANCASE#<plan_id>#<case_id>` | Test plan / ordered membership (pinned version) | none |
| `ACCT#<a>#QA#<p>` | `CASE#<case_id>` / `CASEV#<case_id>#<n:06d>` | Test case head / immutable version | none |
| `ACCT#<a>#QA#<p>` | `RUN#<run_id>` / `EXEC#<run_id>#<case_id>` / `EXECHIST#<run_id>#<ulid>` | Run / execution with step results / correction | none |
| `ACCT#<a>#QA#<p>` | `DEFECT#<defect_id>` / `DEFHIST#<defect_id>#<ulid>` | Defect / immutable history | none |
| `ACCT#<a>#QA#<p>` | `EVID#<evidence_id>` | Evidence record (object in the QA evidence bucket) | project evidence retention |
| `ACCT#<a>#QA#<p>` | `UPLOAD#<upload_id>` | Large report upload grant | 24 hours |
| `ACCT#<a>#QA#<p>` | `AREPORT#<report_id>` / `ASUITE#<report_id>#<n:04d>` / `ARESULT#<report_id>#<n:06d>` | Automated report / suite / result | `QA_REPORT_RETENTION_DAYS` (180) |
| `ACCT#<a>#QA#<p>` | `RRULE#<rule_id>` / `RREC#<rec_id>` | Regression rule / recommendation | none |
| `ACCT#<a>#QA#<p>` | `RC#<rc_id>` / `ASSESS#<rc_id>#<id>` / `APPROVAL#<rc_id>#<id>` | Release candidate / assessment / approval | none |
| `ACCT#<a>` | `DISMISS#<notification_id>` | Notification dismissal ([ADR-0018](adr/0018-notifications-inbox.md)) | 90 days |
| `WSTICKET#<sha256(ticket)>` | `TICKET` | Single-use WebSocket ticket ([ADR-0017](adr/0017-realtime-websocket-hints.md)) | 60 seconds |
| `ACCT#<a>#WS` | `CONN#<connection_id>` | Live WebSocket connection of the account | ~2 h 10 min |
| `WSCONN#<connection_id>` | `CONN` | Connection → account | ~2 h 10 min |

`gsi1` gains a second sparse use: defects assigned to an agent and plans with an agent tester set
`gsi1pk = ACCT#<a>#QAAGENT#<agent_id>` and `gsi1sk = DEFECT#<id>` / `PLAN#<id>` (agent QA summary). `pml-accounts`
gains `RATE#qa#<key_id>#<epoch-minute>` (per-key QA report rate limit, +3 min) and QA idempotency records
(`IDEMP#<account_id>#<sha256("qa:" + Idempotency-Key)>`, +24 h). No table, key schema or index changes.

QA access patterns: one `Query pk = ACCT#a#QA#p AND begins_with(sk, <prefix>)` per entity type (bounded to 5,000
items, filtered and sorted in the Lambda, offset cursors); point reads for single entities; transactions for case
versions, defect creation and execution corrections; `Query gsi1 gsi1pk = ACCT#a#QAAGENT#agent` for an agent's QA
work; `Query pk = ACCT#a#WS` to publish live-update hints.

## pml-platform (v0.4): Task Manager and integrations

Work data of one project lives in one partition built from the authenticated account and a validated project id
([ADR-0019](adr/0019-task-manager-single-table.md)); integration data of an account in one account partition
([ADR-0020](adr/0020-universal-integration-engine.md)). Layouts in `backend/work/keys.py` and
`backend/integrations/keys.py`; entity details in
[entities.md](entities.md#v04-entities-task-manager-requirements-milestones-integrations).

| `pk` | `sk` | Entity | Expiry (`expires_at`) |
| --- | --- | --- | --- |
| `ACCT#<a>#WORK#<p>` | `SETTINGS` | Workflow policy | none |
| `ACCT#<a>#WORK#<p>` | `SEQ#task` / `SEQ#req` / `SEQ#ms` | Number counters | none |
| `ACCT#<a>#WORK#<p>` | `TASK#<task_id>` / `TASKHIST#<task_id>#<ulid>` / `TASKCMT#<task_id>#<ulid>` | Task / immutable history / immutable comment | none |
| `ACCT#<a>#WORK#<p>` | `DEP#<task_id>#<prereq_id>` / `RDEP#<prereq_id>#<task_id>` | Dependency edge / reverse edge (prerequisite's project) | none |
| `ACCT#<a>#WORK#<p>` | `CORR#<defect_id>` | Corrective-task claim | none |
| `ACCT#<a>#WORK#<p>` | `REQ#<id>` / `REQV#<id>#<v:06d>` / `REQHIST#<id>#<ulid>` | Requirement / immutable version / history | none |
| `ACCT#<a>#WORK#<p>` | `MS#<milestone_id>` / `VIEW#<view_id>` | Milestone / saved view | none |
| `ACCT#<a>#INTEG` | `CONN#<connection_id>` / `BIND#<connection_id>#<binding_id>` | Connection (no credentials) / binding | none |
| `ACCT#<a>#INTEG` | `XRES#<connection_id>#<kind>#<external_id>` / `XTASK#<p>#<task>#<conn>#<ext>` | External resource with sync state / task lookup | none |
| `ACCT#<a>#INTEG` | `CONFLICT#<conflict_id>` | Synchronization conflict | none |
| `ACCT#<a>#INTEG` | `SYNC#<sync_id>` | Sync run | 90 days |
| `ACCT#<a>#INTEG` | `WHEVT#<connection_id>#<event_id>` | Webhook event dedupe | 7 days |
| `INTEGCONN#<connection_id>` | `LOOKUP` | Connection → account (public webhook) | none |

`gsi1` gains two more sparse uses: tasks assigned to an agent (`gsi1pk = ACCT#<a>#TASKAGENT#<agent_id>`,
`gsi1sk = TASK#<project_id>#<task_id>`) and connections with auto-sync on (`gsi1pk = INTEG#ACTIVE`,
`gsi1sk = <connection_id>`, read by the scheduled reconciler in bounded pages). QA defects gain the additive attribute
`corrective_task_id`. No table, key schema or index changes; credentials are in Secrets Manager, never in the table.

Access patterns: one `Query pk = ACCT#a#WORK#p AND begins_with(sk, <prefix>)` per entity type (bounded to 5,000 items,
filtered and sorted in the Lambda, offset cursors); point reads for single entities; transactions for requirement
versions, dependency edges (both directions) and corrective-task claims; conditional puts for counters, claims and
webhook dedupe; `Query gsi1 gsi1pk = ACCT#a#TASKAGENT#agent` for an agent's tasks; `Query pk = ACCT#a#INTEG AND
begins_with(sk, CONN#|BIND#<c>#|SYNC#|CONFLICT#)` for integrations; `GetItem INTEGCONN#<id>/LOOKUP` for a webhook;
`Query gsi1 gsi1pk = INTEG#ACTIVE` for reconciliation.

## pml-platform (v0.5): remote orchestration

Keys: `backend/execution/keys.py`, `backend/execution/jobstore.py`, `backend/rules/store.py`,
`backend/notifications/store.py`; entities in [entities.md](entities.md#v05-entities-remote-orchestration).

| pk | sk | Item | TTL |
| --- | --- | --- | --- |
| `ACCT#<a>#ORCH` | `SETTINGS` / `PROJEXEC#<project_id>` | Execution settings / project execution policy | none |
| `ACCT#<a>#ORCH` | `ENROLL#<token_id>` | Enrollment token metadata (no secret) | `expires_at` |
| `ACCT#<a>#ORCH` | `HOST#<host_id>` / `HOSTCRED#<host_id>#<key_id>` / `HOSTAUDIT#<host_id>#<ulid>` | Host / credential metadata / host audit | none |
| `ACCT#<a>#ORCH` | `HOSTHB#<host_id>#<ulid>` | Heartbeat sample (≤ 1 per 5 minutes) | 7 days |
| `ACCT#<a>#ORCH` | `WTREE#<host_id>#<worktree_id>` | Reported worktree | 7 days |
| `ACCT#<a>#ORCH` | `AGENTP#<id>` / `EXECP#<id>` | Agent profile / execution profile | none |
| `ACCT#<a>#ORCH` | `PROMPT#<template_id>` / `PROMPTV#<template_id>#<version:06d>` | Prompt template head / immutable version | none |
| `ACCT#<a>#ORCH` | `RULE#<rule_id>` | Workflow rule | none |
| `ACCT#<a>#ORCH` | `RULEEXEC#<rule_id>#<event_id>` / `RULEKEY#<sha256>` / `REC#<recommendation_id>` | Durable rule execution (v0.5.1 state machine; the deterministic key is the idempotency guard; `gsi1pk = RULEDUE#<shard>` while pending/failed/processing) / v0.5 guard (no longer written) / recommendation | 90 days |
| `ACCT#<a>#ORCH` | `RULEOBX#<event_id>` / `RULECOUNT` | Rule outbox entry written in the activity transaction (`gsi1pk = RULEDUE#<shard>`) / atomic rule counter | 90 days / none |
| `ACCT#<a>#JOBS` | `JOB#<job_id>` / `JOBHIST#<job_id>#<ulid>` / `APPROVAL#<job_id>#<ulid>` / `ATTEMPT#<job_id>#<n:04d>` | Job / history / approval / attempt | none |
| `ACCT#<a>#JOBS` | `SLOT#HOST#<host_id>` / `SLOT#AGENT#<agent_profile_id>` | Leased-job id sets (capacity) | none |
| `ACCT#<a>#JOBLOG#<job_id>` | `EV#<attempt:04d>#<seq:08d>` / `ART#<attempt:04d>#<artifact_id>` | Log event / artifact pointer | `log_retention_days` (default 30) |
| `ACCT#<a>#NTF` | `N#<ulid>` / `NTFKEY#<sha256>` / `NTFRATE#<YYYYMMDDHH>` / `PREFS` | Stored notification / dedupe guard / hourly counter / preferences | 90 days / 1 hour / ~2 hours / none |
| `ACCT#<a>#NTF` | `NTFIDEM#<sha256>` | Notification idempotency guard (v0.5.1) | 90 days |
| `ACCT#<a>#NTF` | `EMAILCFG` / `EMAILQ#<ulid>` / `EMAILSUMITEM#<day>#<ulid>` / `EMAILSUMDAY#<day>` / `EMAILKEY#<sha256>` / `EMAILRATE#H\|D#<period>` / `EMAILLOG#<ulid>` | Email settings / immediate queue (`gsi1pk = EMAILDUE#<shard>`) / daily-summary entry / summary marker (`gsi1pk = EMAILSUM#<shard>`) / duplicate window / rate counters / delivery history | none / 7 days / 7 days / 7 days / 6 hours / 2 h–2 days / `PML_EMAIL_HISTORY_DAYS` |
| `HOSTKEY#<key_id>` | `LOOKUP` | Host credential hash, account, host, status, grace | none |
| `ENROLLKEY#<token_id>` | `LOOKUP` | Enrollment token hash, account, expiry, used | after expiry |
| `HOSTREQ#<host_id>#<request_id>` | `SEEN` | Replay guard | 1 day |
| `JOBDEADLINE#<shard 0-3>` | `<deadline>#<account_id>#<job_id>` | Waiting-job expiry marker (7 days) | backstop |

`gsi1` gains sparse uses (at most one per item at a time):

| gsi1pk | gsi1sk | Item | Reader |
| --- | --- | --- | --- |
| `ACCT#<a>#JOBQ#<host_id>` | `<priority_rank>#<not_before>#<job_id>` | Job dispatched to a host, waiting for its claim | Claim (`Query`, priority order) |
| `JOBPENDING#<shard 0-3>` | `<rank>#<not_before>#<account_id>#<job_id>` | Approved job not yet dispatched | Automatic dispatch (only when enabled) |
| `JOBLEASE#<shard 0-3>` | `<lease_expires_at>#<account_id>#<job_id>` | Leased job (claimed/starting/running/cancelling) | Lease evaluator (`Query sk < now`) |
| `HOSTHEALTH#<shard 0-3>` | `<last_heartbeat_at>#<account_id>#<host_id>` | Online host | Offline evaluator (`Query sk < now - offline_after`) |

Access patterns: point reads for settings, policies, hosts, profiles and jobs; `Query pk = ACCT#a#ORCH AND
begins_with(sk, HOST#|AGENTP#|EXECP#|PROMPT#|RULE#|REC#|…)` (bounded); `Query pk = ACCT#a#JOBS AND begins_with(sk,
JOB#)` bounded to `MAX_JOBS_LOADED`; job logs `Query pk = ACCT#a#JOBLOG#job AND sk > <cursor>`; claims are one
`TransactWriteItems` (job condition on status, fence and host; slot sets on capacity; attempt; history); conditional
puts for replay guards, rule keys, notification dedupe, enrollment consumption and log events. The two every-minute
evaluators read only the expired/due part of their sharded `gsi1` partitions with a per-shard limit. No `Scan`.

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
