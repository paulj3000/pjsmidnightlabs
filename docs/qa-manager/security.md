# QA Manager security

The QA Manager follows the platform's security model (`docs/security/security.md`); this page lists what is
specific to QA data, automated reports and evidence files.

## Account and project isolation

* Every QA item lives in the partition `ACCT#<account_id>#QA#<project_id>`. The account id comes only from the
  verified sign-in (Cognito) or from the API key; the project id is validated (`prj_` + 26 characters) and must be a
  project of that account. Another account's project id answers `404`, exactly like a project that does not exist.
* Readers re-check `account_id` on every item (defence in depth). Ids inside a request (cases in a plan, evidence on
  a step, defects referenced by evidence, runs referenced by defects) must belong to the same project.
* Pagination cursors only carry a sort-key position inside the caller's own partition and are checked against the
  expected entity prefix, so a crafted cursor cannot reach other data.
* Agent lookups use the sparse `gsi1` key `ACCT#<account_id>#QAAGENT#<agent_id>`, which is also built from the
  authenticated account.
* Automated ingestion takes the account from the API key; project-scoped keys can only report to their project
  (`403 key_project_mismatch`). The queued message carries the account, project and key id — never the raw key —
  and the processor checks again that the key belongs to the account (and project) and that the project exists.
* Uploaded report objects and evidence files must live under `acct/<account_id>/projects/<project_id>/…`; the
  processor refuses any other key.

## Report contents are data, never code

* Automated reports are parsed and validated as data. Nothing in a report — test names, messages, file paths, URLs,
  XML — is ever executed, evaluated, rendered as HTML or followed.
* JUnit XML: any `<!DOCTYPE` or `<!ENTITY` declaration is rejected before parsing (no XXE, no entity expansion), the
  document size and element count are capped, `system-out`/`system-err` are discarded, control characters are
  removed and messages are clipped.
* Links (`build_url`, `workflow.run_url`, `artifacts[].url`) must be `https://` and are shown as plain external links
  with `rel="noopener noreferrer"`.
* The CI workflow conclusion is stored as reported but never decides the test outcome, so a misconfigured pipeline
  cannot make failing tests look green.
* Failure messages and all other QA text (case steps, defect descriptions, notes) are rendered as React text.

## Evidence safety

* Content-type allow-list with matching extensions; SVG, HTML and unknown types are never accepted.
* After upload the server checks the real content: exact size, magic bytes for binary types, and for text types no
  NUL bytes and nothing that starts like HTML, SVG, XML or script markup; JSON up to 1 MiB must parse. Failures
  delete the object.
* Downloads are pre-signed GETs (5 minutes) that force `Content-Disposition: attachment` and a safe content type
  (text as `text/plain; charset=utf-8`), so a file can never run as a page on the platform's origin.
* Uploads are pre-signed POSTs (10 minutes) that enforce content type, size range and server-side encryption.
  Object keys never contain the user's filename.
* The bucket blocks public access, enforces TLS, uses S3-managed encryption, has no ACLs (bucket-owner enforced) and
  CORS limited to the site's origins. No function can list the bucket.

## Secrets

* Issue drafts redact values that look like secrets (GitHub tokens, AWS access key ids, platform API keys, bearer
  tokens, JWTs, `password=`/`token:` style pairs) before they are shown.
* API keys are never logged, queued or stored by QA ingestion; only the key id is kept with a report.
* The example workflow and `send-junit.sh` read the key from a GitHub secret and pass it in a header file, never on
  the command line or in logs.

## Integrity and audit

* Finalized executions change only through an audited correction with a reason; case versions, execution history,
  defect history and release approvals are immutable records.
* Optimistic concurrency (`expected_version`) prevents silent overwrites.
* Audit log entries are written for QA settings changes, case imports, plan updates and archiving, run aborts,
  execution corrections, defect closures, evidence rejection and deletion, release candidate changes and release
  decisions.
* Defects are never moved or closed automatically, and GitHub data is only read; the QA Manager never writes to
  GitHub.

## Abuse limits

* 60 QA report requests per minute per API key, 200 KiB inline bodies, 20 MiB uploads, 5,000 stored results per
  report, 1,000 rows and 1 MiB per case import, 25 MiB evidence files, 200 regression rules, 20 commits per release.
* A separate queue and processor with bounded concurrency keep large report bursts from delaying agent reports.
