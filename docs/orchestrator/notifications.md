# Notifications (v0.5)

v0.3 introduced a computed "needs attention" inbox (heartbeat lost, failing checks, merge conflicts …) with dismissal.
v0.5 adds **stored notifications** created by subsystems and rules; both appear in the same inbox
(`GET /v1/notifications`) and the existing dismiss route keeps working.

## Types

| Type | Created by | Default severity |
| --- | --- | --- |
| `job.started` | Job enters `running` | info |
| `job.completed` | Job `completed` | info |
| `job.failed` | Job `failed` or `timed_out` | critical |
| `job.awaiting_approval` | Job submitted for approval | warning |
| `job.recovery_required` | Job needs reconciliation | critical |
| `agent.heartbeat_lost` | A lease expired before the agent started (requeued or failed) | warning |
| `host.offline` | Host health evaluator (once per online → offline transition) | warning |
| `agent.failed` | Activity `agent.status_changed` to `failed` (v0.5.1, derived) | critical |
| `task.blocked` / `task.ready_for_qa` | Activity `work.task_transitioned` to that status (v0.5.1, derived), and rules | warning / info |
| `defect.critical` | Activity `qa.defect_created` with severity `critical` (v0.5.1, derived), and rules | critical |
| `github.check_failed` | Activity `github.workflow_run.completed` with a failed conclusion (v0.5.1, derived), and rules | warning |
| `sync.failed` | Activity `<provider>.sync.conflict` / `.sync.status_not_applied` (v0.5.1, derived), and rules | warning |
| `budget.warning`, `budget.exhausted` | The budgets feature (v0.5.1) | warning / critical |
| `rule.failed` | A workflow-rule execution was dead-lettered (v0.5.1) | warning |
| `qa.failed`, `github.merge_conflict`, `milestone.at_risk` | Rules with the `notify` action (and the computed v0.3 warnings) | per rule |
| `rule.notify` | A `notify` rule without a specific type | per rule |
| `budget.warning` | A budget crossed a warning threshold (once per threshold per UTC bucket) — v0.5.1 | warning |
| `budget.exhausted` | A budget reached 100 %, or a job was cancelled on lease renewal for a budget limit — v0.5.1 | critical |

"Derived" notifications come from `notifications/from_activity.py`, called after an activity event is committed;
each carries an idempotency key from the event id, so a replayed event never notifies twice. Types that already have
a direct producer (jobs, hosts, budgets) are not derived.

Severities: `info`, `warning`, `critical`.

## Inbox

* Filters: `project_id`, `severity`, `status` (`unread` or `all`).
* `POST /v1/notifications/{notificationId}/read`, `POST /v1/notifications/read-all`.
* Stored notifications expire after 90 days. Links point to the job, host or task.

## Preferences

`GET|PUT /v1/notifications/preferences`: `{muted_types: [...], min_severity: "info"|"warning"|"critical", email: false}`.
Preferences apply when a notification is created (muted or below the minimum severity: not stored) and again when
the inbox is read (a later mute also hides older items). Changes are audited.

`email: true` is still rejected here: email is configured separately (v0.5.1, optional Amazon SES,
`GET|PUT /v1/notifications/email`), see [email notifications](../notifications/email.md). It is disabled by default
and unavailable (`not_configured`) until the platform owner configures an SES identity.

## Flood control

* **Duplicate suppression:** each notification has a dedupe key (for jobs: type, job, attempt and status) guarded by
  a conditional `NTFKEY#` item; the same key inside one hour is dropped.
* **Rate cap:** at most 100 stored notifications per account per hour (atomic counter); above it new ones are dropped
  until the next hour.
* **Idempotency (v0.5.1):** producers that may run more than once (workflow-rule retries, replayed events) pass an
  `idempotency_key`; the notification is written in one transaction with a permanent `NTFIDEM#` guard (TTL 90 days)
  and a repeat returns the same notification.
* `notify` never raises: a failed or suppressed notification never breaks the change that caused it.

Storage: `ACCT#<account_id>#NTF` (`N#<ulid>`, `NTFKEY#<hash>`, `NTFRATE#<hour>`, `PREFS`); see
[database](../architecture/database.md).
