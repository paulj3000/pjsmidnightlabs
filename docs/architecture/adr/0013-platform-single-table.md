# ADR-0013: One additive single table (`pml-platform`) for v0.2 data

* Status: Accepted (v0.2) — extends ADR-0006; the four v0.1 tables are unchanged

## Context
v0.2 stores projects, GitHub installations and repository data (branches, commits, PRs, reviews, issues, workflow
runs, checks, releases, tags, contributors), agent executions, hosts, activity events and an audit log. These are many
small entity types, almost all read per account or per repository, several with different retention. The production
tables `pml-accounts`, `pml-api-keys`, `pml-agents` and `pml-messages` hold live customer data with deletion
protection and must not be put at risk by the upgrade.

## Options considered
1. **Add GSIs/item types to the existing tables.** Changes key schemas or indexes of protected production tables;
   a mistake could force a table replacement.
2. **One table per entity type (10+ tables).** Simple keys, but many more resources, IAM grants, alarms and
   deployment surface, and no single place for per-repository queries.
3. **One new single table (chosen).**

## Decision
* Add `pml-platform` (PK `pk`, SK `sk`, sparse GSI `gsi1`, TTL `expires_at`, on-demand, AWS-managed encryption;
  deletion protection, PITR and Retain in production — the same defaults as the other tables). Layout:
  `backend/shared/platform_keys.py`, documented in [database.md](../database.md).
* Tenant isolation as in ADR-0007: every customer partition starts with `ACCT#<account_id>` built from the
  authenticated account, and readers re-check `account_id` on each item. The only partitions without the prefix are
  `GHINST#<id>` (installation ownership) and `GHDELIVERY#<id>` (webhook dedupe), which hold no customer data beyond
  the owning account id.
* Partitions are chosen by access pattern: account-level lists (`ACCT#a`), one partition per repository
  (`ACCT#a#REPO#id`, also the unit of purge), per agent executions, and per-account activity and audit streams sorted
  by ULID so date ranges are key ranges.
* Retention is per item via `expires_at`: activity and executions (`PML_ACTIVITY_RETENTION_DAYS`, 365), audit
  (`PML_AUDIT_RETENTION_DAYS`, 730), high-volume GitHub items — commits, workflow runs, checks
  (`PML_GITHUB_DATA_RETENTION_DAYS`, 180), webhook delivery records (7 days).
* The change is **additive**: v0.1 tables keep their keys, indexes and items; the agents table only gains optional
  attributes. Each Lambda gets only the actions it needs on the new table (the webhook receiver gets none; no
  function gets `Scan`). `backend/shared/schema.py` mirrors the definition and a CDK test asserts parity.

## Consequences
+ Zero-risk upgrade for existing data; rolling the application back leaves the original tables intact.
+ One table, one set of grants and backups; per-repository data can be listed or purged with one partition query.
− Single-table keys are less self-describing; `platform_keys.py` and the database doc must be kept current.
− The activity partition is per account, so a very busy account concentrates writes on one partition key (acceptable
  at current volumes; can be sharded by time later).
− In production the table is retained: removing it from the stack orphans it (and its fixed name blocks re-creation)
  until it is deleted or imported manually.
