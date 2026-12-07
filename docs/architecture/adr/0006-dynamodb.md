# ADR-0006: DynamoDB (on-demand) as the system of record

* Status: Accepted

## Decision
Four on-demand tables (`pml-accounts`, `pml-api-keys`, `pml-agents`, `pml-messages`; non-prod names get `-<env>`),
encrypted, with deletion protection and PITR in production and `DeletionPolicy: Retain` everywhere.
Message ids are ULIDs, so the messages sort key is chronological and date ranges are key ranges. Optional `data` is
stored as a JSON string (`data_json`) to preserve arbitrary JSON exactly (no Decimal conversion, empty keys, etc.).
See [database design](../database.md) for keys, indexes and access patterns. No scans are used at runtime.

## Consequences
+ Zero servers, pay-per-request, single-digit-ms reads, conditional writes and transactions for idempotency.
− Free-text search is a filtered query (bounded pages per request), not an index; OpenSearch is deferred.
− Agent listing loads an account's agents (bounded by `max_agents`) and sorts in Lambda.
