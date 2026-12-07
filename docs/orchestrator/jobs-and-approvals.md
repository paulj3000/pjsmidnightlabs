# Jobs, approvals, dispatch and recovery

An **execution job** runs one development task with one agent profile. Its lifecycle is separate from the task's:
a completed job never completes or verifies the task — it records task history (actor type `agent`), the measured
duration and the reported commits and pull requests (`source: agent`), and lets [rules](rules-and-recommendations.md)
recommend next steps. A person verifies the task with evidence, as in v0.4.

Pages: **Orchestrator** (dashboard by status), **Orchestrator → New job**, job detail (prompt, approval, dispatch,
attempts, history, logs, result, linked task and GitHub activity), **Orchestrator → Prompts**.

## Lifecycle

| Status | Meaning | Leaves by |
| --- | --- | --- |
| `draft` | Created from a task; prompt rendered from a template and editable | submit, cancel |
| `awaiting_approval` | Submitted; waits for a person to approve the exact prompt | approve, reject (→ draft), cancel, expire |
| `queued` | Approved; waiting for dispatch or, once dispatched, for its host | dispatch/claim, reschedule, cancel, expire |
| `scheduled` | Approved with a future `scheduled_at` | becomes claimable at that time; cancel, expire |
| `claimed` | A host won the atomic claim; lease issued | starting/running, lease expiry (→ queued) |
| `starting` | Host is preparing the worktree; the agent has not started | running, failed, lease expiry (→ queued) |
| `running` | The agent process is running | completed, failed, timed_out, cancelling, interrupted, recovery_required |
| `cancelling` | Cancel requested; the host stops the agent at its next lease renewal or heartbeat | cancelled, completed, failed, recovery_required |
| `completed` | The agent exited successfully (says nothing about whether the task is done) | terminal |
| `failed` | Local checks failed, the agent failed or `max_attempts` was reached | retry |
| `timed_out` | Duration limit reached; the agent was stopped | retry |
| `cancelled` | Stopped or never started | terminal |
| `interrupted` | Host restarted before the agent started (no side effects) | retry, cancel |
| `recovery_required` | The agent may have changed things and the outcome is unknown | **reconcile only** |
| `expired` | Waited more than 7 days for approval or a host | retry |

Retry is allowed from `failed`, `timed_out`, `interrupted` and `expired` and starts a new attempt.

## Creating and approving

1. **Create** from a task: `POST /v1/projects/{projectId}/tasks/{taskId}/jobs` with an agent profile and optionally a
   prompt template, prompt, branches and schedule. The default target branch for the `task_branch` strategy is
   `pml/<task-key>` (for example `pml/task-42`).
2. **Review** the prompt. Task, requirement, defect and test case text appears inside a block labelled as untrusted
   data. Edit it if needed.
3. **Submit** → `awaiting_approval` (or straight to `queued` when neither the account, the project nor the agent
   profile requires approval; by default all do).
4. **Approve** with the `prompt_hash` you reviewed. If the prompt changed since you loaded it the server answers
   `409 prompt_changed` and you must review it again.

### Approval binding ([ADR-0026](../architecture/adr/0026-approval-bound-to-prompt-hash.md))

* `prompt_hash` = SHA-256 of the UTF-8 prompt. The host recomputes it and refuses a mismatch.
* `execution_hash` = SHA-256 over the prompt and everything that changes what would run: repository, base and target
  branch, working directory reference, agent profile, execution profile, provider, command template, parameters,
  environment allowlist and limits.
* An approval stores both. Claim (and dispatch) re-check that the stored approval matches both hashes *now*.
* Editing any hashed field of an approved job sends it back to `awaiting_approval` (with
  `reapprove_on_prompt_change`, the default). If an account turns that off, the carry-over is written to the job
  history — but claim still requires an approval matching the current hashes when approval is required.
* Every approval is an immutable `APPROVAL#` record (who, when, which hashes) and is audited.

## Dispatch

Manual dispatch (`POST /v1/jobs/{jobId}/dispatch`, optionally with `host_id`) chooses a host deterministically:

1. only hosts with no blocking reason: enabled, execution enabled on the website and locally, not in maintenance,
   online, the project in `supported_project_ids` (when set), the provider available, a free slot;
2. the agent profile's bound host first, then most free slots, then fewest queued jobs, then host id.

`GET /v1/jobs/{jobId}/dispatch-preview` lists every host with the reasons it is not eligible. Dispatch also requires
the account/project/agent/approval rules and the task's gating dependencies (`409 dependencies_incomplete`).

**Automatic dispatch** (maintenance evaluator, every minute) dispatches approved, undispatched jobs in priority order
only when *both* the account and the project enabled `automatic_dispatch_enabled`. Both are off by default.

There is no AI scheduling; the order is priority (`critical` … `backlog`), then `scheduled_at`/queue time.

## Claim, leases and fencing ([ADR-0025](../architecture/adr/0025-job-leases-and-fencing.md))

* The host polls `POST /v1/orchestrator/jobs/claim`. The server reads that host's queue (`ACCT#<a>#JOBQ#<host_id>`),
  re-checks **every** eligibility rule and capacity, and runs one DynamoDB transaction conditioned on
  `status IN (queued, scheduled) AND fence = :f AND host_id = :h AND version = :v` (the version of the snapshot the
  rules were checked on, so an edit landing in between makes the claim lose), with host and agent slot sets
  conditioned on `size(jobs) < max_concurrent`. The winner gets `status = claimed`, `fence = f + 1`, a new
  `lease_id` and an attempt record. Two hosts (or two pollers on one host) cannot both win.
* The lease lasts `lease_seconds` (default 300). The host renews it every `lease_seconds / 3` with
  `POST …/lease {lease_id, fence, status?, stage?}`; the response carries `cancel_requested`. A renewal that changes
  the status is also conditioned on the status it read and retried on a race, so status never moves backwards and a
  concurrent cancel (`cancelling`) is never overwritten.
* Edits, dispatch and the user's cancel are optimistic: a concurrent change makes an edit or dispatch fail with
  `409 job_changed` (reload and retry); cancel re-reads and retries by itself. See [concurrency.md](concurrency.md).
* Every lease, events and complete call must carry the current `lease_id` and `fence`. A worker whose lease expired
  and whose job was reclaimed gets `409 stale_lease`; the Orchestrator then stops the agent immediately and reports
  nothing more for that attempt.
* `complete` is idempotent per attempt: a retried completion returns the recorded status. The host persists the
  completion locally before sending it and retries until acknowledged.

### Lease expiry (maintenance evaluator, every minute)

| Status when the lease expires | Result |
| --- | --- |
| `claimed`, `starting` (agent never started) | back to `queued` for the same host, attempt counted; after `max_attempts` (default 3) → `failed` |
| `cancelling`, agent never started | `cancelled` |
| `running`, `cancelling` after start | `recovery_required` — never restarted automatically |

Writes are conditioned on the lease id, fence and expiry that were read, so a renewal that wins the race keeps the
job.

### Host restart

On start the Orchestrator reads its local SQLite state. Jobs that were running are reported as `interrupted` with
`side_effects_possible: true`; the server marks them `recovery_required`. A heartbeat that no longer lists a job
leased to the host has the same effect (`interrupted` if the agent had not started). `pml-orchestrator recover` lists
such jobs; it never restarts them.

## Recovery Required and reconciliation

`recovery_required` means the agent may have created commits, pushed a branch, opened a pull request or changed
files, and the platform cannot know whether it finished. Exactly-once execution is not possible across a network, so a
person decides:

1. Open the job: last events, attempt, host, branch and worktree reports.
2. On the host: `pml-orchestrator worktrees`, then inspect the worktree (`git -C <path> status`, `git log`).
   Check the remote branch and pull requests.
3. `POST /v1/jobs/{jobId}/reconcile` (job detail → **Reconcile**) with a `note` and one resolution:

| Resolution | Use when |
| --- | --- |
| `mark_completed_manually` | The work is there and acceptable |
| `mark_failed` | The work is incomplete or unwanted; clean up by hand |
| `retry` | Start a new attempt (a new worktree on the same branch name is refused while the old one has it checked out — remove or rename first) |
| `cancel` | Abandon the job |

Reconciliation is audited and written to the job history.

## Cancellation

* `queued`/`scheduled`/`awaiting_approval`/`draft` → `cancelled` immediately.
* Leased → `cancelling`; the host learns it from the next lease renewal or heartbeat (`cancel_job_ids`), sends
  SIGTERM to the agent's process group, SIGKILL after `cancel_grace_seconds` (default 15), and completes with outcome
  `cancelled`.
* A host that never answers: the lease expires and the job becomes `cancelled` (not started) or `recovery_required`.

## Logs

The host streams redacted stdout/stderr/event lines (≤200 per request, `seq` monotonic per attempt, 8,000 characters
per message). The server redacts again, stores events in `ACCT#<a>#JOBLOG#<job_id>` with a retention TTL
(`log_retention_days`, default 30) and caps each attempt at 5 MiB (or the job's `max_output_bytes`), then writes one
`truncated` event. The viewer pages incrementally (`after` cursor), filters by attempt, stream, level and text, and
**Download** creates a plain-text export in private S3 with a 5-minute pre-signed URL. Log text is untrusted output and
is never interpreted.

## Errors

| Code | Meaning |
| --- | --- |
| `409 prompt_changed` | Approve with the current `prompt_hash` |
| `409 approval_required` | Dispatch of an unapproved job |
| `409 not_dispatchable` | Wrong status for dispatch |
| `409 no_eligible_host` / `409 host_not_eligible` | See dispatch preview reasons |
| `409 dependencies_incomplete` | Finish or override the task's prerequisites |
| `409 invalid_transition` | The action is not valid in the current status |
| `409 version_conflict` | Reload; someone else changed the job |
| `409 stale_lease` (host) | The host's lease is no longer valid; it stops the attempt |
