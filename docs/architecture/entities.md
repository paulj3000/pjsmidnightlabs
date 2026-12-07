# v0.2 entities

Source of truth: `backend/shared/platform_keys.py` (key layout), `backend/shared/schema.py` (table definitions),
`backend/projects/service.py`, `backend/github/store.py`, `backend/github/service.py`, `backend/activity/service.py`,
`backend/processor/platform.py`, `backend/processor/store.py`, `backend/correlation/service.py`. API shapes:
[../api/rest-api.md](../api/rest-api.md); examples: [../api/sample-payloads.md](../api/sample-payloads.md). The v0.1
tables are described in [database.md](database.md).

## Storage overview

v0.2 adds one table, `pml-platform` (on-demand): key `pk` (S) + `sk` (S), sparse GSI `gsi1` (`gsi1pk`, `gsi1sk`,
projection ALL), TTL attribute `expires_at`. Agents and messages stay in `pml-agents` / `pml-messages`.

Every customer item lives in a partition that starts with `ACCT#<account_id>`, built from the **authenticated**
account; every read also checks the stored `account_id` (defence in depth). The only partitions without an account
prefix are `GHINST#<installation_id>` (installation ownership) and `GHDELIVERY#<delivery_id>` (processed webhooks).

| pk | sk | Entity | TTL (`expires_at`) |
| --- | --- | --- | --- |
| `ACCT#<a>` | `PROJECT#<project_id>` | Project (+ ProjectSettings) | none |
| `ACCT#<a>` | `PROJNAME#<lower(name)>` | Project-name uniqueness guard | none |
| `ACCT#<a>` | `GHINST#<installation_id>` | Installation | none |
| `ACCT#<a>` | `REPO#<github_repo_id>` | Repository | none |
| `ACCT#<a>` | `HOST#<lower(hostname)>` | Host | none |
| `ACCT#<a>#AGENT#<agent_id>` | `EXEC#<execution_key>` | Execution | `ACTIVITY_RETENTION_DAYS` after the last report |
| `ACCT#<a>#REPO#<repo_id>` | `BRANCH#<name>` | Branch | none |
| `ACCT#<a>#REPO#<repo_id>` | `COMMIT#<sha>` | Commit | `GITHUB_DATA_RETENTION_DAYS` |
| `ACCT#<a>#REPO#<repo_id>` | `PR#<number:010d>` | PullRequest | none |
| `ACCT#<a>#REPO#<repo_id>` | `REVIEW#<number:010d>#<login>` | Pull request review (latest per reviewer) | none |
| `ACCT#<a>#REPO#<repo_id>` | `ISSUE#<number:010d>` | Issue | none |
| `ACCT#<a>#REPO#<repo_id>` | `WORKFLOW#<id>` | Workflow | none |
| `ACCT#<a>#REPO#<repo_id>` | `RUN#<id:020d>` | WorkflowRun | `GITHUB_DATA_RETENTION_DAYS` |
| `ACCT#<a>#REPO#<repo_id>` | `CHECK#<head_sha>#<id:020d>` | CheckRun | `GITHUB_DATA_RETENTION_DAYS` |
| `ACCT#<a>#REPO#<repo_id>` | `SUITE#<head_sha>#<id:020d>` | Check suite | `GITHUB_DATA_RETENTION_DAYS` |
| `ACCT#<a>#REPO#<repo_id>` | `RELEASE#<id:020d>` | Release | none |
| `ACCT#<a>#REPO#<repo_id>` | `TAG#<name>` | Tag | none |
| `ACCT#<a>#REPO#<repo_id>` | `CONTRIB#<login>` | Contributor | none |
| `ACCT#<a>#ACTIVITY` | `EVT#<ulid>` | ActivityEvent | `ACTIVITY_RETENTION_DAYS` after `occurred_at` |
| `ACCT#<a>#ACTIVITY` | `DEDUPE#<sha256(key)[:40]>` | Activity de-duplication guard | same as its event |
| `ACCT#<a>#AUDIT` | `EVT#<ulid>` | AuditEvent | `AUDIT_RETENTION_DAYS` |
| `GHINST#<installation_id>` | `OWNER` | Installation → account ownership (`gsi1pk = GHINST`, `gsi1sk = <id:020d>`) | none |
| `GHDELIVERY#<delivery_id>` | `DELIVERY` | Processed webhook delivery | 7 days |

Retention settings (environment variables, defaults): `ACTIVITY_RETENTION_DAYS` 365 (1–3650), `AUDIT_RETENTION_DAYS`
730 (30–3650), `GITHUB_DATA_RETENTION_DAYS` 180 (7–3650). DynamoDB TTL deletion is asynchronous. Everything in a
`ACCT#<a>#REPO#<repo_id>` partition is also deleted by a `purge` job when the repository is untracked, its access is
revoked or its installation is disconnected/uninstalled (≤ 5,000 items per job; the job re-queues itself).

`gsi1` is sparse: only installation ownership records set `gsi1pk`, so the scheduled reconciliation can list
installations without a table scan.

### Write rules

* GitHub entities are written with a version guard (`version`, usually GitHub's `updated_at`); an older or duplicate
  delivery never moves an entity backwards. Every GitHub item also gets `synced_at`.
* Agent fields use per-group ordering markers (`status_message_id`, `context_message_id`, `heartbeat_message_id`), so
  out-of-order SQS delivery never overwrites newer state.
* Activity producers that can run twice pass a `dedupe_key`; the event and a `DEDUPE#` guard are written in one
  transaction.

## Project

`ACCT#<a>` / `PROJECT#<project_id>`; `item_type = project`. Id: `prj_` + lowercase ULID (26 chars).

| Field | Notes |
| --- | --- |
| `project_id`, `account_id` | Read-only |
| `name`, `name_lc` | 1–100 chars, unique per account (case-insensitive) via the `PROJNAME#` guard written in the same transaction |
| `description` | ≤ 5000, multi-line |
| `status` | `planning`, `active_development`, `testing`, `ready_for_release`, `production`, `on_hold`, `archived`. Set by users only, never inferred |
| `owner` | ≤ 200; defaults to the creator |
| `default_development_branch`, `default_production_branch` | Valid branch names |
| `website_url`, `development_url`, `production_url` | http(s), ≤ 2048 |
| `metadata` | ≤ 50 keys, values stored as strings (≤ 500) |
| `settings` | ProjectSettings overrides (only the keys that were set) |
| `repository_ids`, `agent_ids` | DynamoDB string sets, changed atomically with `ADD`/`DELETE`; max 50 repositories, 200 agents |
| `created_at`, `updated_at`, `archived_at`, `created_by` | `archived_at` set when status becomes `archived`, removed when it leaves it |
| `version` | Incremented on every PATCH; `expected_version` gives optimistic concurrency |

Limits: `DEFAULT_MAX_PROJECTS` (200) per account, enforced with `project_count` on the account item. Agents are linked
explicitly (dashboard) or automatically when a report carries an existing `project_id`. There is no hard delete.

## ProjectSettings

Embedded in the project (`settings`). Responses always contain all keys (defaults merged in).

| Key | Default | Range | Used for |
| --- | --- | --- | --- |
| `heartbeat_warning_minutes` | 5 | 1–1440 | Connectivity `online` → `late` on the project overview |
| `heartbeat_offline_minutes` | 15 | 1–10080, ≥ warning | Connectivity `late` → `offline` |
| `branch_inactive_days` | 7 | 1–365 | `branch_inactive` warning |
| `review_waiting_hours` | 24 | 1–720 | `pr_awaiting_review` severity (info after the threshold, debug before) |

Account-wide equivalents for the heartbeat thresholds live in account `preferences` (same defaults).

## Installation

`ACCT#<a>` / `GHINST#<installation_id>`; `item_type = github_installation`. Fields: `installation_id`,
`account_login`, `account_type`, `html_url`, `repository_selection`, `permissions` (map of strings), `status`
(`active`, `suspended`, `disconnected`, `revoked`), `connected_at`, `connected_by`, `updated_at`, `disconnected_at`.

Ownership record `GHINST#<id>` / `OWNER` (`account_id`, `installation_id`, `claimed_at`) is written with a condition so
one installation belongs to exactly one account; it is removed on disconnect or when the App is uninstalled. The
connect flow never stores GitHub user tokens.

## Repository

`ACCT#<a>` / `REPO#<github_repo_id>`; `item_type = repository`. From GitHub: `repo_id`, `full_name`, `name`, `owner`,
`private`, `html_url`, `description` (≤ 500), `default_branch`, `archived`, `visibility`, `language`, `pushed_at`,
`open_issues_count`. Platform fields: `installation_id`, `tracked`, `access` (`active`/`revoked`), `sync_status`
(`never`, `queued`, `syncing`, `ok`, `error`, `rate_limited`, `revoked`), `discovered_at`, `tracked_at`,
`untracked_at`, `sync_requested_at`, `sync_started_at`, `last_synced_at`, `last_sync_error`, `sync_retry_at`,
`sync_counts`, `last_event_at`, `revoked_at`, `revoked_reason` (`disconnected`, `access_removed`,
`installation_deleted`, `repository_deleted`, `not_found`).

Limit: `MAX_REPOSITORIES_PER_ACCOUNT` (100) tracked repositories. A sync is bounded (100 branches, 30 commits on the
default branch, commit dates for 25 other branches, 50 pulls with details/reviews/check runs for 20 open ones, 50
issues, 50 workflows, 30 runs, 20 releases, 30 tags, 30 contributors).

## Branch

`BRANCH#<name>`: `name`, `head_sha`, `protected`, `last_commit_at`, `last_commit_message`, `last_pusher`,
`created_at`, `deleted`, `deleted_at`. Deleted branches are marked (`deleted = true`), not removed, and are hidden
from lists.

## Commit

`COMMIT#<sha>`: `sha`, `message` (first line, ≤ 500), `author_name`, `author_login`, `committed_at`, `html_url`
(GitHub URLs only), `branch`. TTL as above.

## PullRequest

`PR#<number:010d>`: `number`, `title` (≤ 300), `state`, `draft`, `merged`, `merged_at`, `closed_at`, `created_at`,
`updated_at`, `author`, `head_ref`, `head_sha`, `base_ref`, `html_url`, `mergeable`, `mergeable_state`,
`requested_reviewers` (≤ 20), `labels` (≤ 20). Derived on read: `merge_state`, `checks` (from `CHECK#<head_sha>#…`;
`unknown` when nothing was reported, never assumed green) and `review` (from `REVIEW#…`, latest state per reviewer).

## Issue

`ISSUE#<number:010d>`: `number`, `title`, `state`, `state_reason`, `author`, `labels`, `assignees`, `comments`,
`created_at`, `updated_at`, `closed_at`, `html_url`. Pull requests returned by the Issues API are skipped.

## WorkflowRun

`RUN#<id:020d>`: `run_id`, `name`, `display_title`, `workflow_id`, `run_number`, `run_attempt`, `event`, `status`,
`conclusion`, `head_branch`, `head_sha`, `html_url`, `created_at`, `updated_at`, `actor`. Version
`<updated_at>#<run_attempt>`. Build totals use the latest completed run per (workflow, branch) in the last 30 days.

## CheckRun

`CHECK#<head_sha>#<id:020d>`: `check_id`, `name`, `status`, `conclusion`, `head_sha`, `started_at`, `completed_at`,
`html_url`, `app`. Version ranks `queued` < `in_progress` < `completed`. Check suites (`SUITE#…`) store `suite_id`,
`status`, `conclusion`, `head_branch`, `head_sha`, `updated_at`, `app`. Failed conclusions: `failure`, `timed_out`,
`action_required`, `startup_failure`, `stale`, `cancelled`; OK: `success`, `neutral`, `skipped`.

## Release, Tag, Contributor, Workflow

| Entity | sk | Fields |
| --- | --- | --- |
| Release | `RELEASE#<id:020d>` | `release_id`, `tag_name`, `name`, `draft`, `prerelease`, `published_at`, `created_at`, `html_url`, `author`; deleted on `release.deleted` |
| Tag | `TAG#<name>` | `name`, `sha`; deleted on tag deletion |
| Contributor | `CONTRIB#<login>` | `login`, `contributions`, `html_url`, `type` |
| Workflow | `WORKFLOW#<id>` | `workflow_id`, `name`, `path`, `state`, `html_url` |

## Agent (v0.2 fields)

Table `pml-agents` (PK `account_id`, SK `agent_id`); the v0.1 attributes are unchanged. Added attributes:

| Attribute | Source |
| --- | --- |
| `agent_status` | Canonical status normalised from `status` (or `data.status`); `latest_status` keeps the original text |
| `last_heartbeat_at`, `heartbeat_message_id` | `event: "heartbeat"` reports |
| `project_id`, `assignment`, `session_id` | Report context |
| `hostname`, `os` | `host` |
| `ai_provider`, `ai_model` | `ai` |
| `git_repository`, `git_branch`, `git_commit_sha`, `git_pull_request`, `git_issue` | `git` |
| `execution_started_at`, `execution_completed_at` | `execution` |
| `metadata_json` | `metadata` |
| `context_message_id`, `context_updated_at`, `status_message_id` | Ordering markers |

`host`, `ai`, `git` and `execution` are replaced as a unit by the newest report that includes them (a new branch never
keeps a stale PR number). Computed on read: `connectivity` (`online`/`late`/`offline`/`unknown` from
`max(last_heartbeat_at, last_reported_at)`), `effective_status`, `last_seen_at`. Messages (`pml-messages`) also store
`project_id`, `session_id` and `git_repository/branch/commit_sha/pull_request`.

## Execution

`ACCT#<a>#AGENT#<agent_id>` / `EXEC#<execution_key>`, written when a report has `session_id` or `execution`.
`execution_key` = `session_id`, else `start:<execution.started_at>`. Fields: `account_id`, `agent_id`, `agent_name`,
`session_id`, `assignment`, `status` (canonical), `reported_status`, `started_at` (first report or
`execution.started_at`), `completed_at` (reported, or set when status becomes `completed`/`failed`), `updated_at`,
`last_message` (≤ 500; not set by heartbeats), `last_message_id`, `hostname`, `project_ids`, `git_json`, `ai_json`,
`expires_at`. Updates are ordered by `last_message_id`.

Host (`HOST#<lower(hostname)>`): `hostname`, `os`, `last_seen_at`, `agent_ids` (string set), `item_type = host`.
Not exposed by a v0.2 endpoint.

## ActivityEvent

`ACCT#<a>#ACTIVITY` / `EVT#<ulid>` (ULID from `occurred_at`).

| Field | Notes |
| --- | --- |
| `event_id`, `occurred_at`, `recorded_at` | |
| `type` | Dotted, ≤ 100, e.g. `agent.status_changed`, `github.pull_request.merged`, `project.created` |
| `category` | First segment of `type`: `agent`, `github`, `project`, `system`, `qa`, `deployment`, `ai`, `trello` (query filter values) |
| `severity` | `debug`, `info`, `success`, `warning`, `error` |
| `title` (≤ 300), `summary` (≤ 2000) | Text from GitHub is stored and rendered as inert text |
| `project_ids` (≤ 50), `repo_id`, `repo_name`, `agent_id`, `agent_name`, `actor`, `url` (https only) | Links |
| `details_json` | Free-form object with `schema_version` (1); > 8 KiB becomes `{"schema_version": 1, "truncated": true}` |
| `search_lc` | Lower-cased title/summary/agent/repo/actor for `q` |

Types produced in v0.2: `agent.registered`, `agent.message`, `agent.status_changed`, `agent.heartbeat` (only when an
agent starts or resumes heartbeats after being offline; hidden by default); `project.created`, `project.updated`,
`project.status_changed`, `project.archived`, `project.repository_linked`, `project.repository_unlinked`,
`project.agent_linked`; `github.installation.connected|disconnected|revoked|suspend|unsuspend|created|new_permissions_accepted`,
`github.repository.tracked|access_granted|access_revoked|renamed|archived|unarchived|deleted|transferred|privatized|publicized`,
`github.push`, `github.pull_request.opened|reopened|ready_for_review|converted_to_draft|review_requested|merged|closed`,
`github.pull_request.review`, `github.issue.opened|closed|reopened`, `github.issue_comment`,
`github.workflow_run.completed`, `github.check_run.failed`, `github.release.published`, `github.branch.created|deleted`.

## AuditEvent

`ACCT#<a>#AUDIT` / `EVT#<ulid>`; append-only. Fields: `event_id`, `occurred_at`, `actor` (user email or id), `action`,
`target_type`, `target_id`, `details_json`. Actions: `project.created`, `project.updated`, `project.repository_linked`,
`project.repository_unlinked`, `project.agent_linked`, `project.agent_unlinked`, `github.installation_connected`,
`github.installation_disconnected`, `github.repository_tracked`, `github.repository_untracked`,
`github.repository_refresh`.

## Warning

Computed per request by `backend/correlation/service.py`; never stored. Fields: `code`, `severity`
(`error`/`warning`/`info`/`debug`), `message`, optional `agent_id`, `repo_id`, `pr_number`, `branch`, `url`.

| Code | Raised when |
| --- | --- |
| `heartbeat_lost` | Agent reports an active status (`assigned`/`working`/`testing`/`reviewing`) but connectivity is `offline` |
| `agent_blocked` / `agent_failed` | Reported status `blocked` / `failed` |
| `insufficient_information` | Active/completed agent without `git.repository`, or completed without branch or commit |
| `repository_not_connected` | Reported repository is not tracked |
| `completed_without_push` | Completed, but the reported commit/branch is not on GitHub, or the branch has no commit since `execution.started_at` |
| `status_inconsistent` | Completed with failing PR checks, or active while the PR is closed/merged |
| `pr_checks_failing`, `pr_merge_conflicts`, `pr_changes_requested` | Open PR state |
| `pr_awaiting_review` | Open, non-draft PR needing review (info after `review_waiting_hours`, debug before) |
| `branch_inactive` | Branch with an open PR or an active agent and no commit for `branch_inactive_days` |

Dashboards drop `debug` warnings and keep one warning per subject.

## Future extension points

Documented hooks only — **none of these is implemented in v0.2**.

* **Activity categories** `qa`, `deployment`, `ai`, `trello` are already accepted as `category` filter values. A new
  producer only needs a new `type` prefix (e.g. `qa.run.completed`, `deployment.succeeded`, `trello.card.moved`)
  and a call to `record_activity`; `details` carries its own `schema_version`.
* **QA runs**: implemented in v0.3 — see *v0.3 entities* below.
* **Deployments**: could use the project's `default_production_branch` and `production_url`, and record
  `deployment.*` activity.
* **Trello**: card ↔ project/agent links could be kept like `repository_ids` / `agent_ids` (string sets on the
  project) plus `trello.*` activity.
* **New warnings**: add a `code` in `correlation/service.py`; clients must tolerate unknown codes.
* **Agent context**: new report fields must be optional so v0.1 reports stay valid; the server rejects unknown
  top-level fields, so a new field needs a server release first.

## v0.3 entities (QA Manager, notifications, live updates)

Source of truth: `backend/qa/keys.py` (key layout), `backend/qa/*.py` (rules, in each module's docstring),
`frontend/src/types/qa.ts` (exact JSON shapes), `docs/qa-manager/api-contract.md`. User guides:
[../qa-manager/overview.md](../qa-manager/overview.md). Decisions: [ADR-0014](adr/0014-qa-manager-single-table.md)
to [ADR-0018](adr/0018-notifications-inbox.md).

All QA items of a project share the partition `ACCT#<account_id>#QA#<project_id>` in `pml-platform` and carry
`account_id` and `project_id`. Ids are prefixed ULIDs.

| Entity | sk | Id prefix | Notes |
| --- | --- | --- | --- |
| QASettings | `SETTINGS` | — | `require_verification_to_close`, `default_gates`, `evidence_retention_days`, `version`; defaults when absent |
| Defect counter | `SEQ#defect` | — | Atomic counter for `DEF-<n>` |
| TestPlan | `PLAN#<plan_id>` | `tpl_` | Versioned; `gsi1` entry for the first agent tester |
| TestPlanCase | `PLANCASE#<plan_id>#<case_id>` | — | `position`, optional `pinned_version` |
| TestCase | `CASE#<case_id>` | `tc_` | Head: `current_version`, `version`, `latest_*` result fields |
| TestCaseVersion | `CASEV#<case_id>#<n:06d>` | — | Immutable content snapshot |
| TestRun | `RUN#<run_id>` | `trn_` | Commit, environment, counts, `case_results` map |
| TestExecution | `EXEC#<run_id>#<case_id>` | — | `case_snapshot`, embedded step results (TestStepResult), `finalized`, `corrections` |
| Execution correction | `EXECHIST#<run_id>#<ulid>` | — | Immutable |
| Defect | `DEFECT#<defect_id>` | `def_` | `key` = `DEF-<n>`; `gsi1` entry when assigned to an agent |
| DefectHistory | `DEFHIST#<defect_id>#<ulid>` | — | Immutable |
| EvidenceAttachment | `EVID#<evidence_id>` | `evd_` | `pending` / `available` / `rejected`; TTL from evidence retention; object in S3 |
| Report upload grant | `UPLOAD#<upload_id>` | `upl_` | 24 h TTL; bound to one report |
| AutomatedTestReport | `AREPORT#<report_id>` | `aqr_` | Totals, outcome, workflow conclusion; TTL `QA_REPORT_RETENTION_DAYS` |
| AutomatedTestSuite | `ASUITE#<report_id>#<n:04d>` | — | Same TTL |
| AutomatedTestResult | `ARESULT#<report_id>#<n:06d>` | — | Same TTL; ≤ 5,000 per report |
| RegressionRule | `RRULE#<rule_id>` | `rrl_` | ≤ 200 per project |
| RegressionRecommendation | `RREC#<rec_id>` | `rrc_` | `proposed` / `approved` / `rejected`, `plan_id` |
| ReleaseCandidate | `RC#<rc_id>` | `rc_` | Commits and embedded QualityGates |
| ReadinessAssessment | `ASSESS#<rc_id>#<assessment_id>` | `ras_` | Embedded QualityGateResults; immutable |
| QAApproval | `APPROVAL#<rc_id>#<approval_id>` | `apv_` | Immutable |

Outside the QA partition:

| pk | sk | Entity | TTL |
| --- | --- | --- | --- |
| `ACCT#<a>#QAAGENT#<agent_id>` (gsi1pk) | `DEFECT#<id>` / `PLAN#<id>` (gsi1sk) | Agent's QA work index | — |
| `ACCT#<a>` | `DISMISS#<notification_id>` | Notification dismissal | 90 days |
| `WSTICKET#<sha256(ticket)>` | `TICKET` | WebSocket ticket → account | 60 s |
| `ACCT#<a>#WS` | `CONN#<connection_id>` | Live WebSocket connection | ~2 h 10 min |
| `WSCONN#<connection_id>` | `CONN` | Connection → account | ~2 h 10 min |

In `pml-accounts`: `RATE#qa#<key_id>#<minute>` (QA report rate limit) and `IDEMP#<account_id>#<sha256("qa:" + key)>`
(QA idempotency, 24 h). Evidence and uploaded reports live in the QA evidence bucket under
`acct/<account_id>/projects/<project_id>/evidence/<evidence_id>` and `…/qa-reports/<upload_id>`.

Notifications are not stored: they are computed from the correlation warnings on request (see *Warning* above); only
dismissals are kept.


## v0.4 entities (Task Manager, requirements, milestones, integrations)

Source of truth: `backend/work/keys.py` and `backend/integrations/keys.py` (key layout), `backend/work/*.py` and
`backend/integrations/*.py` (rules, in each module's docstring), `frontend/src/types/work.ts` and
`frontend/src/types/integrations.ts` (exact JSON shapes), [docs/work/api-contract.md](../work/api-contract.md). User
guides: [../work/task-manager.md](../work/task-manager.md), [../integrations/overview.md](../integrations/overview.md).
Decisions: [ADR-0019](adr/0019-task-manager-single-table.md) to [ADR-0023](adr/0023-dependency-engine.md).

Work items of a project share the partition `ACCT#<account_id>#WORK#<project_id>`; integration items of an account
share `ACCT#<account_id>#INTEG`. All items carry `account_id`. Ids are prefixed ULIDs.

| Entity | Partition / sk | Id prefix | Notes |
| --- | --- | --- | --- |
| TaskWorkflow (settings) | WORK / `SETTINGS` | — | Policy: completion rule, dependency overrides, disabled transitions, QA criteria rule, WIP limits, subsystem/component catalog; `version` |
| Counters | WORK / `SEQ#task`, `SEQ#req`, `SEQ#ms` | — | `TASK-<n>`, `REQ-<n>`, `MS-<n>` |
| Task | WORK / `TASK#<task_id>` | `tsk_` | Fields in [task-manager.md](../work/task-manager.md#task-fields); embedded TaskAssignment (developer, agent, agent group), acceptance criteria with evidence, link lists, `external_refs` (TaskExternalReference); `gsi1` entry while an agent is assigned |
| TaskHistory | WORK / `TASKHIST#<task_id>#<ulid>` | — | Immutable: `create`, `update` (`changes`), `transition` (`from`, `to`, `reason`, `override`, `actor`, `actor_type`), `link` |
| TaskComment | WORK / `TASKCMT#<task_id>#<ulid>` | `tcm_` | Immutable plain text; imported comments carry `external {provider, id}` |
| TaskDependency | WORK / `DEP#<task_id>#<prereq_task_id>` | — | `type` (`prerequisite`, `blocks`, `related`), `prerequisite_project_id` |
| Reverse dependency | WORK (prerequisite's project) / `RDEP#<prereq_task_id>#<task_id>` | — | `dependent_project_id`; written with `DEP` in one transaction |
| Corrective-task claim | WORK / `CORR#<defect_id>` | — | Conditional claim: one corrective task per defect (`state`, `claim_id`, `task_id`) |
| Requirement | WORK / `REQ#<requirement_id>` | `req_` | Head; `version` = content version, `revision` = concurrency counter |
| RequirementVersion | WORK / `REQV#<requirement_id>#<version:06d>` | — | Immutable snapshot of title, description, business justification, acceptance criteria, type, priority |
| Requirement history | WORK / `REQHIST#<requirement_id>#<ulid>` | — | Immutable create / update / transition entries |
| Milestone | WORK / `MS#<milestone_id>` | `ms_` | Requirements, test plans, `depends_on`, completion criteria, `release_candidate_id`; progress is computed, not stored |
| Saved view | WORK / `VIEW#<view_id>` | `tvw_` | Filters, sort, layout; ≤ 50 per project |
| ExternalIntegration (connection) | INTEG / `CONN#<connection_id>` | `int_` | Provider, status, external account, capabilities, `write_enabled`, `write_permissions`, `auto_sync`, `callback_url`; **no credentials** |
| Binding | INTEG / `BIND#<connection_id>#<binding_id>` | `bnd_` | Board → project, list/label maps, field ownership, status policy, allowed/completion lists, `webhook_id` |
| ExternalResource + SynchronizationState | INTEG / `XRES#<connection_id>#<kind>#<external_id>` | — | `task_id`, `base` (field hashes), `external_marker`, `sync_version`, `provenance`, open conflicts, imported comment ids, custom fields |
| Task → external lookup | INTEG / `XTASK#<project_id>#<task_id>#<connection_id>#<external_id>` | — | Reverse lookup for external actions |
| SynchronizationConflict | INTEG / `CONFLICT#<conflict_id>` | `cfl_` | Field, both values, status, resolution, resolver |
| Sync run | INTEG / `SYNC#<sync_id>` | `syn_` | Type, status, counts, ≤ 20 errors; TTL 90 days |
| Webhook dedupe | INTEG / `WHEVT#<connection_id>#<event_id>` | — | TTL 7 days |
| Connection lookup | `INTEGCONN#<connection_id>` / `LOOKUP` | — | Connection → account, provider, status, callback URL (public webhook only); `gsi1pk = INTEG#ACTIVE` while auto-sync is on |
| GitHub issue import claim | INTEG / `XRES#github_issues#issue#<project_id>:<repo_id>:<number>` | — | Dedupe of issue imports per project |

Outside DynamoDB: Trello credentials in Secrets Manager, `<prefix>/integrations/<account_id>/<connection_id>`
([ADR-0021](adr/0021-integration-credentials-secrets-manager.md)). The QA `Defect` gains the additive attribute
`corrective_task_id`.

## v0.5 entities (remote orchestration)

Source of truth: `backend/execution/keys.py` and `backend/execution/jobstore.py` (key layout),
`backend/execution/common.py` (enums, defaults, job lifecycle), `backend/hosts/*.py`, `backend/rules/store.py`,
`backend/notifications/store.py`, `frontend/src/types/orchestrator.ts` (JSON shapes) and
[docs/orchestrator/api-contract.md](../orchestrator/api-contract.md). Guides: [orchestrator overview](../orchestrator/overview.md).
Decisions: [ADR-0024](adr/0024-outbound-only-host-orchestrator.md) to [ADR-0028](adr/0028-rules-engine-recommend-first.md).

Partitions: control plane `ACCT#<a>#ORCH`, jobs `ACCT#<a>#JOBS`, logs `ACCT#<a>#JOBLOG#<job_id>`, notifications
`ACCT#<a>#NTF`. All items carry `account_id`; ids are prefixed lowercase ULIDs.

| Entity | Partition / sk | Id prefix | Notes |
| --- | --- | --- | --- |
| ExecutionSettings | ORCH / `SETTINGS` | — | Remote execution and automatic dispatch **off**, emergency stop, approval, thresholds, lease, attempts, log retention; `version` (defaults with version 1 when never saved) |
| ProjectExecutionPolicy | ORCH / `PROJEXEC#<project_id>` | — | `execution_enabled` (off), `kill_switch`, `automatic_dispatch_enabled`, `allowed_repositories`, `allowed_providers`, `require_approval`; `version` |
| HostEnrollment | ORCH / `ENROLL#<token_id>` | `enr_` | Name, expiry, used/revoked, project ids; **no secret** (hash in `ENROLLKEY#`) |
| Host | ORCH / `HOST#<host_id>` | `hst_` | Facts (hostname, OS, architecture, capacity), versions, providers, mode, flags (`enabled`, `execution_enabled` off, `maintenance`), limits, tags, last heartbeat and utilization; status computed at read time |
| HostCredential | ORCH / `HOSTCRED#<host_id>#<key_id>` | — | Metadata only (created, rotated, revoked); hash in `HOSTKEY#<key_id>` |
| HostHeartbeat sample | ORCH / `HOSTHB#<host_id>#<ulid>` | — | ≤ 1 per 5 minutes, TTL 7 days |
| Host audit | ORCH / `HOSTAUDIT#<host_id>#<ulid>` | — | Enrollment, rotation, revocation, toggles |
| WorktreeRegistration | ORCH / `WTREE#<host_id>#<worktree_id>` | — | Repository reference, branch, head, dirty, stale, job, owner; no path; TTL 7 days |
| AgentProfile | ORCH / `AGENTP#<agent_profile_id>` | `agp_` | Configured execution agent: provider, role, projects, host, execution profile, capabilities, languages, repositories, limits, branch strategy, env names, approval policy, optional `reporting_agent_id`; separate from monitoring agents |
| ExecutionProfile | ORCH / `EXECP#<execution_profile_id>` | `exp_` | Provider + fixed `command_template` + validated `parameters`, env allowlist, limits, `acknowledge_unverified` |
| PromptTemplate / PromptVersion | ORCH / `PROMPT#<template_id>`, `PROMPTV#<template_id>#<version:06d>` | `ptm_` | Head and immutable versions; built-ins are virtual and read-only |
| WorkflowRule | ORCH / `RULE#<rule_id>` | `rul_` | Trigger, conditions, action, parameters, mode, project scope, enabled; `version` |
| WorkflowExecution | ORCH / `RULEEXEC#<rule_id>#<ulid>` | `rux_` | Outcome per evaluated event; TTL 90 days |
| Rule idempotency guard | ORCH / `RULEKEY#<sha256(rule_id\|event_id)>` | — | Conditional put; TTL 90 days |
| Recommendation | ORCH / `REC#<recommendation_id>` | `rec_` | `pending` → `applied` / `dismissed`; TTL 90 days |
| ExecutionJob | JOBS / `JOB#<job_id>` | `job_` | Task, agent, host, provider, profiles, repository, branches, working directory reference, prompt, `prompt_hash`, `execution_hash`, approval hashes, limits, priority, schedule, status, attempt, `fence`, `lease_id`, lease expiry, timestamps, result, error, `cancel_requested`; `version` |
| Job history | JOBS / `JOBHIST#<job_id>#<ulid>` | — | Immutable status changes with actor and reason |
| ExecutionApproval | JOBS / `APPROVAL#<job_id>#<ulid>` | `jap_` | Approver, time, `prompt_hash`, `execution_hash` |
| ExecutionAttempt (agent session) | JOBS / `ATTEMPT#<job_id>#<attempt:04d>` | — | Host, lease, fence, timings, outcome, log byte budget |
| Slot sets | JOBS / `SLOT#HOST#<host_id>`, `SLOT#AGENT#<agent_profile_id>` | — | String set of leased job ids; capacity condition of the claim transaction |
| ExecutionEvent | JOBLOG / `EV#<attempt:04d>#<seq:08d>` | — | stdout/stderr/event, level, message (redacted), stage, data; idempotent put; TTL `log_retention_days` |
| ExecutionArtifact | JOBLOG / `ART#<attempt:04d>#<artifact_id>` | `art_` | Pointer to private S3 `acct/<a>/jobs/<job_id>/…` |
| StoredNotification | NTF / `N#<ulid>` | `ntf_` | Type, severity, title, body, project, link, read state; TTL 90 days |
| Notification guards | NTF / `NTFKEY#<sha256>`, `NTFRATE#<YYYYMMDDHH>` | — | Dedupe (1 hour) and flood counter (100 per hour) |
| NotificationPreferences | NTF / `PREFS` | — | `muted_types`, `min_severity`, `email` (false; not available) |

Global lookups (no account in the request yet): `HOSTKEY#<key_id>` / `LOOKUP` (account, host, key hash, status,
grace), `ENROLLKEY#<token_id>` / `LOOKUP` (account, token hash, expiry, used; TTL), `HOSTREQ#<host_id>#<request_id>` /
`SEEN` (replay guard, TTL 1 day). Maintenance markers: `JOBDEADLINE#<shard>` / `<deadline>#<account_id>#<job_id>`.

Job statuses: `draft`, `awaiting_approval`, `queued`, `scheduled`, `claimed`, `starting`, `running`, `cancelling`,
`cancelled`, `completed`, `failed`, `timed_out`, `interrupted`, `recovery_required`, `expired`
([lifecycle](../orchestrator/jobs-and-approvals.md#lifecycle)). Host statuses: `online`, `delayed`, `offline`, `busy`,
`maintenance`, `disabled`, `unknown`. Job completion never changes the task's status; it adds task history with actor
type `agent` and agent-sourced links.
