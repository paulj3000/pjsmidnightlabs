# Workflow rules and recommendations

A deterministic rules engine (`backend/rules/`) watches platform activity and either **recommends** an action for a
person to apply or, for a few safe actions you opt into, performs it. There is no rule language and no user code:
a rule is one catalogue trigger, optional exact-match conditions and one catalogue action with validated parameters.
Decision record: [ADR-0028](../architecture/adr/0028-rules-engine-recommend-first.md).

Pages: **Orchestrator → Rules** (list, create, edit, activate/deactivate, dry run, execution history) and
**Orchestrator → Recommendations** (pending recommendations to apply or dismiss).

## Catalogue

Triggers (from activity events):

| Trigger | Fires when | Conditions |
| --- | --- | --- |
| `agent.available` | An agent becomes available | `agent_id` |
| `github.pr_opened` | A pull request is opened | `repository`, `branch` |
| `github.checks_passed` | Required checks pass | `repository`, `branch` |
| `qa.execution_failed` | A QA execution fails | — |
| `task.dependency_completed` | A prerequisite task completes | — |
| `host.offline` | A host goes offline | `host_id` |
| `job.failed` | A job fails | `agent_profile_id`, `host_id` |
| `qa.test_passed` | A QA test passes | `case_id` |
| `defect.verified` | A defect is verified | — |
| `task.ready_for_qa` | A task becomes ready for QA | — |

Actions:

| Action | Triggers | Automatic allowed | Effect |
| --- | --- | --- | --- |
| `notify` | all | yes | Stored notification (`severity`, `message`, `notification_type`) |
| `reevaluate_blocked` | dependency completed, QA test passed, defect verified | yes | Re-checks blocked tasks' dependencies |
| `flag_jobs` | host offline | yes | Adds an investigation flag to the host's active jobs (no status change) |
| `recommend_transition` | PR opened, checks passed, ready for QA, job failed | no | Recommends a task status (`to_status`; never `verified`/`completed`) |
| `recommend_corrective_task` | QA execution failed | no | Recommends creating a corrective task for the defect |
| `recommend_external_update` | defect verified, ready for QA, PR opened | no | Recommends updating the linked Trello card / issue |

The spec examples map to the catalogue as follows: *assigned agent available → notify*; *PR opens → recommend Code
Review*; *checks pass → evaluate QA eligibility (recommend transition)*; *QA fails → recommend corrective task*;
*dependency completes → re-evaluate blocked tasks*; *host offline → flag jobs*; *job fails → notify*; *QA test passes →
re-evaluate*; *defect verified → recommend external update*.

`GET /v1/rules/catalogue` returns the catalogue with labels, condition keys and parameter schemas.

## Modes

* `recommend` (default) — a `REC#` recommendation is stored; a person applies or dismisses it. Applying performs the
  action through the owning service (Task Manager, corrective tasks, integrations) **with that person as the actor**,
  so all normal checks (dependencies, evidence, write permissions) apply.
* `automatic` — only for `notify`, `reevaluate_blocked` and `flag_jobs`. Anything that changes a task, creates work or
  writes externally is recommend-only.

No rule can approve, dispatch, cancel or create a job, change execution settings, verify or complete a task, or close
a defect.

## Safety properties

* **Durable and idempotent (v0.5.1):** every (rule, event) pair has one durable execution record
  `RULEEXEC#<rule_id>#<event_id>` created with a conditional put, so a redelivered event never runs a rule twice.
  See [Reliability](#reliability-v051) below.
* **Loop prevention:** events caused by a rule carry `origin: rule` and never trigger rules; anything recorded while a
  rule runs is ignored (depth 1). Neither writes a rule outbox entry.
* **Fail-safe:** rules can never block or fail the original request; if evaluation fails after the event was
  committed, the outbox entry stays and the scheduled processor replays it.
* **Bounded:** at most 50 rules per account, enforced **atomically** (below); one bounded query per event; most
  events match no trigger and cost nothing (no outbox write either: the cheap catalogue pre-check and a one-item
  "has rules" query run first).
* **Scoped:** a rule is account-wide or limited to one `project_id`.
* **Audited:** rule changes and user retries (`rule.execution_retried`) are audited; every execution is kept in the
  rule's execution history (90 days) with its state and outcome (`applied`, `recommended`, `skipped`, `failed`).

## Reliability (v0.5.1)

**Guarantee: at-least-once processing with idempotent actions.** Nothing here is exactly-once across systems; instead
every side effect a rule can cause is safe to repeat.

1. **Transactional outbox.** When an activity event can fire a rule, `record_activity` writes the event *and* a
   `RULEOBX#<event_id>` outbox entry in **one DynamoDB transaction**. The event can never exist without its pending
   rule work.
2. **Fan-out.** Right after the commit, the same request matches the account's rules and creates one execution record
   per matching rule (`pending`), then deletes the outbox entry. A crash before or during this step leaves the outbox
   entry; the processor replays it after a 60-second grace period (only rules that existed when the event was
   recorded are considered).
3. **Execution state machine.**

   | State | Meaning |
   | --- | --- |
   | `pending` | Recorded, waiting to be claimed (immediately, or by the processor). |
   | `processing` | Claimed with a conditional write and a 120-second lease. |
   | `completed` | Finished; `outcome` is `applied`, `recommended` or `skipped`. |
   | `failed` | The last attempt failed; retried automatically at `next_attempt_at` (backoff 30 s, 60 s, 120 s, … max 15 min). |
   | `dead_letter` | 5 attempts failed (or a permanent error such as "approval required"); a `rule.failed` notification is sent and a `system.rule_execution_dead_lettered` activity (origin `rule`) is recorded. Never retried automatically. |

4. **Processor and reconciliation.** The existing every-minute maintenance schedule (`execution.maintenance.run`,
   step `rules`) reads the sparse index `gsi1pk = RULEDUE#<shard>` (sorted by due time) and: replays stale outbox
   entries, runs due `pending`/`failed` executions, and **reclaims `processing` executions whose lease expired** (the
   worker died mid-action). A worker that keeps dying is dead-lettered after the last allowed attempt.
5. **Idempotent actions.**
   * `notify`: written with an idempotency key derived from the execution, in one transaction with a permanent
     `NTFIDEM#` guard: a repeat returns the existing notification.
   * Recommendations: the recommendation id is reserved on the execution record (conditioned on the lease) before the
     recommendation is written with `attribute_not_exists`: a repeat finds the same recommendation.
   * `flag_jobs`: setting the flag is idempotent; its activity and notification carry dedupe/idempotency keys.
   * `reevaluate_blocked`: read-only apart from notifications with per-execution idempotency keys.
   * Task transitions are only made by a user applying a recommendation; a task already in the target status counts
     as done. **External writes are never made by a rule** (`recommend_external_update` only links to the
     integration actions page), so they can never be repeated.
6. **User retry.** `POST /v1/rules/{ruleId}/executions/{executionId}/retry` puts a `failed` or `dead_letter`
   execution back to `pending` with a fresh attempt budget and runs it; the retry is audited. The Rules page lists
   executions of every rule with per-state counts (`GET /v1/rules/executions?state=&rule_id=`).
7. **Dry run is untouched:** it never writes an execution, outbox entry or idempotency key.

Error details stored on an execution are the error *code* for API errors and only the exception class otherwise
(never a message that could carry data from another system).

### Rule limit

The 50-rule limit is enforced atomically: a per-account counter item (`RULECOUNT`, attribute `n`) is incremented with
the condition `n < 50` **in the same transaction** as the rule put. Concurrent creates at the limit cannot exceed it.
Accounts created before v0.5.1 get the counter initialised once from their stored rules (conditional put). Rules
cannot be deleted today (disable them instead); if a delete route is added it must decrement the counter in the same
transaction.

## Dry run

`POST /v1/rules/{ruleId}/dry-run {event}` (Rules → rule → **Dry run**) evaluates the rule against a sample event and
returns whether it matches and the planned action, without writing anything.

## Example

```json
{
  "name": "Recommend code review when a PR opens",
  "trigger": "github.pr_opened",
  "conditions": { "repository": "example-org/example-app" },
  "action": "recommend_transition",
  "parameters": { "to_status": "code_review" },
  "mode": "recommend",
  "enabled": true
}
```

## Turning automation off

Deactivate a rule (`enabled: false`) or switch it to `recommend`. Pending recommendations stay until dismissed
(they expire after 90 days).
