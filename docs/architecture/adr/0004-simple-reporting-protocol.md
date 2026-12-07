# ADR-0004: The simple reporting protocol

* Status: Accepted

## Decision
`POST /v1/report` with `X-API-Key` and a JSON body of exactly `agent`, `message` and optional `data` (any JSON object).
Everything else — account, timestamps, IDs, ordering, agent registration — is server-managed. Unknown top-level fields
are rejected so that clients cannot attempt to supply trusted metadata (e.g. `account_id`).

Limits (configurable via template parameters): agent 128 chars, message 8,192 chars, body 32 KiB, data depth 10.
Response: `202 {"success": true, "message_id": "<ULID>", "status": "accepted"}`. Errors use 400/401/403/413/415/422/429/503
with machine-readable codes. An optional `Idempotency-Key` header makes client retries safe.

`data.status` and `data.project` are *conventions* used for filters; they are optional.

## Consequences
+ Any language can integrate with a single HTTP call; new data fields need no server or UI changes.
− Free-form data means search on arbitrary fields is not indexed (only `project`/`status`/message text).
