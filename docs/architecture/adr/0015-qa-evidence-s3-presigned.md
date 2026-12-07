# ADR-0015: QA evidence in a private S3 bucket through pre-signed URLs

* Status: Accepted (v0.3)

## Context
Testers attach screenshots, screen recordings, logs and archives (up to tens of MB) to executions and defects, and CI
uploads large test reports. API Gateway HTTP APIs and Lambda limit request bodies (and Lambda time is billed for
streaming bytes), and user-supplied files must never be served in a way that lets them run as part of the site.

## Options considered
1. **Upload through the API (base64 in JSON).** Simple, but limited to a few MB, slow and expensive.
2. **Public or CloudFront-served bucket.** Easy viewing, but files would be reachable without authorization and
   could be rendered inline on a site-related origin.
3. **Private bucket with short-lived pre-signed POST/GET issued by the authenticated API (chosen).**

## Decision
* One private bucket (generated name) for evidence and large report uploads: block all public access, S3-managed
  encryption, TLS only, bucket-owner-enforced ownership, CORS limited to the site origins, lifecycle expiry on
  `acct/` (`PML_QA_EVIDENCE_RETENTION_DAYS`) and abort of incomplete multipart uploads.
* Object keys are built only from server values: `acct/<account>/projects/<project>/evidence/<evidence_id>` and
  `…/qa-reports/<upload_id>`. User filenames are metadata.
* Upload: the API validates the declared name, type (allow-list; never SVG/HTML), extension and size, stores a
  `pending` record and returns a pre-signed POST (10 minutes) whose policy pins the content type, size range and
  SSE. Completion re-reads the object: exact size, magic bytes or text checks; failures delete the object and mark the
  record `rejected`.
* Download: a pre-signed GET (5 minutes) with `Content-Disposition: attachment` and a forced safe content type.
* IAM: functions get object-level actions on `acct/*` only, no `s3:ListBucket`.

## Consequences
+ Large files bypass API Gateway and Lambda; costs are S3 storage and requests.
+ Files are never public and never rendered inline; tenant prefixes are enforced server-side.
− Browsers need the bucket CORS configuration to match the site origins.
− Two-step uploads can leave `pending` records and orphan objects; the lifecycle rule cleans objects up and records
  expire with their TTL.
− The bucket is retained in production when removed from the stack and must be cleaned up manually.
