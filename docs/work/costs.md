# Task Manager and integrations costs (rough estimates)

Order-of-magnitude estimates using the same price basis as [QA Manager costs](../qa-manager/costs.md) and
`docs/deployment/cost-estimate.md` (us-east-1 list prices, on-demand, December 2026; add ~10–20 % for us-west-1).
**Check them with the AWS Pricing Calculator** before relying on them. Free tiers are ignored.

## What v0.4 adds

* **No new table.** Tasks, requirements, milestones, dependencies, views and all integration records are items in the
  existing `pml-platform` table ([ADR-0019](../architecture/adr/0019-task-manager-single-table.md)). Costs are per
  request and per stored GB only.
* **Dashboard routes** run on the existing dashboard Lambda behind the existing HTTP API.
* **Integration engine** (only used when an integration is connected): one SQS queue plus dead-letter queue, a public
  webhook Lambda, a sync processor Lambda, a scheduled reconciler, and **one Secrets Manager secret per Trello
  connection**.

## Assumptions

| Assumption | Value used |
| --- | --- |
| DynamoDB on-demand | ≈ $1.25 per million write request units, ≈ $0.25 per million read request units, $0.25/GB-month |
| Secrets Manager | ≈ $0.40 per secret per month + ≈ $0.05 per 10,000 API calls |
| SQS standard | ≈ $0.40 per million requests |
| Lambda arm64 | ≈ $0.20 per million requests + ≈ $0.0000133 per GB-second |
| HTTP API | ≈ $1.00 per million requests |
| EventBridge scheduled rule | Free for scheduled invocations |
| A "small team" | 5 people, 3 projects, 2,000 tasks, 200 requirements, 10 milestones, 1 Trello connection with 2 bound boards of ~300 cards, ~1,000 card changes per month |

## Task Manager

| Activity | Requests | Estimate |
| --- | --- | --- |
| Creating/editing/transitioning tasks | ~3–5 writes per action (task, history, activity, counter on create) | 10,000 actions/month ≈ 50,000 writes ≈ **$0.06** |
| Comments, dependencies, views | 1–3 writes each | negligible |
| Lists, board, dashboard, traceability, milestone progress | Bounded reads of the project partition (≤ 5,000 items per entity type, mostly < 1 KB) | A team loading pages a few hundred times a day ≈ **$0.50–1/month** in reads and Lambda time |
| Storage | ~1–2 KB per task plus history items | 2,000 tasks with history ≈ 20 MB ≈ **< $0.01** |

The traceability matrix and milestone progress read several entity types (tasks, QA cases, defects, automated
reports, GitHub pull requests) per request. They are bounded, but they are the most expensive pages; avoid
auto-refreshing them at a high rate.

## Integrations

| Item | Estimate |
| --- | --- |
| Secrets Manager: one secret per connection | **≈ $0.40 per connection per month** |
| Secret reads | Cached for 5 minutes per Lambda container; ≈ 1,000–5,000 reads/month per active connection ≈ **$0.01–0.03** |
| Disconnected connection | The secret is scheduled for deletion (7-day recovery window) and stops costing after deletion |
| Webhook deliveries (1,000 card changes) | 1,000 HTTP API requests + 1,000 webhook Lambda invocations (~50 ms at 256 MB) + 1,000 SQS sends ≈ **< $0.01** |
| Processing (1,000 events) | 1,000 processor invocations (re-read the card from Trello, ~0.5 s at 512 MB) + ~5 DynamoDB writes per event (dedupe, mirror, task, history, activity) ≈ **$0.01–0.02** |
| Scheduled reconciliation | One reconcile job per active connection per run; a full board re-read of 300 cards is a few Trello requests and ~300 DynamoDB reads. Hourly: ≈ 720 runs/month ≈ **$0.05–0.10** per connection |
| Initial import of a 300-card board | ~300 task creations ≈ 1,500 writes ≈ **< $0.01** |
| Idle queue | SQS long polling by the event source ≈ **$0.10–0.20/month** (often inside the free tier) |
| Sync run records | 90-day TTL; webhook dedupe records 7-day TTL; negligible storage |

**Small team total for integrations: ≈ $0.60–0.80 per month**, dominated by the Secrets Manager secret. Ten
connections ≈ $4–5 per month.

GitHub Issues linking and import use the GitHub data that v0.2 already synchronizes: no new secret, queue or API
calls to GitHub.

## Volume guidance

* A board with tens of thousands of cards is outside v0.4's design (imports are capped at 2,000 cards per board and
  sync). Bind smaller boards.
* Very chatty boards (many automated card updates) cost one webhook, one queue message and one card re-read per
  change; Trello's own rate limits (300 requests / 10 s per key, 100 / 10 s per token) are the practical ceiling.
* Every number here is small compared with the fixed CloudWatch alarm costs of the platform.
