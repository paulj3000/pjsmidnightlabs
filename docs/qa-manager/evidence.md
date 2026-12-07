# Evidence

Evidence is a file that supports a result or a defect: a screenshot, a screen recording, a log, a JSON dump, an
archive. Files are stored in a private S3 bucket and are only ever reached through short-lived pre-signed URLs.
Evidence can be attached to a run, a case execution (and a specific step), or a defect of the same project.

## Allowed types

| Declared content type | Extensions | Default kind | Content check on completion |
| --- | --- | --- | --- |
| `image/png` | png | screenshot | PNG signature |
| `image/jpeg` | jpg, jpeg | screenshot | JPEG signature |
| `image/gif` | gif | screenshot | GIF87a / GIF89a signature |
| `image/webp` | webp | screenshot | RIFF…WEBP signature |
| `video/mp4` | mp4 | video | `ftyp` box |
| `video/webm` | webm | video | WebM (EBML) signature |
| `application/pdf` | pdf | other | `%PDF-` signature |
| `application/zip` | zip | artifact | ZIP signature |
| `application/gzip` | gz, gzip, tgz | artifact | gzip signature |
| `text/plain`, `text/x-log` | txt, log | log | text checks (below) |
| `application/json` | json | json | text checks; files up to 1 MiB must parse as JSON |
| `text/csv` | csv | other | text checks |
| `application/x-ndjson` | ndjson, jsonl | log | text checks |

Text checks: no NUL bytes, and the start of the file must not look like HTML, SVG, XML or script markup
(`<html`, `<script`, `<svg`, `<!doctype html`, `<?xml`, `<!--`, `<body`, `<iframe`).

**Never accepted:** SVG, HTML, executables and any type not listed. The file extension must match the declared type.
Kinds you can choose: `screenshot`, `video`, `log`, `console`, `json`, `artifact`, `other`.

## Size

At most **25 MiB** per file by default (deployment setting `QA_EVIDENCE_MAX_BYTES`, up to 100 MiB). The declared
size is enforced by the pre-signed POST and checked again exactly on completion.

## Upload flow

1. **Request an upload** — `POST /v1/qa/projects/{projectId}/evidence/uploads` with `filename`, `content_type`,
   `size` and optional `kind`, `description`, `run_id`, `case_id`, `step_index` (requires `case_id`) and
   `defect_id`. The filename is reduced to a safe base name (`[A-Za-z0-9._-]`, ≤ 120 characters, with an extension).
   Referenced runs, cases and defects must exist in the same project. The API stores a `pending` evidence record and
   returns a pre-signed S3 POST valid for **10 minutes** that enforces the content type, the size range and
   server-side encryption.
2. **Upload** — the browser posts the file directly to S3. The file never passes through the API.
3. **Complete** — `POST …/evidence/{evidenceId}/complete`. The server reads the object and checks the exact size and
   the content (table above). On failure the object is deleted and the record becomes `rejected` with a reason
   (upload the file again). On success it becomes `available`; when a `defect_id` was given the evidence is linked
   to the defect and the defect history records it. Executions reference evidence ids in their steps.
4. **Download** — `POST …/evidence/{evidenceId}/download` returns a pre-signed GET valid for **5 minutes**. It forces
   `Content-Disposition: attachment` and the stored content type (text types as `text/plain; charset=utf-8`), so
   files are always downloaded, never rendered in the browser.

Deleting evidence (`DELETE …/evidence/{evidenceId}`) removes the object immediately, unlinks it from defects and is
written to the audit log.

## Privacy

* Object keys are built only from the authenticated account, the project and a server-generated id:
  `acct/<account_id>/projects/<project_id>/evidence/<evidence_id>`. The user's filename is stored as data only.
* The bucket blocks all public access, enforces TLS, uses S3-managed encryption and bucket-owner object ownership.
  No IAM role can list the bucket.
* Screenshots and logs often contain personal data or secrets. Crop or redact before uploading; evidence is visible to
  everyone who can sign in to the account.

## Retention

* Each evidence record carries an expiry from the project's **Evidence retention (days)** setting (1 to the
  function setting `QA_EVIDENCE_RETENTION_DAYS`; default and maximum 365). DynamoDB removes expired records
  asynchronously.
* The bucket's lifecycle rule deletes objects under `acct/` after the build setting `PML_QA_EVIDENCE_RETENTION_DAYS`
  (default 365) days, which is the hard upper bound for every object, whatever the project setting says. Incomplete
  multipart uploads are aborted after one day. If you lower `PML_QA_EVIDENCE_RETENTION_DAYS`, files can disappear
  before their evidence records expire; downloads of such records fail and the record can be deleted.
* Uploads that are never completed stay `pending`; their objects (if any) expire with the lifecycle rule.
