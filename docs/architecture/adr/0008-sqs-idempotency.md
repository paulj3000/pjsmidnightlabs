# ADR-0008: Idempotent, order-tolerant SQS processing

* Status: Accepted

## Context
Standard SQS queues deliver at least once and do not guarantee order. Lambda may retry partially processed batches.

## Decision
* `message_id` (ULID) is generated once at ingestion and travels in the envelope; redeliveries carry the same id.
* The processor writes the message with `attribute_not_exists(message_id)` **in the same transaction** that increments
  the agent's `message_count`. A duplicate cancels the transaction → no double counting. New agents are created in a
  second transaction variant that also increments the account's `agent_count` (guarded by `max_agents`).
* "Latest" fields (`latest_message`, `last_reported_at`, `latest_data_json`) update only if the incoming ULID is greater
  than `latest_message_id`. `first_reported_at` only moves earlier. `latest_status`/`latest_project` have their own
  ordering marker (`status_message_id`) so a newer message without a status does not erase the last reported status.
  These steps are conditional and idempotent, so they are re-applied safely on redelivery.
* Partial batch responses report only transiently failed records. Permanently invalid records are forwarded to the DLQ
  with a `failure_reason` attribute and acknowledged; after 5 failed receives SQS also redrives to the DLQ.
* Client retries: the SDK sends a stable `Idempotency-Key`; ingestion stores a 24-hour `IDEMP#` record and returns the
  original `message_id` for replays.

## Revocation policy
A key is checked at ingestion time. Messages accepted before revocation remain in SQS and **are processed** (the
processor verifies the key exists and belongs to the account, but not its current status).

## Consequences
+ Duplicates never create records or inflate counts; older messages never overwrite newer agent information.
− Daily `processed` usage counters are best-effort (a crash between the transaction and the counter update can
  under-count by the affected batch).
