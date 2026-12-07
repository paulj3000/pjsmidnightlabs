# ADR-0022: Field ownership instead of last-write-wins synchronization

* Status: Accepted (v0.4)

## Context
Tasks synchronized with Trello cards can change on both sides. Last-write-wins silently discards one side's edit,
depends on clock skew and event ordering, and can let an external tool move work into "done". Midnight Labs must also
never let an external system verify, complete, archive or delete work.

## Options considered
1. **Last-write-wins by timestamp.** Simple; loses data and is order-dependent.
2. **Always prefer one side.** Predictable but too rigid: teams plan in Trello and develop in Midnight Labs.
3. **Explicit per-field ownership with three-way comparison and user-resolved conflicts (chosen).**

## Decision
* Each binding has `field_ownership` for `title`, `description`, `status`, `due_date`, `labels`, `assignees` with
  owners `external`, `midnight_labs`, `shared` or `none` (defaults: text, due date and labels external; assignees and
  status not synchronized).
* Status is governed separately by `status_sync_policy` (`none` default, `import_only`, `export_verified_only`).
  Verified, completed and archived can never be mapped from an external list; moving a card into a completion list
  requires a user-verified task and `export_verified_only`.
* Per external item the engine keeps `base` (per-field value hashes last agreed), `external_marker`, `sync_version` and
  `provenance`. An `external` field is applied when the external hash differs from `base`; `midnight_labs` fields are
  never imported; a `shared` field that differs from `base` on **both** sides opens a `SynchronizationConflict`
  instead of writing either side.
* Users resolve conflicts with `keep_external`, `keep_midnight_labs` (optionally exporting, if authorized) or
  `dismiss`; every resolution is audited.
* Loop prevention: our own writes store their resulting hashes in `base`, so echoes compare equal. Duplicate events are
  dropped via `WHEVT` claims; out-of-order events are handled by re-reading the item and skipping states older than
  `external_marker`.
* Midnight Labs always owns execution history, QA evidence, verification and dependencies.

## Consequences
+ No silent data loss; the user sees and decides every real conflict.
+ Order-independent and idempotent processing.
+ External tools cannot complete or verify work.
− Users must choose ownership deliberately; `external` ownership means a Midnight Labs edit of that field is replaced
  when the card changes again.
− Conflicts need attention in the UI; unresolved conflicts keep the field out of sync.
