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
| `task.blocked`, `task.ready_for_qa`, `qa.failed`, `defect.critical`, `github.check_failed`, `github.merge_conflict`, `sync.failed`, `milestone.at_risk` | Rules with the `notify` action (and the computed v0.3 warnings) | per rule |
| `rule.notify` | A `notify` rule without a specific type | per rule |
| `budget.warning` | A budget crossed a warning threshold (once per threshold per UTC bucket) — v0.5.1 | warning |
| `budget.exhausted` | A budget reached 100 %, or a job was cancelled on lease renewal for a budget limit — v0.5.1 | critical |

Severities: `info`, `warning`, `critical`.

## Inbox

* Filters: `project_id`, `severity`, `status` (`unread` or `all`).
* `POST /v1/notifications/{notificationId}/read`, `POST /v1/notifications/read-all`.
* Stored notifications expire after 90 days. Links point to the job, host or task.

## Preferences

`GET|PUT /v1/notifications/preferences`: `{muted_types: [...], min_severity: "info"|"warning"|"critical", email: false}`.
Preferences apply when a notification is created (muted or below the minimum severity: not stored) and again when
the inbox is read (a later mute also hides older items). Changes are audited.

**Email is not available in v0.5**: `email: true` is rejected with a validation error.

## Flood control

* **Duplicate suppression:** each notification has a dedupe key (for jobs: type, job, attempt and status) guarded by
  a conditional `NTFKEY#` item; the same key inside one hour is dropped.
* **Rate cap:** at most 100 stored notifications per account per hour (atomic counter); above it new ones are dropped
  until the next hour.
* `notify` never raises: a failed or suppressed notification never breaks the change that caused it.

Storage: `ACCT#<account_id>#NTF` (`N#<ulid>`, `NTFKEY#<hash>`, `NTFRATE#<hour>`, `PREFS`); see
[database](../architecture/database.md).
