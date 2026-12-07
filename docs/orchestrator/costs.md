# Remote orchestration costs (rough estimates)

Order-of-magnitude estimates on the same price basis as [Task Manager costs](../work/costs.md) and
`docs/deployment/cost-estimate.md`: us-east-1 list prices, on-demand, December 2026, free tiers ignored; add ~10–20 %
for us-west-1. **Check them with the AWS Pricing Calculator** before relying on them. AI provider usage (Claude Code,
Codex) is billed by the provider, not by AWS, and is usually far larger than everything below.

## What v0.5 adds

* **No new table.** Hosts, jobs, logs, rules and notifications are items in `pml-platform` (sparse `gsi1` uses only).
* **Orchestrator API** — one Lambda behind the existing HTTP API, called by hosts over HTTPS.
* **Two scheduled maintenance functions, every minute:** the job evaluator (lease expiry, waiting-job expiry,
  automatic dispatch) and the host health evaluator (offline detection). They run whether or not any host is
  enrolled. Schedules and alarms are defined by the infrastructure (`amplify/`); adjust these figures if your
  deployment differs.
* **Private S3** (the existing private QA evidence bucket, `acct/<a>/jobs/` prefix) for plain-text log exports, only when someone presses *Download*.
* No SQS credentials, NAT, EC2, containers or always-on services on the AWS side.

| Assumption | Value used |
| --- | --- |
| DynamoDB on-demand | ≈ $1.25 per million write request units (WRU), ≈ $0.25 per million read request units (RRU) |
| Lambda arm64 | ≈ $0.20 per million requests + ≈ $0.0000133 per GB-second |
| HTTP API | ≈ $1.00 per million requests |
| EventBridge scheduled rules | free |
| S3 Standard | ≈ $0.023/GB-month, ≈ $0.005 per 1,000 PUT |
| Host defaults | heartbeat every 60 s, claim poll every 15 s (only while the host may claim), lease 300 s renewed every 100 s |

## Fixed cost: the two every-minute functions

2 × 43,200 invocations/month ≈ 86,400 invocations, ~200 ms at 256 MB each:

| Item | Estimate |
| --- | --- |
| Lambda requests + duration | ≈ $0.02 + ≈ $0.06 |
| DynamoDB: ~16 small bounded queries per minute across the `JOBLEASE#`, `JOBDEADLINE#`, `JOBPENDING#` and `HOSTHEALTH#` shards | ≈ 0.7 M RRU ≈ $0.18 |
| CloudWatch Logs (a few lines per run) | ≈ $0.05–0.20 |
| **Total** | **≈ $0.30–0.50 per month**, independent of the number of hosts |

## Per host

| Activity | Requests per month | Estimate |
| --- | --- | --- |
| Heartbeats (every 60 s) | 43,200 API requests + Lambda; per heartbeat ~1 credential lookup + host read, replay guard put, host update, a sample every 5 minutes (~4 WRU, ~3 RRU) | API ≈ $0.04, Lambda ≈ $0.03, DynamoDB ≈ $0.25 → **≈ $0.30–0.35** |
| Claim polls (every 15 s, only when local and website execution are enabled and a slot is free) | 172,800 requests; each ~1 WRU (replay guard) + ~5 RRU (credential, host, settings, policy, queue) | API ≈ $0.17, Lambda ≈ $0.08, DynamoDB ≈ $0.45 → **≈ $0.70** |
| Heartbeat samples | ≤ 1 per 5 minutes, 7-day TTL | storage negligible |
| Worktree reports | only when worktrees change | negligible |

**A monitoring-only host ≈ $0.30–0.40/month; an execution-enabled idle host ≈ $1.00–1.20/month.** Raising
`poll_interval_seconds` to 60 cuts the claim share by four; the heartbeat interval can be tuned by the account
settings (5–3600 s).

## Per job

| Activity | Estimate |
| --- | --- |
| Lifecycle (create, submit, approve, dispatch, claim transaction, ~5 status changes, history, activity, notifications) | ~100 WRU + ~100 RRU ≈ $0.0002 |
| Lease renewals (every 100 s; a 30-minute job ≈ 18) | ≈ $0.0001 |
| Log events (one item per line, ≤ 1 KB each; e.g. 2,000 lines, batched ≤ 200 per request) | ≈ 2,000–2,500 WRU ≈ **$0.003** |
| Log storage (30-day TTL; 2,000 lines ≈ 1 MB) | ≈ $0.00025 |
| Log download (S3 PUT + GET, a few hundred KB) | < $0.0001 |
| Rules evaluated by the job's activity (at most 50 rules, bounded query) | < $0.0001 |

**≈ $0.003–0.01 per job**, dominated by log volume. A job hitting the 5 MiB per-attempt cap writes ~5,000–10,000
events ≈ $0.01.

## Examples

| Scenario | AWS estimate per month |
| --- | --- |
| Nothing enrolled (v0.5 deployed, everything off) | ≈ $0.30–0.50 (the two schedules) |
| 1 host monitoring existing agents | ≈ $0.70–0.90 |
| 2 execution hosts, 200 jobs | ≈ $3–4 |
| 10 execution hosts, 2,000 jobs, 5 rules, chatty logs | ≈ $15–30 |

The every-minute evaluators read sharded, bounded index pages, so their cost grows with the number of *expired or due*
items, not with total jobs. Host cost grows linearly with hosts and polling frequency; job cost with log volume.
Notifications are capped at 100 stored per account per hour.

## Not included

* AI provider charges (per token / per seat) — use the provider's spending limits; `max_cost_usd` is not enforced in
  v0.5.
* Optional EC2 hosts in your own account — see [AWS EC2 host](aws-ec2.md).
* CloudWatch alarms added for the new functions (≈ $0.10 per alarm per month).
