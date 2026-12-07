# Database design (DynamoDB, on-demand)

Table names: production (`main` branch) `pml-<name>`; other Amplify branches and sandboxes get generated names (see the
`pml` nested stack outputs). All tables: SSE enabled; in production also deletion protection, PITR and
`DeletionPolicy/UpdateReplacePolicy: Retain`. Defined in `amplify/pml/resources.ts`.

## pml-accounts — PK `pk` (S); TTL `expires_at`

| Item (`pk`) | Attributes | Purpose |
| --- | --- | --- |
| `ACCOUNT#<account_id>` | account_id, cognito_sub, email, display_name, status, created_at, updated_at, preferences (map), usage_limits (map, optional overrides), agent_count | Account record |
| `USER#<cognito_sub>` | account_id, created_at | Maps a Cognito user to their account; uniqueness guard for idempotent provisioning |
| `USAGE#<account_id>#<YYYY-MM-DD>` | accepted, processed, account_id, usage_date, expires_at (+400 d) | Daily usage / quota |
| `RATE#<account_id>#<epoch-minute>` | count, expires_at (+3 min) | Per-minute rate limit |
| `IDEMP#<account_id>#<sha256(key)>` | message_id, expires_at (+24 h) | Idempotency-Key replay |

## pml-api-keys — PK `key_id`; GSI `account-index` (account_id, created_at)

Attributes: key_id, account_id, name, key_hash, prefix, status (active/revoked), created_at, created_by, last_used_at,
expires_at, revoked_at, revoked_by, rotated_from, rotated_to, rotated_at. The GSI uses `INCLUDE` projection **without**
`key_hash`.

## pml-agents — PK `account_id`, SK `agent_id`

`agent_id = "agt_" + sha256(agent_name)[:32]` — deterministic, so the processor never needs a lookup to find an agent,
and names are unique per account (case-sensitive, NFC-normalised, trimmed).

Attributes: agent_name, first_reported_at, first_message_id, last_reported_at, latest_message, latest_message_id,
latest_data_json, latest_status, latest_project, status_message_id, message_count, created_at, updated_at.

## pml-messages — PK `account_id`, SK `message_id` (ULID); GSI `agent-index` (agent_key, message_id); TTL `expires_at`

Attributes: agent_id, agent_key (`<account_id>#<agent_id>`), agent_name, api_key_id, received_at, processed_at, message,
message_lc (lower-case, for case-insensitive search), data_json, project, status, source (`api`/`legacy-s3`),
legacy_s3_key, expires_at (only when `MessageRetentionDays > 0`).

## Access patterns

| Pattern | Operation |
| --- | --- |
| Authenticate API key | `GetItem pml-api-keys {key_id}` (consistent) |
| List account API keys | `Query account-index account_id = :a` (newest first) |
| Resolve account for Cognito user | `GetItem pml-accounts USER#sub` → `GetItem ACCOUNT#id` |
| All agents for an account | `Query pml-agents account_id = :a` (bounded by max_agents; sort/filter in Lambda, offset cursor) |
| Agent details | `GetItem pml-agents {account_id, agent_id}` |
| Agent message history | `Query agent-index agent_key = :k [AND message_id BETWEEN ulid(from) AND ulid(to)]` |
| Recent account-wide messages | `Query pml-messages account_id = :a ScanIndexForward=false` |
| Date-range queries | ULID bounds on the sort key (`0000…`/`ZZZZ…` suffixes) |
| Message by id | `GetItem pml-messages {account_id, message_id}` |
| Messages today / 24 h | `Query … Select=COUNT` with ULID lower bound (capped at 20 pages, flagged) |
| Filter by project/status/text | Same queries + `FilterExpression` (bounded to 10 pages per request; cursor continues) |
| Rate limit / quota | `UpdateItem ADD` with condition `count < limit` |

No `Scan` is used at runtime (IAM policies do not even grant it).

## Pagination

Cursors are base64url JSON `{"v":1,"t":"msg"|"off","p":<position>}`. They never contain account identifiers; the server
rebuilds the `ExclusiveStartKey` from the authenticated account and validates the position format (ULID / bounded int).
