# ADR-0005: HTTP API → ingestion Lambda → SQS (not a direct service integration)

* Status: Accepted

## Options considered
1. **API Gateway (REST) direct SQS integration + Lambda authorizer.** Mapping templates can inject authorizer context,
   but cannot enforce the 32 KiB body limit, JSON nesting depth or "no unknown fields", cannot generate a ULID message
   id, and returns SQS XML-ish responses unless heavily templated. Authorizer caching must be disabled for immediate
   revocation, so it saves no Lambda invocations.
2. **HTTP API + lightweight ingestion Lambda (chosen).** One function authenticates the key (the "API key authorizer"
   module, `backend/authorizer/`), validates the payload, enforces rate/quota limits, adds trusted metadata and calls
   `SendMessage`. It returns precise JSON errors and HTTP 202.

## Decision
Option 2. HTTP APIs are cheaper ($1.00 vs $3.50 per million), support native JWT authorizers for the dashboard, CORS,
and stage/route throttling. The raw key never leaves the ingestion function; the queued envelope contains only
`message_id`, `account_id`, `api_key_id`, `received_at`, `agent`, `message`, `data`.

## Consequences
+ Exact validation, clear errors, server-generated ids, no client-supplied account ids ever reach SQS.
− One Lambda invocation per report (~$0.20/M requests + compute at 256 MB / arm64).
