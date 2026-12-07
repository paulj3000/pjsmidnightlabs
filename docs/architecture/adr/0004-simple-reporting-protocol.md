# ADR-0004: The simple reporting protocol

* Status: Accepted

## Decision
`POST /v1/report` with `X-API-Key` and a JSON body of exactly `agent`, `message`, an optional `status`
string and optional `data` (any JSON object of key/value pairs).
Everything else — account, timestamps, IDs, ordering, agent registration — is server-managed. Unknown top-level fields
are rejected so that clients cannot attempt to supply trusted metadata (e.g. `account_id`).

Limits (configurable via build settings): agent 128 chars, message 8,192 chars, status 64 chars, body 32 KiB, data
depth 10.
Response: `202 {"success": true, "message_id": "<ULID>", "status": "accepted"}`. Errors use 400/401/403/413/415/422/429/503
with machine-readable codes. An optional `Idempotency-Key` header makes client retries safe.

`status` is a first-class optional field (added after the initial release) so that `data` can stay a plain bag of
key/value pairs. `data.project` is a *convention* used for the project filter. For backwards compatibility,
`data.status` is used as the status when no top-level `status` is sent; a top-level `status` always wins.

## Consequences
+ Any language can integrate with a single HTTP call; new data fields need no server or UI changes.
− Free-form data means search on arbitrary fields is not indexed (only `project`/`status`/message text).
