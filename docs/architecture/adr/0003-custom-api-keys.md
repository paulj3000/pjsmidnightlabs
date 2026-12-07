# ADR-0003: Custom, hashed, ingestion-only API keys

* Status: Accepted

## Context
API Gateway usage-plan keys are stored retrievably, are not tenant-aware and are meant for metering, not authentication.

## Decision
Keys have the form `pml_live_<key-id>_<secret>` (20-char base36 id, 43-char base62 secret ≈ 256 bits, generated with
`secrets`). Only `SHA-256(key)` (or HMAC-SHA-256 with an optional `API_KEY_PEPPER`) is stored, together with the key id,
account id, name, display prefix, timestamps, expiry and status. The full key is returned exactly once at creation or
rotation.

* Lookup by key id with a strongly consistent read, constant-time hash comparison.
* Revocation sets `status=revoked`; the next request is rejected (no caching).
* Rotation is a transaction: create new key + revoke old (or set a grace-period expiry up to 7 days).
* Keys can only call `POST /v1/report`; the dashboard requires a Cognito token.
* The listing GSI does not project `key_hash`.

## Consequences
+ A database leak does not reveal usable keys; keys are scoped to one account; instant revocation.
− One DynamoDB read per report (cheap, on-demand).
