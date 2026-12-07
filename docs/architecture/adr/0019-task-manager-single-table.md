# ADR-0019: Task Manager data in the platform single table

* Status: Accepted (v0.4)

## Context
v0.4 adds tasks, task history and comments, dependencies, saved views, requirements with immutable versions,
milestones and per-project workflow policy. The platform already stores projects, GitHub data, activity and the QA
Manager in the `pml-platform` single table ([ADR-0013](0013-platform-single-table.md),
[ADR-0014](0014-qa-manager-single-table.md)). Most reads are "everything of one kind in one project" (board, list,
traceability, milestone progress), plus a few account-wide views (tasks of an agent, the account task dashboard).

## Options considered
1. **New tables per entity** (tasks, requirements, milestones…). Clear ownership, but new infrastructure, IAM, backups
   and migrations for data that is always read per project.
2. **New GSIs** for every filter (status, assignee, milestone, label…). Server-side filtering, but write
   amplification and an index change on a live table.
3. **One partition per project in the existing table, bounded in-memory filtering, and the existing sparse `gsi1` for
   the one cross-project lookup (chosen).**

## Decision
* All work data of a project lives in `pk = ACCT#<account_id>#WORK#<project_id>`, built only from the authenticated
  account and a project id verified with `require_project`. Sort keys: `SETTINGS`, `SEQ#task|req|ms`,
  `TASK#<id>`, `TASKHIST#<id>#<ulid>`, `TASKCMT#<id>#<ulid>`, `DEP#<task>#<prereq>`, `RDEP#<prereq>#<task>`,
  `CORR#<defect_id>`, `REQ#<id>`, `REQV#<id>#<version:06d>`, `REQHIST#<id>#<ulid>`, `MS#<id>`, `VIEW#<id>`
  (`backend/work/keys.py`).
* Human keys (`TASK-<n>`, `REQ-<n>`, `MS-<n>`) come from atomic counters; ids are prefixed ULIDs.
* Assignments, external references and requirement links are embedded on the task; the reverse views (tasks of a
  requirement, milestone tasks) are computed by bounded reads (`MAX_ITEMS_LOADED`).
* The only account-wide index is the existing sparse `gsi1`: `gsi1pk = ACCT#<a>#TASKAGENT#<agent_id>`,
  `gsi1sk = TASK#<project_id>#<task_id>`, maintained when the agent assignment changes.
* Versioned entities use optimistic concurrency (`version`, `409 version_conflict`); requirement content changes write
  the new `REQV` snapshot and the head in one transaction; history and comments are immutable items.
* Integration data uses a separate account partition (`ACCT#<a>#INTEG`, [ADR-0020](0020-universal-integration-engine.md)).

## Consequences
+ No new table, key schema or index; the deployment is additive and rollback leaves only unused items.
+ Tenant isolation is structural: no request can address another account's partition.
+ One `Query` per entity type serves boards, lists and progress pages.
− Filtering and sorting happen in the Lambda over a bounded set; very large projects (beyond the bound) would need
  dedicated indexes later.
− Cross-project views (account dashboard) read several partitions and are bounded by a project limit.
