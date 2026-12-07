# Legacy S3 reports

The V1 reports in `s3://pjsmidnightlabs/agents/{project}/{agent}/{file}.json` are **preserved untouched**. V2 does not
read, write or delete them, and they are not assigned to new accounts automatically. See
[ADR-0009](../architecture/adr/0009-s3-migration.md).

## Optional import into one account

Requirements: deployed V2 stack, the owner's account already created (sign up in the dashboard), AWS credentials with
`s3:ListBucket`/`s3:GetObject` on the bucket and write access to the V2 tables.

1. Find your account id: dashboard → *Settings* → Account ID (`acct_…`).
2. Dry run (default — reads S3, writes nothing):
   ```bash
   python scripts/migrate_s3_reports.py --account-id acct_... --expected-email you@example.com \
     --environment prod --region us-west-1 --verbose
   ```
   Review the summary line (`scanned`, `matched`, `converted`, `skipped` + reasons) and, with `--verbose`, each report
   that would be imported (agent and timestamp).
3. Import:
   ```bash
   python scripts/migrate_s3_reports.py --account-id acct_... --expected-email you@example.com \
     --environment prod --region us-west-1 --apply
   ```
4. Re-running is safe: deterministic message ids mean already-imported reports count as duplicates.

Options: `--bucket` (default `pjsmidnightlabs`), `--prefix` (default `agents/`), `--limit N`. The script targets the
production tables (`pml-*`, created by the `main` branch build). Imported messages have `source=legacy-s3` and `data.legacy = {s3_key, etag}`; agent "latest"
information only changes if the legacy report is newer than existing V2 data.

Removing the V1 bucket or its old public API is a separate decision for the owner and is not part of this migration.
