# Architecture overview

```
External applications / orchestrators / CI
        │  HTTPS POST /v1/report   (X-API-Key, {agent, message, data?})
        ▼
Amazon API Gateway (HTTP API, stage throttling, CORS for dashboard origins)
        │  route: POST /v1/report  (no JWT)
        ▼
Ingestion Lambda (Python 3.13, arm64)
  ├─ API key authenticator (backend/authorizer): parse → GetItem (consistent) → constant-time hash check
  ├─ validation: size ≤ 32 KiB, agent ≤ 128, message ≤ 8192, data depth ≤ 10, no unknown fields
  ├─ per-account rate limit + daily quota (DynamoDB conditional counters), optional Idempotency-Key
  └─ SendMessage {message_id(ULID), account_id, api_key_id, received_at, agent, message, data}  → 202
        ▼
Amazon SQS  pjsmidnightlabs-agent-events  (SSE, visibility 180 s, maxReceiveCount 5)
        │                     └──► pjsmidnightlabs-agent-events-dlq (14 days)
        ▼
Processor Lambda (batch 10, partial batch failures)
  └─ TransactWrite: Put message (if new) + agent counter (+ new agent & account agent_count)
     then conditional "latest" update (newer ULID wins)
        ▼
Amazon DynamoDB  pml-accounts · pml-api-keys · pml-agents · pml-messages
        ▲
Dashboard Lambda  ◄── HTTP API JWT authorizer (Cognito access token) ◄── React SPA (Amplify Hosting)
                                                                              │
Cognito User Pool (sign-up, email verification, reset); accounts are provisioned on the first dashboard request
```

* Everything is serverless (no EC2, RDS, containers or always-on servers).
* CloudWatch: one log group per function (retention parameter), API access logs without headers, alarms on DLQ depth,
  queue age, Lambda errors/throttles and API 5xx, routed to an SNS topic (optional e-mail subscription).
* Deployment: AWS Amplify Gen 2 — every push deploys the backend (`amplify/`) and then the website for that branch
  ([ADR-0010](adr/0010-amplify-gen2-backend.md), [deployment guide](../deployment/amplify.md)). `main` is production
  (fixed names, deletion protection, point-in-time recovery); other branches get disposable copies.

Decisions are recorded in [adr/](adr/). Database design: [database.md](database.md).

## Code map

| Path | Purpose |
| --- | --- |
| `backend/shared/` | config, validation, ULIDs, cursors, responses, redacting logger, table schema |
| `backend/authorizer/` | API key authentication used by ingestion |
| `backend/ingestion/` | `POST /v1/report` handler |
| `backend/processor/` | SQS handler + idempotent store |
| `backend/dashboard/` | authenticated REST API + read models |
| `backend/accounts/` | provisioning, settings (plus an optional Cognito PostConfirmation handler, not deployed) |
| `backend/api_keys/` | key generation/hashing and management service |
| `frontend/` | React SPA |
| `sdk/python/` | `pjsmidnightlabs` reporting SDK |
| `scripts/` | local API server, legacy S3 migration |
| `amplify/` | Amplify Gen 2 backend: `auth/` (Cognito), `pml/resources.ts` (CDK: API, SQS, DynamoDB, Lambdas, alarms) |
| `amplify.yml` | Amplify build: backend deploy, then frontend build |
