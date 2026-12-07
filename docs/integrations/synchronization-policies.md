# Synchronization policies

How Midnight Labs decides what to copy between a task and an external card, and what happens when both sides change.
The short version: **every field has an owner, there is no last-write-wins, and a synchronization can never verify,
complete, archive or delete anything.** The decision is recorded in
[ADR-0022](../architecture/adr/0022-field-ownership-no-last-write-wins.md).

## Field ownership

Each binding has a `field_ownership` map for the synchronized fields:

| Field | Task field | Default owner |
| --- | --- | --- |
| `title` | `title` | `external` |
| `description` | `description` | `external` |
| `due_date` | `due_date` | `external` |
| `labels` | `labels` (and priority/type through the label maps) | `external` |
| `assignees` | `assigned_developer` (first mapped member) | `none` |
| `status` | `status` | governed by the status policy (below); off by default |

| Owner | Import (external → task) | Export (task → external) |
| --- | --- | --- |
| `external` | An external change is applied to the task | Never |
| `midnight_labs` | Never | Only through an authorized `update_card` action |
| `shared` | Applied when only the external side changed since the last sync; when **both** sides changed, a conflict is opened | Only through an authorized action |
| `none` | Never | Never |

Midnight Labs always owns, and never imports or overwrites from outside: execution history, task history, comments
written in Midnight Labs, QA evidence, acceptance-criteria evidence, verification, dependencies, requirement and
milestone links, and agent assignments.

Note on `external` ownership: an edit made in Midnight Labs to an externally owned field stays until the card's
value changes again, at which point the external value is applied (that is what ownership means). Choose `shared` for
fields people edit on both sides, so changes on both sides become conflicts instead.

## Status policy

`status_sync_policy` on the binding:

| Policy | Behaviour |
| --- | --- |
| `none` (default) | Status is never synchronized in either direction |
| `import_only` | A card in a mapped list moves the task to the mapped status through the normal workflow (status is externally owned; set `field_ownership.status = shared` to get conflicts instead when both sides moved) |
| `export_verified_only` | Status is never imported. An authorized `move_card` may move the card; moving it into a **completion list** requires the task to be verified or completed by a user |

Additional status rules, whatever the policy:

* verified, completed and archived cannot be targets of `list_status_map`, so a synchronization can never verify,
  complete or archive a task (and the Task Manager would refuse it anyway);
* an imported status move still has to be a valid workflow edge for the project and pass the dependency checks; if it
  is not, the task keeps its status and the sync run reports `status_not_applied`;
* new tasks are created in their mapped status only when it is an initial status (backlog, planning, ready for
  development); otherwise they are created and then transitioned through the workflow.

## How a change is detected

For each synchronized card, the `ExternalResource` record (`XRES#…`) keeps the **synchronization state**:

* `base`: a hash per field of the last value both sides agreed on;
* `external_marker`: the provider's change marker (Trello `dateLastActivity`) of the last applied state;
* `sync_version`: incremented on every applied change;
* `provenance`: what made the last change (`import`, `webhook`, `manual`, `reconcile`, `export`), who and which event.

On every synchronization, per field: if the external hash equals `base`, nothing changed externally. If the task
already has the external value, `base` is updated silently. Otherwise the ownership rules above decide.

## Conflicts

A conflict is created only for a `shared` field whose external value **and** task value both differ from `base`. Until
a user resolves it, neither side is changed and the task's external reference shows `conflict`; the same open conflict
is reused if the field changes again.

**Integrations → Conflicts** (`GET /v1/integrations/conflicts?project_id=…&status=open`) shows the task, the field,
both values and when it was detected. Resolutions (`POST /v1/integrations/conflicts/{conflictId}/resolve`):

| Resolution | Effect |
| --- | --- |
| `keep_external` | The external value is applied to the task (status through the workflow) |
| `keep_midnight_labs` | The task keeps its value; the external change is marked as seen. If the connection is authorized to update cards, the task value is also exported |
| `dismiss` | The external change is marked as seen; nothing changes |

Every resolution is audited with the user, field and choice.

## Loop prevention

Every write Midnight Labs makes records the resulting value hashes in `base` (imports into tasks, exports to cards).
When Trello echoes our own write back, through a webhook or the next poll, the hash equals `base` and the event is
ignored. Comments imported from Trello are remembered by id and imported once; comments we post to Trello are prefixed
with the task key.

## Duplicates and ordering

* **Duplicate webhook deliveries** are dropped: each Trello action id is claimed once (`WHEVT#…`, kept 7 days).
* **Duplicate imports** are prevented by claiming the card's `XRES` record with a conditional write before the task is
  created; a concurrent import of the same card does nothing.
* **Out-of-order events**: webhook payloads are never used as data. The processor re-reads the card from Trello, and a
  state older than `external_marker` is skipped as stale.
* **Removed tasks** are never silently re-created.

## Retries and failures

| Situation | Handling |
| --- | --- |
| Trello `429` (rate limit) | The job is re-queued with exponential backoff (≥ `Retry-After`, 10 s doubling, at most 15 minutes, up to 8 attempts); never retried in a tight loop |
| Network error or Trello `5xx` | Retried through the queue (SQS visibility timeout) |
| Trello `401` | Connection `revoked`; synchronization stops; an error notification is shown; rotate credentials to resume |
| A task change is refused (validation, version conflict) | Recorded as a run error; `base` is not advanced, so the next synchronization retries |
| Invalid or unknown queue message | Sent to the dead-letter queue with the reason |
| Missed webhook | Scheduled reconciliation (connections with `auto_sync`) and **Sync now** re-read the board |

Synchronization failures are visible as: connection `status` and `last_error`, sync runs with `partial`/`failed`
status and error entries, task external references with `sync_status: error`, and the *sync failures* count on the
task dashboard.

## Recommended setups

| Goal | Settings |
| --- | --- |
| Trello is the planning tool, Midnight Labs tracks development and QA | Defaults (`external` title/description/due/labels, status `none`), read-only token |
| Cards should follow development progress | `import_only` with lists mapped to early statuses only (backlog, ready for development, in development) |
| Report verified work back to Trello | `read,write` token, writes enabled with `move_item` only, `export_verified_only`, a *Done* list as completion list |
| Both teams edit descriptions | `description: shared`, resolve conflicts as they appear |
