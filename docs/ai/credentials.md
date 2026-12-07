# AI provider credentials

## Storage and lifecycle

* Stored **only** in AWS Secrets Manager under `pjsmidnightlabs/<env>/ai/<account_id>/<provider>` as
  `{"api_key": "..."}`. Never in DynamoDB, logs, SQS messages, run records or the frontend.
* `PUT /v1/ai/providers/{provider}/credentials` with `{"api_key": "..."}` creates or rotates the secret
  (`PutSecretValue`, falling back to `CreateSecret`). The response — and every other response — is the **masked
  status**: `configured`, `masked: "********"`, `updated_at`, `updated_by`. The key, the secret name and the ARN are
  never returned.
* `DELETE …/credentials` deletes the secret immediately (`ForceDeleteWithoutRecovery`).
* A small metadata item `ACCT#<account>#AI / CRED#<provider>` (configured flag, who/when) lets the API report status
  without reading the secret. Writes and deletions are audited (`ai.credential.updated`, `ai.credential.revoked`).
* Bedrock needs no stored key: the AI worker's IAM role is used, and only when the platform flag
  `PML_AI_BEDROCK_ENABLED=true` **and** the account allowed Bedrock.

## Who can do what (IAM)

| Role | Secrets Manager actions | Resource |
| --- | --- | --- |
| AI API Lambda | `CreateSecret`, `PutSecretValue`, `DeleteSecret`, `DescribeSecret` (never `GetSecretValue`) | `arn:…:secret:pjsmidnightlabs/<env>/ai/*` |
| AI worker Lambda | `GetSecretValue` only, just before a provider call | same prefix |
| pml stack roles | none on the AI prefix | — |

The `AiPermissionsBoundary` caps both roles to these actions on this prefix, whatever is attached later. The secret
name is built from the authenticated account id (validated `acct_<32 hex>`) and a known provider name, so a request
cannot address another tenant's secret. Tests assert that the API path never calls `GetSecretValue` and that keys do
not appear in responses, DynamoDB items or logs.
