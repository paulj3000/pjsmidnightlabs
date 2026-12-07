# ADR-0009: Legacy S3 reports — preserve, optionally import

* Status: Accepted

## Decision
* The `pjsmidnightlabs` bucket and its `agents/{project}/{agent}/{file}.json` reports are **not modified or deleted**.
  The V2 stack does not reference or manage the bucket. S3 stays private.
* `scripts/migrate_s3_reports.py` optionally imports reports into **one explicitly selected account** (`--account-id`,
  optional `--expected-email` check). Dry-run is the default; `--apply` is required to write.
* Conversion keeps agent/project from the key, ticket/status from `ticket`/`code`/`state`, the historical timestamp
  (`updated` → `since` → … → S3 LastModified), and all other fields inside `data` (plus `data.legacy.s3_key/etag`).
* The message id is a deterministic ULID from the historical timestamp and `s3://bucket/key@etag`, and messages are
  written through the same idempotent store as the processor — re-runs report duplicates instead of importing twice.
* Legacy reports are never automatically assigned to newly registered accounts.

The V1 read-only reports API is retained in `legacy/reports_api.py` for reference but is not part of the V2 template.
