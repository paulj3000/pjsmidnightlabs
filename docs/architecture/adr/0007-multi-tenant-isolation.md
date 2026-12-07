# ADR-0007: Multi-tenant isolation

* Status: Accepted

## Decision
Tenancy is enforced in the data model and in every code path:

1. **Identity → account.** The account id is resolved server-side: from the Cognito `sub` (`USER#<sub>` mapping) for the
   dashboard, or from the API key record for ingestion. Clients never supply an account id; unknown fields are rejected.
2. **Partitioning.** Every table except API keys is partitioned by `account_id` (agents, messages) or keyed by account
   (`ACCOUNT#`, `USAGE#`, `RATE#`). The agent-message GSI key is `"<account_id>#<agent_id>"`.
3. **Scoped queries only.** Every read is a `GetItem`/`Query` whose partition key comes from the authenticated account.
   Results are additionally filtered by `account_id` (defence in depth). API-key operations check ownership and return
   404 for keys belonging to other accounts.
4. **Pagination cursors** contain only a position (message ULID or offset) — never a partition key. The server rebuilds
   `ExclusiveStartKey` from the caller's account, so a forged cursor can only move within the caller's own partition.
5. **Processor checks** that the queued `api_key_id` exists and belongs to the queued `account_id`.

Tests in `backend/tests/test_dashboard.py::test_account_isolation`, `test_api_keys.py::test_cross_account_*` and the
Playwright isolation test cover these guarantees.
