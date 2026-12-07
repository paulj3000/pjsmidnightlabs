# QA Manager costs (rough estimates)

These are order-of-magnitude estimates to help decide whether usage is cheap or worth watching. They use the same
price basis as `docs/deployment/cost-estimate.md` (us-east-1 list prices, on-demand, December 2026; add ~10–20% for
us-west-1) and **must be checked with the AWS Pricing Calculator** before relying on them. Free tiers are ignored.

## Assumptions

| Assumption | Value used |
| --- | --- |
| DynamoDB on-demand | ≈ $1.25 per million write request units (1 KB), ≈ $0.25 per million read request units (4 KB), $0.25/GB-month storage |
| S3 Standard | ≈ $0.023/GB-month, ≈ $0.005 per 1,000 PUT/POST, ≈ $0.0004 per 1,000 GET |
| SQS standard | ≈ $0.40 per million requests (64 KB chunks) |
| Lambda arm64 | ≈ $0.20 per million requests + ≈ $0.0000133 per GB-second |
| HTTP API | ≈ $1.00 per million requests |
| WebSocket API | ≈ $1.00 per million messages (32 KB units) + ≈ $0.25 per million connection-minutes |
| CloudWatch alarms | ≈ $0.10 per standard alarm per month |
| A "small team" | 5 people, 3 projects, 500 test cases, 40 manual runs of ~50 cases per month, 3,000 CI reports per month of ~300 results each, 2 GB of evidence |

## Fixed monthly cost

| Item | Estimate |
| --- | --- |
| 3 new alarms | ≈ $0.30 |
| QA queue + DLQ, evidence bucket, WebSocket API with no traffic | $0 (pay per use) |
| QA processor event source long polling while idle | A few hundred thousand empty receives per month, ≈ $0.10–0.20 (often inside the SQS free tier) |

## Automated reports

Per report with 300 results: 1 HTTP API request, 1 ingestion invocation (~50 ms at 256 MB), ~4 small DynamoDB
writes at ingestion (rate counter, idempotency, upload record when used), 1–5 SQS requests, a processor share
(~200–500 ms at 512 MB), and ~305 DynamoDB writes (report + suites + one item per result, each under 1 KB) plus a
few reads and one activity event.

| Reports / month (300 results each) | DynamoDB writes | Lambda + API + SQS | Storage at steady state (180-day TTL) | **Total (estimate)** |
| --- | --- | --- | --- | --- |
| 1,000 | ≈ $0.40 | < $0.05 | ≈ 0.7 GB ≈ $0.20 | **≈ $0.65** |
| 3,000 (small team) | ≈ $1.15 | ≈ $0.10 | ≈ 2.2 GB ≈ $0.55 | **≈ $1.80** |
| 30,000 | ≈ $11.50 | ≈ $1 | ≈ 22 GB ≈ $5.50 | **≈ $18** |

Storage assumes ~0.4 KB per stored result, kept for 180 days, so the table holds about six months of reports (plus
PITR in production, ≈ $0.20/GB-month). Cost is dominated by **stored results**: each result is one write. At most 5,000 results are stored per report
(`QA_RESULTS_PER_REPORT_MAX`), so a 5,000-test suite costs ≈ $0.006 per report in writes. Sending one report per
suite per push is fine; sending every test as its own report is not. Large uploads add one S3 POST, one GET and one
DELETE (fractions of a cent).

## Manual QA

Creating and editing plans, cases and defects is a handful of writes per action. A run of 50 cases writes ~50
executions at start, a few writes per saved step, and run/case updates on finalize: roughly 300–500 writes per run.
40 runs a month ≈ 20,000 writes ≈ **$0.03**. Overview and list pages read whole project partitions (bounded to 5,000
items per entity type); a team viewing QA pages a few hundred times a day stays well under **$1/month** in reads and
Lambda time.

## Evidence

| Evidence stored | Storage | Uploads/downloads (1,000 each) | **Total (estimate)** |
| --- | --- | --- | --- |
| 2 GB | ≈ $0.05 | ≈ $0.01 | **≈ $0.06** |
| 50 GB | ≈ $1.15 | ≈ $0.01 | **≈ $1.20** |

Storage grows until the lifecycle rule (`PML_QA_EVIDENCE_RETENTION_DAYS`, 365 by default) expires objects. Videos
are the biggest driver; keep recordings short. Data transfer out for downloads is billed at the usual internet egress
rate (≈ $0.09/GB beyond the free allowance).

## Live updates (WebSocket)

Each open signed-in tab keeps one WebSocket connection: ≈ 43,800 connection-minutes per tab per month left open
24×7 (≈ $0.01), plus one message per change hint per tab. 5 people with 2 tabs open during working hours and a few
thousand changes per day stays under **$0.50/month**. Live updates also cut polling from every 60 seconds to every
5 minutes, which saves more in API requests, Lambda time and DynamoDB reads than the socket costs.

## Small team total

For the "small team" above: automated ≈ $1.80, manual ≈ $0.05, evidence ≈ $0.06, WebSocket ≈ $0.20, alarms ≈ $0.30
— **about $2–3 per month** on top of v0.2. The main levers are the number of stored automated results and the amount
of evidence (videos).

## Cost controls

* Per-key QA rate limit (60/min) and API Gateway throttling.
* `QA_RESULTS_PER_REPORT_MAX`, `QA_REPORT_RETENTION_DAYS`, evidence size limit and retention.
* `PML_QA_PROCESSOR_MAX_CONCURRENCY` bounds processor parallelism.
* An AWS Budget alert is recommended before going live.
