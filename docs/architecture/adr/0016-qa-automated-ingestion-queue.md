# ADR-0016: Automated QA reports through a dedicated ingestion function and SQS queue

* Status: Accepted (v0.3) — follows ADR-0004/0005/0008 for agent reports

## Context
CI jobs send automated test results: JSON or JUnit XML, from a few results to tens of thousands, often in bursts
when many workflows finish together. Results must be attributed to the API key's account, stored idempotently, and
never delay agent reports. JUnit XML is untrusted input.

## Options considered
1. **Reuse `POST /v1/report`.** One endpoint, but its 32 KiB body limit, schema and per-account quotas do not fit test
   reports, and a burst of reports would delay agent messages on the shared queue.
2. **Synchronous processing in the API function.** Simple, but large reports would hit API timeouts and every retry
   would redo the work.
3. **Dedicated ingestion function + dedicated queue + processor (chosen).**

## Decision
* `POST /v1/qa/reports` (and `POST /v1/qa/reports/uploads`) run in a `qa-ingestion` function that authenticates the
  API key exactly like `/v1/report` (shared code), resolves the project (scoped keys fix it), validates cheaply,
  enforces a per-key rate limit (60/min) and an optional `Idempotency-Key` (24 h, own namespace), and answers `202`
  once the envelope is in the QA queue. Inline bodies are capped at 200 KiB; larger reports use a pre-signed S3
  upload (ADR-0015) referenced by `upload_id`. An envelope that would exceed the SQS limit is spilled to S3.
* The envelope carries account, project, key id and report id — never the raw key.
* `qa-processor` consumes batches of 5 with partial batch responses and bounded concurrency: it re-verifies the key,
  account and project, parses JSON or JUnit (DOCTYPE/ENTITY rejected before parsing, element and size caps), writes
  suites and results, then the `AREPORT#` item last with `attribute_not_exists`, so redeliveries are no-ops.
  Permanently invalid messages go to the QA DLQ with a `failure_reason`; transient errors are retried.
* The outcome is computed from the results only; the CI workflow conclusion is stored for reference.

## Consequences
+ Report bursts are absorbed by the queue and never affect agent reporting; the API stays fast.
+ At-least-once delivery with idempotent writes; poison messages are isolated and alarmed.
− Clients get `202` before validation of the full content; content errors surface in the DLQ (and its alarm), not in
  the HTTP response. Cheap structural errors are still rejected synchronously with `422`.
− Two more functions and two more queues to operate.
