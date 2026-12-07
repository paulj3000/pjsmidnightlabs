# Budgets and cost enforcement

v0.5.1 adds spending limits to remote execution. This page explains what is enforced, what is only estimated,
and what cannot be enforced at all for each provider. **Read the limitations before you rely on a budget to stop
spending.** API details are in the [API contract](api-contract.md) (section C).

## In short

* Every amount has a **cost kind**:
  * **Provider reported**: the provider (the agent CLI) reported the cost itself.
  * **Estimated**: a reservation or a host estimate. It is never exact and the dashboard always labels it.
  * **Subscription**: the provider bills a flat-rate plan, so a job has no cost of its own.
  * **Unknown**: nothing is known about the cost.
* Provider-reported and estimated spend are stored and shown separately. An estimate is never shown as a
  reported or exact cost.
* Monetary *hard* enforcement only works when the provider reports cost. Even then it is only as good as the
  reported usage and how often the lease is renewed. See [Overshoot](#overshoot-why-a-hard-limit-can-be-exceeded).
* Remote execution stays off by default. Budgets add restrictions and never enable anything.

## Limits you can set

| Limit | Where | Period | Enforced how |
| --- | --- | --- | --- |
| `max_cost_usd` per job | Agent profile and/or execution profile (the lower value applies) | per job attempt | Reserved at claim. The job is cancelled on lease renewal once the provider-reported cost reaches it. |
| `max_tokens` per job | Execution profile | per job attempt | The job is cancelled on lease renewal once the provider-reported tokens reach it. |
| `max_duration_seconds` per job | Agent and execution profiles, capped by `max_job_duration_seconds` in the account settings and the project budget policy | per job attempt | The host enforces it locally, and the server checks it on every lease renewal (`time_limit`). |
| Agent profile spending limit | `PUT /v1/agent-profiles/{id}/budget` | UTC day and UTC month | Atomic reservation at claim. Over the limit, new claims are blocked. |
| Project limit | `PUT /v1/projects/{id}/budget-policy` | UTC day and UTC month | Same as the agent profile limit |
| Account limit | `PUT /v1/budgets/settings` | UTC day and UTC month | Same as the agent profile limit |
| Offline limit | `max_offline_seconds` in the account settings (default 300, 60–3600) | per job | The host stops a managed job that cannot renew its lease for this long. |

Warning thresholds are account-wide, with a default of 50 %, 80 % and 100 %. Each threshold creates a stored
notification (`budget.warning`, or `budget.exhausted` at 100 %) once per budget and period. A budget event is
also recorded.

### Day and month buckets are UTC

A day is a UTC calendar day (`YYYY-MM-DD`) and a month is a UTC calendar month (`YYYY-MM`). A job's spend counts
toward the day and month in which its reservation was made (the claim), even if it finishes after midnight UTC.
The status page shows when each bucket resets.

## How a budget is applied to a job

1. **Submit.** If the account or the project sets `require_hard_cost_limit`, the job must use a provider that
   reports cost **and** have a `max_cost_usd`. If not, submit fails with `409 hard_cost_limit_unsupported`,
   and the response lists the reasons. The project can grant a **policy exception** instead: set
   `cost_limit_exception: true` with a written `cost_limit_exception_reason`. Granting and revoking an exception
   are audited (`budget.policy_exception_granted` / `_revoked`). Every job that runs under the exception is
   also audited (`budget.policy_exception_used`), and the job page shows the exception.
2. **Dispatch, dispatch preview and claim** re-check the policy. They also check every budget that applies
   (account, project, agent profile × day, month). An exhausted budget blocks the job with a clear reason, for
   example *"The account daily budget (UTC 2026-12-07) is exhausted: $9.50 committed … of $10.00; this job
   would reserve an estimated $1.00."*
3. **Claim (atomic reservation).** The claim transaction reserves the job's `max_cost_usd`. Without one, it
   reserves the account's `default_job_estimate_usd` (default $1.00). Subscription providers reserve $0. Each
   budget counter is updated with a conditional `ADD` (`committed_usd <= limit − amount`) in the **same
   DynamoDB transaction** as the claim. Simultaneous claims therefore cannot commit more than a shared budget:
   when one fails, the whole claim is rolled back and the job stays queued.
4. **Lease renewal.** The host may send `usage`. Provider-reported cost above the reservation is added to the
   budgets immediately. The response asks the host to cancel (`cancel: true`) in these cases:
   * `cancel_reason: budget_exhausted`: the provider-reported cost or tokens reached the job limit, or the
     reported spend pushed a shared budget over its limit;
   * `cancel_reason: time_limit`: the job has run longer than its `max_duration_seconds`.

   The job moves to `cancelling`. The host stops the process tree and completes the job as `cancelled`.
   **Estimated numbers never cancel a job.**
5. **Settlement** happens when the job leaves the leased states (completed, failed, cancelled, interrupted,
   requeued, recovery required):
   * if the provider reported a cost, that cost becomes the spend (**provider reported**);
   * if the agent never started, the reservation is **released** in full (cancelled before start, lease
     expired before start, host lost before start);
   * with a subscription provider, the spend is $0 (**subscription**);
   * otherwise the host's estimate is used if it sent one, else the reservation **stays as estimated spend**.

   Settlement runs as one transaction conditioned on the reservation still being active. A duplicate completion
   or a retried request can therefore never count twice. Each attempt of a job has its own reservation.

## Provider capabilities and limitations

| Provider | Cost kind | Cost reported? | Tokens reported? | Hard monetary limit possible? | Notes |
| --- | --- | --- | --- | --- | --- |
| Claude Code (`claude_code`) | provider reported | **When present**: the CLI's JSON / stream-JSON result may include a total cost. The host reports it as provider reported only when it is present. | Usually, in the result | Yes, subject to the overshoot window | The cost is often known only in the final result, so a running job can exceed its limit before the server knows. If the result has no cost, the reservation is kept as estimated spend. |
| Codex (`codex`) | estimated | No | May be reported | **No** | `max_tokens` can be enforced on renewal only when the host reports tokens while the job runs. Monetary spend is the reservation or a host estimate. |
| GitHub Copilot CLI (`copilot_cli`) | subscription | No | No | **No** | Billed through a subscription. Budgets cannot limit Copilot spend; only the time and output limits apply. |
| OpenCode (`opencode`, v0.6) | estimated | **Estimated** per model step from the models.dev price catalog (0 for subscription logins, local and unpriced models) | Yes, per step while running | **No** (no native cap) | The host Orchestrator stops the job when the summed step estimate reaches `max_cost_usd` or the tokens reach `max_tokens`; one step can overshoot. A cost limit with a local model is refused by default ([OpenCode](opencode.md)). |
| Custom (`custom`) | unknown, unless the execution profile declares `cost_kind` | Depends on your local command | Depends | Only when declared `provider_reported` **and** your command really reports the cost | The server cannot verify what a custom command reports. |
| Simulated (`simulated`) | provider reported (synthetic) | Synthetic numbers | Synthetic | Yes (tests and demos only) | Clearly labelled simulated. Its numbers say nothing about real providers. |

What is **hard-enforced** by the server:

* No new dispatch or claim once a budget is committed. This is atomic, including under concurrent claims.
* The job time limit, checked on each lease renewal.
* The `require_hard_cost_limit` policy, at submit, dispatch and claim.

What the server can only **request**:

* Cancelling a running job. The host must stop it; a host that is offline cannot be stopped from the website.
  Once `max_offline_seconds` passes without a lease renewal, the host's local watchdog stops it.

What is **estimated**:

* Every reservation, every host estimate, and spend from providers that do not report cost.

What is **not enforceable**:

* Subscription spend (Copilot).
* Cost that a provider never reports.
* Anything a custom command misreports.

## Overshoot: why a hard limit can be exceeded

Monetary enforcement is only as good as the provider-reported usage and how often the lease is renewed:

* The server learns about spend only from lease renewals and completion. The host renews about every
  `lease_seconds / 3` (100 seconds with the defaults). Everything the agent spends between two renewals can go
  past the limit before the server can react.
* Providers that report cost only in the final result (typical for Claude Code) can overshoot by a whole run.
  The final cost is still recorded exactly, as provider reported, and an `overshoot` budget event is created.
* Cancelling takes effect only when the host receives the response and stops the process.
* Shared budgets are protected against *new* work atomically. Reported overshoot of jobs that are already
  running is added as it is reported, so `committed_usd` can end up above the limit. The status page then
  shows the budget as exhausted, and new claims stay blocked until the next UTC day or month.

Set limits with this window in mind: for example, a job `max_cost_usd` below what you can afford to lose,
and an account daily limit with headroom.

## Where to see it

* **Infrastructure → Budgets** (`/infrastructure/budgets`): account settings, project and agent profile
  limits, today's and this month's usage, split into provider reported, estimated and reserved, the provider
  capability table and the budget events.
* **Job page → Budget panel**: the cost kind, the assigned limits, the hard-limit policy (and any exception),
  and each reservation with reported and estimated amounts shown separately.
* **Notifications**: `budget.warning` and `budget.exhausted`.

## Data

All items are stored in the caller's account partition `ACCT#<a>#BUDGET` (see the
[API contract](api-contract.md), section C). Counters keep 400 days of history (TTL), and events are kept for
90 days.
