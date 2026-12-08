# AI infrastructure and operations

Everything AI lives in the `ai` nested stack (`amplify/ai/resources.ts`); the pml stack is unchanged apart from the
shared Lambda code asset and two CloudFormation outputs that export the agents table name/ARN to the ai stack.

## Resources

* HTTP API (`services.ai_api_url`) with the shared Cognito JWT authorizer; 54 explicit routes (39 in v0.6, 15 more in v0.7) (`AI_ROUTES` in `amplify/ai/resources.ts`; health public).
* AI API Lambda (15 s) — validates and enqueues; never calls a provider; never reads secret values.
* AI worker Lambda (600 s, 512 MB) — executes runs; SQS event source (batch 5, partial failures, max concurrency
  `PML_AI_WORKER_MAX_CONCURRENCY`, **disabled unless `PML_AI_ENABLED=true`**).
* Queue visibility 3600 s (6 × worker timeout), DLQ after 3 receives.

## IAM (least privilege, plus the `AiPermissionsBoundary` ceiling)

| Function | Permissions |
| --- | --- |
| AI API | platform table `GetItem, Query, PutItem, UpdateItem, DeleteItem`; accounts table `GetItem`; `sqs:SendMessage` on the AI queue; Secrets Manager `CreateSecret, PutSecretValue, DeleteSecret, DescribeSecret` on `pjsmidnightlabs/<env>/ai/*` |
| AI worker | platform table `GetItem, Query, BatchGetItem, PutItem, UpdateItem, DeleteItem`; agents table `GetItem` (exactly the tables the context service reads); `GetSecretValue` on the AI prefix; queue consume; Bedrock `InvokeModel`/`InvokeModelWithResponseStream` only with `PML_AI_BEDROCK_ENABLED=true`, on `inference-profile/us.*` in the source Region and `foundation-model/*` in us-east-1, us-east-2, us-west-1, us-west-2 (no region-less ARN, so `global.` profiles are denied) |

No Scan, no BatchWrite, no wildcard actions, no Marketplace, IAM or control-plane permissions.

## Build environment

| Variable | Default | Effect |
| --- | --- | --- |
| `PML_AI_ENABLED` | `false` | Platform switch; enables the worker's event source mapping |
| `PML_AI_BEDROCK_ENABLED` | `false` | Grants the Bedrock statement above |
| `PML_AI_BEDROCK_REGION` | stack Region | Bedrock runtime Region (US Regions only) |
| `PML_AI_WORKER_MAX_CONCURRENCY` | 2 | SQS maximum concurrency |
| `PML_AI_API_THROTTLE_RATE_LIMIT` / `_BURST_LIMIT` | 10 / 20 | Stage throttle |

## Alarms (only with `PML_ALARM_EMAIL`)

DLQ not empty, AI API 5xx, AI API errors, worker errors, worker throttles, oldest queued message > 15 minutes.

## Runbook

* **Turn AI off immediately**: have the owner set `enabled: false` (no redeploy; queued runs are then closed as
  `ai_disabled` by the worker without calling a provider), or set `PML_AI_ENABLED=false` and redeploy (requests get
  `409 ai_disabled`; the worker stops polling, and runs left in the queue are closed as `ai_expired` — never executed
  late — once they are older than 30 minutes).
* **Revoke a key**: `DELETE /v1/ai/providers/{provider}/credentials`.
* **DLQ messages**: malformed envelopes only (runs themselves never fail into the DLQ unless DynamoDB is unavailable);
  inspect, then purge. Re-driving an `ai.run` message is safe: execution is idempotent.
* **Stuck runs**: runs queued for 30 minutes or running past their lease are closed (`ai_expired`, `ai_interrupted`)
  the next time the account enqueues; interrupted reservations are settled conservatively.
