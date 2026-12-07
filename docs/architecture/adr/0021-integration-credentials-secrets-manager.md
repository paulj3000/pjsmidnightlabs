# ADR-0021: Integration credentials in AWS Secrets Manager, one secret per connection

* Status: Accepted (v0.4); prefix amended by [ADR-0029](0029-v051-owner-decisions.md) (v0.5.1): deployed secrets
  live under the owner-approved namespace `pjsmidnightlabs/<env>/integrations/*`

## Context
A Trello connection needs an API key, a user token and (for webhook signatures) the application secret. The token
grants access to the user's boards; with write scope it can change them. The owner's rules: credentials never in
DynamoDB, SQS, S3 or logs, never returned to the frontend.

## Options considered
1. **Encrypt credentials with KMS and store the ciphertext in DynamoDB.** Cheap, but key handling and rotation become
   our code, and ciphertext still lives next to tenant data.
2. **One shared Secrets Manager secret holding every connection.** Cheap, but every read exposes all tenants and
   concurrent updates race.
3. **One Secrets Manager secret per connection (chosen).**
4. **OAuth with refresh tokens.** Trello's supported REST authentication is key plus user token; OAuth 1.0a adds
   complexity without removing the stored token.

## Decision
* Secret name `<INTEGRATION_SECRET_PREFIX>/integrations/<account_id>/<connection_id>` (prefix default `pml`), JSON value
  with only `api_key`, `token`, `app_secret`, tagged with account, connection and provider.
* Credentials arrive once (`POST /v1/integrations/trello` or `…/credentials`), are format-checked without echoing
  values, verified with the provider, then stored. A failed connect deletes the new secret immediately.
* Rotation verifies the new credentials first and requires the same external account; `put_secret_value` replaces
  the value. Disconnect schedules deletion with a 7-day recovery window.
* Values are cached in memory for at most 5 minutes per Lambda container (cleared on rotation or deletion) so webhook
  bursts do not read the secret per delivery.
* IAM: the integration Lambdas may read and write only secrets under the integrations prefix. No API response, queue
  message, activity event, audit record or log line contains a credential; the adapter sends credentials in the
  `Authorization` header (never in URLs) and redacts itself in `repr`.

## Consequences
+ Credentials are encrypted at rest with AWS-managed keys, access is auditable in CloudTrail, and a leaked DynamoDB
  export or log contains no credentials.
+ Per-connection secrets isolate tenants and make deletion precise.
− ≈ $0.40 per connection per month plus API calls (see `docs/work/costs.md`).
− A secret scheduled for deletion blocks reconnecting with the same connection id for the recovery window (a new
  connection gets a new id, so this does not affect users).
