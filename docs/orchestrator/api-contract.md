# v0.5 API contract — Remote Orchestrator, Host Manager, Jobs, Rules, Notifications

Shared contract for every v0.5 workstream. Keys: `backend/execution/keys.py`. Enums, defaults and job
lifecycle: `backend/execution/common.py`. TypeScript: `frontend/src/types/orchestrator.ts`.
Conventions are the same as `docs/work/api-contract.md` (envelope, account only from the token, 404 for
malformed/foreign ids, `expected_version` → 409, bounded reads, plain-text rendering, activity + audit).

**Safety defaults.** `remote_execution_enabled`, `automatic_dispatch_enabled`, project `execution_enabled`
and host `execution_enabled` are all `false` until a user enables them. A job can be claimed only when
*all* of these hold: account remote execution on, no account emergency stop, project execution on and its
kill switch off, host enabled + execution enabled + not in maintenance, the host's local config also enables
execution (reported in heartbeats), agent profile enabled, provider allowed by the project, repository in
the project's `allowed_repositories`, job approved (when approval is required) with an unchanged `prompt_hash`.
The website never sends a command string: a job names an execution profile whose `command_template` is one of
`COMMAND_TEMPLATES`, with validated parameters; the Orchestrator maps templates to argv lists locally.

## A. Host-facing Orchestrator API (`orchestrator_api/handler.py`, own Lambda, no Cognito)

Auth: `Authorization: Bearer pmlh_<key_id>_<secret>` (host credential; same format/hashing rules as API keys:
only a hash is stored, in the `HOSTKEY#` lookup). Reporting API keys (`pml_live_…`) are rejected here, and host
credentials are rejected by `/v1/report`. Every mutating request carries `X-PML-Request-Id` (UUID) and
`X-PML-Timestamp` (ISO-8601, within ±300 s); a repeated request id is rejected `409 duplicate_request`
(except `complete`, which is idempotent per job attempt). Host credentials only act on their own host and
the jobs leased to it.

| Method | Path | Body → Response |
| --- | --- | --- |
| POST | `/v1/orchestrator/register` | **enrollment token auth** (`Authorization: Bearer pmle_<token_id>_<secret>`) + host facts → `201 {host_id, credential, config}`. Token single-use (conditional), expiring, audited. |
| GET | `/v1/orchestrator/config` | → `HostConfig` |
| POST | `/v1/orchestrator/heartbeat` | `Heartbeat` → `{status, config_version, cancel_job_ids, emergency_stop}` |
| POST | `/v1/orchestrator/jobs/claim` | `{max_jobs: 1}` → `{jobs: [JobAssignment]}` (empty when not eligible) |
| POST | `/v1/orchestrator/jobs/{jobId}/lease` | `{lease_id, fence, status?: "starting"|"running", stage?}` → `{lease_expires_at, cancel_requested}`; stale lease/fence → `409 stale_lease` |
| POST | `/v1/orchestrator/jobs/{jobId}/events` | `{lease_id, fence, attempt, events: [JobEventIn]}` (≤200) → `{accepted, duplicates}` |
| POST | `/v1/orchestrator/jobs/{jobId}/complete` | `{lease_id, fence, attempt, outcome, exit_code?, summary?, commits?, pull_requests?, branch?, usage?, side_effects_possible?, worktree?}` → `{status}` idempotent |
| POST | `/v1/orchestrator/worktrees` | `{worktrees: [WorktreeReport]}` → `{accepted}` |
| POST | `/v1/orchestrator/credentials/rotate` | → `{credential, expires_previous_at}` (old key valid for a 15-minute grace period) |
| POST | `/v1/orchestrator/unregister` | → `{status:"deregistered"}` (credentials revoked, host disabled) |

Host facts (register / heartbeat): `{hostname, display_name?, os, os_version, architecture, cpu_count,
memory_mb, disk_total_mb, disk_free_mb, orchestrator_version, providers: [{provider, available, version?,
authenticated?: true|false|null}], operation_mode, local_execution_enabled, max_concurrent, tags?}`.
Never sent: usernames, home paths, environment variables, file listings, IP addresses. Provider `version` is a short token (`2.1.0`); the server reduces a raw `--version` line to its version token (or drops it).
v0.5.1 adds an optional `capabilities` object per provider (`installed, enabled, verified, version, auth_status: authenticated|unauthenticated|unknown, execution_available, cost_enforcement: provider_reported|estimated|subscription|unknown, usage_reporting: tokens_and_cost|tokens|none|unknown, live_usage, cancellation: process_group|none, resource_isolation: provider_sandbox|none`); the server keeps known keys with valid values and drops anything else (never a 422). A v0.5.1 host needs a v0.5.1 server (a v0.5.0 server rejects the new key). See [provider CLI verification](provider-cli-verification.md).

Heartbeat `cancel_job_ids`: reported jobs the host must stop — cancel requested / emergency stop on a job leased to it, or a job it no longer owns (no longer leased, leased to another host or under another lease id). `WorktreeReport`: `{worktree_id ([A-Za-z0-9][A-Za-z0-9._-]{0,127}), repository_ref, branch?, head_sha?, dirty, stale, job_id?, owner: orchestrator|owner}` (≤200 per request; the server stamps the report time).

`Heartbeat` adds `{cpu_percent, memory_percent, disk_percent, running_jobs: [{job_id, attempt, lease_id, fence,
stage}], agents: [{agent_profile_id, state: "idle"|"busy"|"unavailable"}], conflicts: [{kind: "tmux_session"|
"process", description}], errors: [{at, message}]}`.

`JobAssignment`: `{job_id, attempt, lease_id, fence, lease_expires_at, lease_seconds, project_id, task_id,
task_key, agent_profile_id, provider, command_template, parameters: {model?, max_turns?, sandbox?,
allowed_tools?}, repository, base_branch, target_branch, working_directory_ref, prompt, prompt_hash,
acceptance_criteria: [str], limits: {max_duration_seconds, max_output_bytes, max_cost_usd?},
env_allowlist: [str]}`. `working_directory_ref` names a repository entry in the host's local config; it is
never a filesystem path chosen by the website. The website sends the job's `owner/repo` here; the host resolves it to the single local entry whose `repository` setting matches (or to an entry of that name).

`JobEventIn`: `{seq (monotonic per attempt), at, stream: "stdout"|"stderr"|"event", level, message (≤8000,
already redacted), stage?, data? (small object)}`. Server re-applies redaction (tokens, keys, `Authorization`
values, AWS keys, private keys) and caps per-attempt bytes (`MAX_LOG_BYTES_PER_ATTEMPT`; overflow → one
`truncated` event). Larger artifacts go to private S3 under `acct/<a>/jobs/<job_id>/<attempt>/`.

Claim algorithm: query `ACCT#<a>#JOBQ#<host_id>` (gsi1) in priority order, skip `not_before` in the future,
re-check all eligibility rules and host capacity (`running < max_concurrent`), then one conditional update
`status IN (queued, scheduled) AND fence = :f` → `claimed`, `fence = :f + 1`, new `lease_id`, lease expiry,
`attempt` record; queue gsi removed, lease gsi set. Two hosts can never both win.
Lease expiry (maintenance evaluator, every minute): `claimed`/`starting` → back to `queued` (attempt counted,
`max_attempts` → `failed`); `running`/`cancelling` → `recovery_required` (never auto-restarted: side effects possible).
Host restart: a heartbeat listing no running jobs for a leased job → `interrupted` if pre-execution else
`recovery_required`. A `complete` with `side_effects_possible: true` and outcome `interrupted` → `recovery_required`.

## B. Dashboard routes (Cognito)

Settings, policies and kill switches (`execution/settings.py`):

| Method | Path | Notes |
| --- | --- | --- |
| GET/PUT | `/v1/execution/settings` | enabling `remote_execution_enabled` or `automatic_dispatch_enabled` requires `confirm: "ENABLE REMOTE EXECUTION"`; audited |
| POST | `/v1/execution/emergency-stop` | `{reason}` → stop on, cancel requested on every leased job, queued jobs held; audited |
| POST | `/v1/execution/emergency-stop/clear` | `{reason, confirm}` |
| GET/PUT | `/v1/projects/{projectId}/execution-policy` | project policy; enabling requires `confirm` |

Hosts (`hosts/*.py`):

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/hosts` | with computed status, utilization, slots |
| POST | `/v1/hosts/enrollment-tokens` | `{name?, ttl_seconds?, project_ids?}` → `201 {token_id, token (once), expires_at, install_command}` |
| GET | `/v1/hosts/enrollment-tokens` | active tokens, no secrets |
| DELETE | `/v1/hosts/enrollment-tokens/{tokenId}` | revoke unused token |
| GET/PATCH | `/v1/hosts/{hostId}` | PATCH: `display_name, tags, maintenance, enabled, execution_enabled (needs confirm), max_concurrent, supported_project_ids, thresholds` |
| POST | `/v1/hosts/{hostId}/revoke-credentials` | revoke all host keys (host must re-enroll) |
| POST | `/v1/hosts/{hostId}/deregister` | revoke + disable + cancel leased jobs |
| GET | `/v1/hosts/{hostId}/heartbeats` | samples (resources over time) |
| GET | `/v1/hosts/{hostId}/audit` | host audit trail |
| GET | `/v1/hosts/{hostId}/worktrees` | reported worktrees |
| GET | `/v1/infrastructure/overview` | registered/online/offline, slots, running agents, queued/failed jobs, utilization, versions, warnings, recent activity |

Host status is computed at read time: `disabled` (enabled false) > `maintenance` > `offline`
(no heartbeat for `offline_after_seconds`) > `delayed` (`delayed_after_seconds`) > `busy` (no free slot) >
`online`; `unknown` before the first heartbeat.

Agent and execution profiles (`execution/profiles.py`):

| Method | Path |
| --- | --- |
| GET/POST | `/v1/agent-profiles` |
| GET/PATCH | `/v1/agent-profiles/{agentProfileId}` |
| GET/POST | `/v1/execution-profiles` |
| GET/PATCH | `/v1/execution-profiles/{executionProfileId}` |

AgentProfile: `{agent_profile_id, name, description, project_ids, host_id, provider, execution_profile_id,
model?, role, capabilities, languages, repositories, max_duration_seconds, max_concurrent, max_cost_usd?,
branch_strategy, env_refs (allowlisted variable *names* only), approval_policy: "always"|"policy",
reporting_agent_id? (links to the existing monitoring agent), enabled, version}`. Sessions are the jobs' attempts.
ExecutionProfile: `{execution_profile_id, name, provider, command_template, parameters, env_allowlist,
max_duration_seconds, max_output_bytes, version}`; `copilot_cli` requires `acknowledge_unverified: true`.
Parameters are validated per template (no free-form flags; permission-bypass options do not exist in the schema).

Prompt templates (`execution/prompts.py`):
`GET|POST /v1/prompt-templates`, `GET|PATCH /v1/prompt-templates/{templateId}`,
`GET /v1/prompt-templates/{templateId}/versions`, `POST /v1/prompt-templates/{templateId}/render`
(`{project_id, task_id, agent_profile_id?, constraints?}` → `{prompt, variables, missing}`). Rendering is
deterministic `{{variable}}` substitution of `PROMPT_VARIABLES` only (no expressions, no includes); untrusted
task/external text is inserted inside a clearly delimited block labelled as untrusted data. Built-in default
templates exist for every `PROMPT_KINDS` entry (read-only, copyable).

Jobs (`execution/jobs.py`, `execution/dispatch.py`, `execution/logs.py`):

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/jobs` | filters `status`, `project_id`, `host_id`, `agent_profile_id`, `task_id` |
| GET | `/v1/jobs/overview` | counts per status + recent |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/jobs` | `{agent_profile_id, template_id?, prompt?, base_branch?, target_branch?, scheduled_at?}` → draft (201) |
| GET/PATCH | `/v1/jobs/{jobId}` | PATCH draft/awaiting fields; changing `prompt` re-hashes and invalidates approval |
| POST | `/v1/jobs/{jobId}/submit` | draft → awaiting_approval (or queued when approval not required) |
| POST | `/v1/jobs/{jobId}/approve` | `{prompt_hash}` must equal current → queued/scheduled; audited |
| POST | `/v1/jobs/{jobId}/reject` | → draft |
| POST | `/v1/jobs/{jobId}/dispatch` | `{host_id?}` deterministic host choice; checks dependencies (`work.dependencies.unsatisfied`) |
| GET | `/v1/jobs/{jobId}/dispatch-preview` | eligible hosts with reasons (why not) |
| POST | `/v1/jobs/{jobId}/cancel` | queued → cancelled; leased → cancelling (host told via lease/heartbeat) |
| POST | `/v1/jobs/{jobId}/reschedule` | `{scheduled_at}` |
| POST | `/v1/jobs/{jobId}/retry` | from `RETRYABLE_STATUSES` → queued, new attempt |
| POST | `/v1/jobs/{jobId}/reconcile` | `recovery_required` only, `{resolution, note}` |
| GET | `/v1/jobs/{jobId}/history` | status history + approvals + attempts |
| GET | `/v1/jobs/{jobId}/events` | `after` (opaque, from previous page), `attempt`, `stream`, `level`, `q`, `limit` ≤ 500 |
| GET | `/v1/jobs/{jobId}/log-download` | presigned URL (private S3, 5 min) of a plain-text export |

ExecutionJob: `{job_id, project_id, task_id, task_key, agent_profile_id, host_id?, provider, execution_profile_id,
repository, base_branch, target_branch, working_directory_ref, prompt, prompt_hash, acceptance_criteria,
limits, priority, scheduled_at?, status, attempt, fence, lease_id?, lease_expires_at?, created_at, submitted_at?,
approved_at?, approved_by?, claimed_at?, started_at?, finished_at?, result: {outcome, exit_code, summary,
commits, pull_requests, branch, usage: {provider_reported?, estimated?}}?, error?, cancel_requested, version}`.
Job completion never completes or verifies the task: it records task history (actor_type `agent`),
`actual_duration_seconds`, links reported commits/PRs (`tasks.update_links(source="agent")`) and lets rules recommend next steps.

Rules (`rules/*.py`): `GET|POST /v1/rules`, `GET|PATCH /v1/rules/{ruleId}`, `POST /v1/rules/{ruleId}/dry-run`
(`{event}` → what would happen), `GET /v1/rules/{ruleId}/executions`, `GET /v1/recommendations`,
`POST /v1/recommendations/{recommendationId}/apply`, `POST /v1/recommendations/{recommendationId}/dismiss`.
Catalogue (`rules/catalogue.py`): triggers `agent.available, github.pr_opened, github.checks_passed,
qa.execution_failed, task.dependency_completed, host.offline, job.failed, qa.test_passed, defect.verified,
task.ready_for_qa`; actions `notify, recommend_transition, recommend_corrective_task, reevaluate_blocked,
flag_jobs, recommend_external_update`. `mode: "recommend"` (default) or `"automatic"` — automatic is allowed
only for `notify`, `reevaluate_blocked`, `flag_jobs`. Idempotency key `rule_id + event_id`; events caused by a rule
carry `origin: rule` and never trigger rules (loop prevention). Rules are evaluated from `record_activity`
(fail-safe; never blocks the original request). Rules are project-specific (`project_id`) or account-wide.
v0.5.1: transactional outbox (`RULEOBX#`, committed with the activity event) and durable executions
`RULEEXEC#<rule_id>#<event_id>` with `state: pending|processing|completed|failed|dead_letter`, `attempts`,
`max_attempts`, `next_attempt_at`, `last_error`, `retryable`; at-least-once processing with idempotent actions,
retries with backoff, dead letter + `rule.failed` notification, lease reconciliation by the every-minute maintenance
schedule. `GET /v1/rules/executions?state=&rule_id=` (all rules, with `counts`) and
`POST /v1/rules/{ruleId}/executions/{executionId}/retry` (audited). The 50-rule limit is enforced atomically
(`RULECOUNT` counter in the same transaction). See [rules](rules-and-recommendations.md#reliability-v051).

Notifications v2 (`notifications/*`, backward compatible with v0.3 computed notifications + dismiss):
`GET /v1/notifications` adds stored notifications, `unread` flags, filters `project_id`, `severity`, `status`
(`unread|all`); `POST /v1/notifications/{notificationId}/read`, `POST /v1/notifications/read-all`,
`GET|PUT /v1/notifications/preferences` (`{muted_types: [], min_severity, email: false}`).
Stored: `ACCT#<a>#NTF` / `N#<ulid>` with `dedupe_key` (`NTFKEY#<hash>` conditional put, 1-hour window), TTL 90 days.
Types: `job.started, job.completed, job.failed, agent.heartbeat_lost, host.offline, job.awaiting_approval,
job.recovery_required, task.blocked, task.ready_for_qa, qa.failed, defect.critical, github.check_failed,
github.merge_conflict, sync.failed, milestone.at_risk, rule.notify, budget.warning, budget.exhausted` (the two
`budget.*` types are v0.5.1). Flood control: at most 100 stored per account per hour.

github.merge_conflict, sync.failed, milestone.at_risk, rule.notify` + v0.5.1 `agent.failed, budget.warning,
budget.exhausted, rule.failed`. Flood control: at most 100 stored per account per hour. v0.5.1: optional
`idempotency_key` (`NTFIDEM#` guard in the same transaction); optional email through Amazon SES
(`GET|PUT /v1/notifications/email`, `PUT|DELETE /v1/notifications/email/projects/{projectId}`,
`GET /v1/notifications/email/deliveries`, `POST /v1/notifications/email/test`), disabled by default and
`not_configured` until the owner configures SES: see [email notifications](../notifications/email.md).

Project command center (`execution/command_center.py`): `GET /v1/projects/{projectId}/command-center` →
requirements summary, backlog/active tasks, agents and hosts, active jobs, repositories/branches/PRs, builds,
QA results, open defects, regression recommendations, milestones, readiness, recent activity, attention items.
Bounded and composed from existing services.

## C. v0.5.1 cost enforcement (additive; see [budgets.md](budgets.md))

Host-facing changes (all additive; older hosts keep working):

* `JobAssignment.limits` is always the full object below (computed at claim; the stored `job.limits` remains
  part of the approved execution hash):
  `{max_duration_seconds, max_offline_seconds, max_output_bytes, max_tokens: int|null, max_cost_usd: number|null,
  cost_enforcement: "provider_reported"|"estimated"|"subscription"|"unknown", budget_reservation_id: str|null}`.
  `max_duration_seconds` is the job's limit bounded by the account and project budget policies;
  `max_offline_seconds` (default 300, 60–3600) is how long a managed job may keep running without a successful
  lease renewal. `max_tokens` / `max_cost_usd` can only be enforced locally when the provider reports them while
  running.
* `POST /v1/orchestrator/jobs/{jobId}/lease` accepts `usage?: {provider_reported?: {cost_usd?, input_tokens?,
  output_tokens?, total_tokens?, ...}, estimated?: {...}, elapsed_seconds?, cost_kind?}` and answers
  `{lease_expires_at, cancel_requested, status, cancel: bool, cancel_reason: str|null}`. `cancel_reason` is one of
  `budget_exhausted` (provider-reported cost/tokens reached the job limit, or reported spend pushed a shared
  budget over its limit), `time_limit` (server-side: `now - started_at > max_duration_seconds`, or the reported
  `elapsed_seconds`), `emergency_stop`, `execution_stopped` (account/project/host execution turned off) or
  `cancel_requested` (user cancel). On `cancel: true` the host stops the job's process tree and completes it as
  `cancelled` (with `side_effects_possible` when the agent had started). Estimated numbers never cancel a job.
* `complete.usage` keeps its shape and may add `cost_kind` (same enum) and `elapsed_seconds`.
* Claim: the claim transaction also reserves the job's budget (see below); a claim refused only by a budget
  condition leaves the job queued and is skipped (the host sees fewer jobs, never an error).

Dashboard routes (Cognito; all under the caller's account; foreign ids → 404; writes audited):

| Method | Path | Body → Response |
| --- | --- | --- |
| GET | `/v1/budgets/settings` | → `BudgetSettings` (defaults when unset, `version: 1`) |
| PUT | `/v1/budgets/settings` | `{daily_limit_usd?, monthly_limit_usd?, warning_thresholds?, require_hard_cost_limit?, default_job_estimate_usd?, max_job_duration_seconds?, max_offline_seconds?, expected_version?}` → `BudgetSettings` |
| GET | `/v1/projects/{projectId}/budget-policy` | → `ProjectBudgetPolicy` |
| PUT | `/v1/projects/{projectId}/budget-policy` | `{daily_limit_usd?, monthly_limit_usd?, require_hard_cost_limit?, cost_limit_exception?, cost_limit_exception_reason?, max_job_duration_seconds?, expected_version?}` (a true exception requires a reason; granting/revoking is audited) |
| GET | `/v1/agent-profiles/{agentProfileId}/budget` | → `{agent_profile_id, daily_limit_usd, monthly_limit_usd, version}` |
| PUT | `/v1/agent-profiles/{agentProfileId}/budget` | `{daily_limit_usd?, monthly_limit_usd?, expected_version?}` |
| GET | `/v1/budgets/status` | `project_id?`, `agent_profile_id?` → `{timezone: "UTC", day, month, day_resets_at, month_resets_at, account, projects, agent_profiles, providers, cost_kinds}`; every scope has `day` and `month` buckets `{limit_usd, committed_usd, provider_reported_usd, estimated_usd, reserved_usd, remaining_usd, percent_used, exhausted, includes_estimates, jobs: {reserved, settled, released, subscription, unknown}, tokens_reported}` |
| GET | `/v1/budgets/events` | `limit` ≤ 200, `cursor`, `project_id?`, `job_id?`, `type?` → newest first `{event_id, type, at, ...}` |
| GET | `/v1/jobs/{jobId}/budget` | → `{cost_kind, cost_kind_label, hard_cost_enforcement, provider_note, limits (as assigned), policy: {hard_limit_required, satisfied, problems, policy_exception, policy_exception_reason}, reservations: [...], status_reasons}` |

Money is USD with up to 6 decimals; `null` limit = no limit. `daily_limit_usd` must not exceed
`monthly_limit_usd`. Thresholds: 1–5 integer percentages (default `[50, 80, 100]`).

Execution profiles add `max_cost_usd?` (0–10000), `max_tokens?` (1–100,000,000) and, for `custom` only,
`cost_kind?`. A job's `limits.max_cost_usd` is the lower of the agent and execution profile values;
`limits.max_tokens` comes from the execution profile.

Errors: `POST /v1/jobs/{jobId}/submit` → `409 hard_cost_limit_unsupported` (details list each reason) when the
project or account requires a hard cost limit and the job cannot satisfy it, unless the project has an audited
`cost_limit_exception`. Dispatch / dispatch preview / claim add the same reasons and exhausted-budget reasons
(`409 not_dispatchable` on dispatch).

Data (`ACCT#<a>#BUDGET`): `SETTINGS`, `PROJPOLICY#<project_id>`, `AGENTLIMIT#<agent_profile_id>`,
`CTR#D#<YYYY-MM-DD>#<scope>#<owner_id>`, `CTR#M#<YYYY-MM>#<scope>#<owner_id>`, `RES#<job_id>#<attempt:04d>`,
`EVT#<ulid>` (TTL 90 days), `GUARD#<counter sk>#<threshold>`. No new index.
