# ADR-0014: QA Manager data in the `pml-platform` single table, one partition per project

* Status: Accepted (v0.3) — extends ADR-0013 and ADR-0007

## Context
The QA Manager adds about twenty entity types (settings, plans, plan membership, cases, immutable case versions,
runs, executions, execution corrections, defects, defect history, evidence records, automated reports, suites and
results, regression rules and recommendations, release candidates, assessments and approvals). Almost every read is
"everything of type X in project P" or "one item of project P", and every write must be impossible to direct at
another account or project. Several workflows need atomic multi-item writes (case head + version, defect counter +
defect + history, execution correction + history).

## Options considered
1. **New tables per entity.** Clear schemas, but ~20 tables, grants and alarms, and no transactions across them
   without extra care.
2. **Partition per account with type prefixes.** One query lists a type across projects, but per-project lists
   need filters, and one busy account concentrates all QA writes on a single partition key.
3. **One partition per account and project in `pml-platform` (chosen).**

## Decision
* `pk = ACCT#<account_id>#QA#<project_id>`, built only from the authenticated account and a validated project id
  that must belong to it (`qa.common.project_pk`). Sort keys use one prefix per entity (`PLAN#`, `CASE#`,
  `CASEV#<case>#<n:06d>`, `RUN#`, `EXEC#<run>#<case>`, `DEFECT#`, `DEFHIST#`, `EVID#`, `AREPORT#`, `ARESULT#`, `RC#`,
  `ASSESS#`, `APPROVAL#`, …); the layout lives in `backend/qa/keys.py` and `docs/architecture/database.md`.
* Ids are prefixed ULIDs (`tpl_`, `tc_`, `trn_`, `def_`, `evd_`, `aqr_`, `rc_`, …), so runs, reports and
  recommendations sort by time inside the partition.
* Immutable records (case versions, execution corrections, defect history, approvals) are separate items written with
  `attribute_not_exists`, often in the same transaction as the head item. Mutable heads carry a `version` for
  optimistic concurrency (`expected_version`, `409 version_conflict`).
* Cross-project agent lookups use the existing sparse `gsi1` (`ACCT#<a>#QAAGENT#<agent_id>`); no table or index
  change.
* High-volume automated items (`AREPORT#`, `ASUITE#`, `ARESULT#`) expire through `expires_at`
  (`QA_REPORT_RETENTION_DAYS`, 180); evidence records through the project's evidence retention. Results are capped at
  5,000 per report.
* Reads are bounded (`MAX_ITEMS_LOADED` = 5,000 per entity type per project; overview caps per project); filtering
  and sorting happen in the Lambda with offset cursors that carry only a sort-key position inside the caller's
  partition.

## Consequences
+ Isolation by construction: no request can name a partition key, and readers re-check `account_id` on each item.
+ One query per entity type per project; atomic transactions across entities of a project; no new table to protect.
+ Deleting a project's QA data is one partition purge.
− In-memory filtering is bounded: very large projects (more than 5,000 items of one type) get partial lists and the
  overview reports `partial`.
− A very busy project concentrates writes on one partition key (DynamoDB adaptive capacity handles current volumes;
  automated results can be sharded by report later if needed).
