# ADR-0025: Job claims with leases, fencing tokens and Recovery Required

* Status: Accepted (v0.5)

## Context
Jobs run on unreliable hosts over unreliable networks. Two hosts must never unintentionally run the same job, a worker
that lost contact must not overwrite newer state, completion reports are retried, and exactly-once execution cannot be
guaranteed. An agent that ran may already have created commits, pushed branches or opened pull requests.

## Options considered
1. **Queue visibility timeouts (SQS).** At-least-once delivery with no stale-worker protection and no per-host
   eligibility at receive time.
2. **Leases only.** Expiry alone cannot stop a slow worker that wakes up after its lease was reassigned.
3. **Conditional-write claims with renewable leases and a fencing token, plus a Recovery Required status (chosen).**

## Decision
* A job carries `fence` (incremented on every claim) and `lease_id`. Claim is one DynamoDB transaction: the job update
  conditioned on `status IN (queued, scheduled) AND fence = :f AND host_id = :h`, host and agent slot sets
  (`SLOT#HOST#`, `SLOT#AGENT#`) conditioned on `size(jobs) < max_concurrent`, the attempt record and history.
  Every eligibility rule is re-checked at claim time.
* Every later host write (lease renewal, events, complete) must carry the current `lease_id` and `fence` as part of its
  condition; otherwise `409 stale_lease`, and the Orchestrator stops the agent and reports nothing more.
* Leases last `lease_seconds` (default 300) and are renewed every third of that. Leased jobs are indexed on sparse
  `gsi1` partitions `JOBLEASE#<shard 0-3>` sorted by expiry; an every-minute evaluator reads only expired entries.
* On expiry: `claimed`/`starting` (agent not started) → `queued` again (attempt counted; `failed` after `max_attempts`);
  `running`/`cancelling` → `recovery_required`. Evaluator writes are conditioned on the lease and fence that were read.
* `complete` is idempotent per attempt; the host persists it before sending and retries until acknowledged. Event
  items are idempotent puts keyed by attempt and sequence.
* Host restarts report previously running jobs as interrupted with `side_effects_possible`; the server turns them into
  `recovery_required`. Recovery Required jobs leave only through an explicit, audited reconcile.

## Consequences
+ Two hosts can never both win a claim; a stale worker can never change a job again.
+ Retries are safe (idempotent completion, event dedupe, request-id replay guard).
+ Uncertain outcomes are surfaced to a person instead of re-running side effects.
− A person must reconcile Recovery Required jobs.
− Duplicate *execution* is still possible in one narrow case (an agent keeps running locally after its host lost
  contact and the job was manually retried); fencing guarantees its results are rejected, not that the process stops.
