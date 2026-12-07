# AI budgets and usage

All amounts are **estimates**: provider-reported token counts × the configured price table (source and read date on
every price). No provider reports money per request.

## Limits (`PUT /v1/ai/budgets`)

* `daily_limit_usd`, `monthly_limit_usd` (UTC periods) — **both required before any paid call**
  (`409 ai_budget_required`).
* `per_request_max_usd` (default 1) and `per_request_max_tokens` (default 200 000) — checked before reserving
  (`409 ai_request_too_expensive`).
* `feature_limits`, `provider_limits`, `project_limits` — optional daily/monthly limits per scope.
* `warning_thresholds` (default 50/80/100 %).

## Reservation protocol (exactly once)

Keys live under `ACCT#<account>#AIUSAGE`:

| sk | Meaning |
| --- | --- |
| `CTR#<D|M>#<period>#<scope>#<owner>` | Counter per period and scope: `committed_usd`, `reserved_usd`, spent, calls, tokens, `limit_usd` |
| `RES#<run>#<attempt>` | One reservation per provider call (`active` → `settled` or `released`) |
| `USE#<run>#<attempt>` | Usage record (provider, model, tokens, cost, cost kind/label, price source, simulated) |
| `GUARD#…` | Notification de-duplication |

1. **Reserve** — one DynamoDB transaction: for every applicable counter an `ADD committed_usd :amount` with the
   condition `committed_usd <= limit - amount`, plus a `Put` of the reservation with `attribute_not_exists(sk)`.
   Concurrent requests can never overspend; a repeated reservation of the same call returns the existing one.
   The amount is a conservative upper bound: estimated input (characters / 3) plus the full output allowance at the
   model's price (long-context rate when applicable).
2. **Call** the provider.
3. **Settle** (usage reported → `calculated`; no usage or timeout after sending → the reserved amount, `estimated`) or
   **release** (refused before billing: auth, validation, deadline). Both are one transaction conditioned on the
   reservation being `active`, so retries, redeliveries and races settle or release each reservation exactly once.
4. An interrupted worker leaves the reservation active; the run is closed as `ai_interrupted` by the next request or
   delivery for that account, which settles the reservation at its full amount (conservative) — the run is never
   re-executed automatically.

Simulated calls go through the same protocol with amount 0 and cost kind `simulated`.

## Notifications

`budget.warning` (each threshold once per bucket) and `budget.exhausted` (a reservation was refused, or a bucket
reached 100 %) are sent through the existing notification centre, linking to `/ai/usage`. A refused reservation means
**no provider call was made**.

## Reporting

`GET /v1/ai/budgets` (limits and day/month buckets per scope), `GET /v1/ai/usage?days=30` (usage records and totals by
provider, model, feature and project) and `GET /v1/ai/status` (`usage.cost_usd` = month committed, estimated).
