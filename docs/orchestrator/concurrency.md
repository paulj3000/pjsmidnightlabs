# Distributed execution and concurrency: what is verified

This page states exactly what has been verified about concurrent job coordination (claims, leases, fencing,
completion, cancellation, approvals, capacity), how, and what has **not** been verified.

**No real AWS verification has been performed.** Everything below was run against DynamoDB Local (a local,
single-process emulator from AWS) and against moto. The opt-in AWS procedure further down exists but has not been
run.

## Why a separate suite

The default test run uses moto. moto serialises requests and is not thread-safe, so the moto tests can only replay a
race *sequentially* (two writers using the same stale snapshot, one after the other). That proves the condition
expressions are right, but not that two requests arriving at the same time behave correctly.

`backend/tests/test_concurrency_ddb_local.py` (marker `dynamodb_local`) calls the **real Lambda handlers**
(dashboard API and Orchestrator API, including authentication, request-id replay protection and validation) from
several threads that are released together by a `threading.Barrier`, so the requests overlap on a DynamoDB engine
that evaluates the conditional writes and `TransactWriteItems` itself. Each thread has its own boto3 session and
client, like separate Lambda instances. One test runs the claim race from separate OS processes. Some races add
random jitter or a per-iteration head start so that, over the repetitions, every interleaving occurs and not only
the one favoured by the faster code path. Each race is repeated `PML_CONCURRENCY_REPEAT` times (default 20).

The tables are created per run under a unique name with exactly the key schema and `gsi1` of the CDK table
(`backend/shared/schema.py`, which a test keeps in sync with `amplify/pml/resources.ts`).

## How to run

```bash
scripts/run_concurrency_tests.sh                 # starts DynamoDB Local, creates tables, runs, cleans up
PML_CONCURRENCY_REPEAT=50 scripts/run_concurrency_tests.sh -k claim
PML_DDB_LOCAL_URL=http://127.0.0.1:8000 python -m pytest -m dynamodb_local backend/tests/test_concurrency_ddb_local.py
```

The script uses, in order: an existing `PML_DDB_LOCAL_URL`; `DYNAMODB_LOCAL_DIR` (an extracted DynamoDB Local) with
Java; the `amazon/dynamodb-local` Docker image when a Docker daemon is available; otherwise it downloads the official
archive from `s3.us-west-2.amazonaws.com/dynamodb-local/` (SHA-256 checked against the published checksum) into
`~/.cache/pml/dynamodb-local` and runs it with Java. DynamoDB Local is started in memory with telemetry disabled.
Without `PML_DDB_LOCAL_URL` (or the AWS opt-in) every test in the suite is **skipped**, so the default `pytest` run
needs no DynamoDB Local.

CI: the `concurrency` job in `.github/workflows/ci.yml` runs the suite against the `amazon/dynamodb-local` service
container with `PML_CONCURRENCY_REPEAT=10`. It uses no AWS credentials.

Deterministic moto regressions of every bug found here are in `backend/tests/test_execution_race_regressions.py`
(default run).

## Invariants asserted on every repetition

* A job never has two valid leases: after every race, the old `lease_id`/`fence` and any new one are probed and at
  most one is accepted; a stale worker's renewal, events and completion are `409 stale_lease`.
* Exactly one claimant per job; one attempt record per claim; `fence` increases by exactly one per claim.
* Host and agent slot sets (`SLOT#HOST#…`, `SLOT#AGENT#…`) never exceed `max_concurrent`, always equal the set of
  leased jobs, and are empty again after every job finished (no drift, no leak).
* No lost updates: status never moves backwards (`running` → `starting`), a `cancelling` job is never put back to
  `running`, `prompt_hash`/`execution_hash` always match the stored prompt and execution fields, one approval record
  per approval, one dispatch wins.
* Every loser gets a clean 4xx (`409 stale_lease`, `job_changed`, `invalid_transition`, `prompt_changed`,
  `duplicate_request`, `401 host_credential_revoked`), never a 5xx.

## Verified locally (DynamoDB Local 1.25.1, `PML_CONCURRENCY_REPEAT=20`)

Run of `scripts/run_concurrency_tests.sh` on 2026-12-07 (Linux, DynamoDB Local in memory, one Python process with
per-thread clients plus the multi-process test): **20 tests passed, 1 530 racing requests**, 0 server errors, 0
invariant violations. "Outcomes" shows which interleavings actually occurred, so the reader can see both sides of each
race were exercised.

| Race (real handlers, barrier-released) | Runs | Racing requests | Outcomes observed |
| --- | ---: | ---: | --- |
| 6 claim requests of one host for one job | 20 | 120 | exactly one winner 20/20 |
| Host A claims ×2, user re-dispatches to B, B claims ×2 | 20 | 100 | A won 17, dispatch won (nobody claimed in the race) 3; never two claimants |
| 3 hosts (2 slots) × 9 jobs, agent limit 4, 2 pollers per host, then concurrent completion of all | 20 | 200 | 4 claimed every time; slots ≤ limits; slot sets empty after completion |
| Same claim race from 4 separate OS processes | 10 | 40 | A won 4, not claimed 6; never two claimants |
| 6 simultaneous renewals of one lease (starting/running mixed) | 20 | 120 | all accepted, final status `running` 20/20 |
| User cancel vs 3 renewals moving the status | 20 | 80 | cancel applied 20/20, status `cancelling` |
| Expired lease: maintenance expiry + 2 re-claims vs late renewal | 20 | 80 | expired+re-claimed in race 1, expired then re-claimed 12, late renewal won 7; never two valid leases |
| Running job: expiry vs 2 late renewals | 20 | 60 | recovery_required 1, renewal won 19 |
| Stale worker (old fence) complete ×2 + renew vs current worker complete | 20 | 80 | stale refused 20/20 (`stale_lease`), current completion applied |
| 4 duplicate completions (completed/failed mixed) | 20 | 80 | exactly one applied (completed 17, failed 3), others answered `duplicate: true` |
| 5 renewals with the same `X-PML-Request-Id` | 20 | 100 | processed once 20/20, others `duplicate_request` |
| User cancel vs host completion | 20 | 40 | cancel 200 then completion applied 15, completion first and cancel `invalid_transition` 5 |
| 5 concurrent retries of a failed job | 20 | 100 | one retry 20/20; re-claim gets attempt 2, fence 2 |
| Credential revocation vs 2 renewals + completion | 20 | 80 | completed before revocation 8, recovery_required after expiry 12; every call after revocation `401` |
| Host deregistration vs renewals | 10 | 30 | `cancelling`, `401` afterwards, `recovery_required` on expiry 10/10 |
| Approve vs prompt edit | 20 | 40 | edit first (approve `prompt_changed`/`job_changed`) 12, approve first then approval invalidated by the edit 8; a claimable job always carries an approval of its current hashes |
| Double approve / approve vs reject | 20 | 40 | exactly one decision and one approval record 20/20 |
| 3 concurrent edits of different fields | 20 | 60 | 1, 2 or 3 applied (2/8/10); hashes always match the stored job |
| 2 dispatches to different hosts | 20 | 40 | exactly one 20/20, loser `job_changed` |
| Claim vs edit to a repository the project does not allow (approval carried over) | 20 | 40 | claim won with the allowed repository 15, edit won and the job was no longer claimable 5 |

Default run (moto, no DynamoDB Local) on the same branch: 1 287 passed, 22 skipped (the 20 tests above plus 2
pre-existing skips).

## Race bugs found and fixed

The suite failed on the code as merged in v0.5 in the first five cases below; each fix is minimal and has a
deterministic moto regression test.

1. **Renewal regressed the status** (`claims.renew_lease`). Two renewals of the same lease (host retry, out-of-order
   delivery) asking `starting` and `running` could leave the job `starting` after it was `running`. *Fix:* a renewal
   that changes the status is conditioned on the status it read; the loser re-reads and retries (bounded: the status
   can change at most three times while leased), re-validating the lease each time.
2. **A user cancel could be overwritten by a renewal** (same place). Renewal read `claimed`, the cancel wrote
   `cancelling`, the renewal then wrote `running`: the job showed `running` and its lease expiry would have produced
   `recovery_required` instead of `cancelled`. *Fix:* same condition as 1.
3. **Concurrent edits stored hashes of a prompt that was not stored** (`jobs.update_job`). Edit A changed the prompt,
   edit B (priority) computed the hashes from its older snapshot and overwrote them. Approval was not bypassable
   (claims recompute the hash), but the job became unapprovable and the record inconsistent. *Fix:* the edit is
   conditioned on the version that was read (`409 job_changed` for the loser).
4. **Two dispatches both succeeded** (`dispatch.dispatch_item`): last writer silently won. *Fix:* conditioned on the
   version read.
5. **A claim could hand out a job whose edit landed between the eligibility check and the write**
   (`claims.try_claim`). With `reapprove_on_prompt_change` off (approval carried over), changing the repository to
   one the project does not allow, at the same moment as a claim, could give the host the disallowed repository.
   *Fix:* the claim transaction is also conditioned on the version of the snapshot the rules were checked on.
6. **User cancel failed with `409 job_changed` when a renewal moved the status at the same time** (usability, found
   by the same race). *Fix:* `jobs.cancel_job` re-reads and retries (bounded); a job that finished meanwhile is
   refused with `invalid_transition`.

Budgets under these retries (integration with the v0.5.1 budget reservations): the reservation is part of the claim
transaction, so a lost claim reserves nothing; settlement/release runs only after a successful transition out of the
lease and is itself conditioned on `status = active` (at most once). A renewal that loses a status race re-runs the
budget check: storing running usage is conditioned on the reservation's `counted_usd`, so an overshoot is counted
once, and the `cancel_requested` budget event / `budget.exhausted` notification are recorded only after the
renewal's write succeeded. Regression tests: `backend/tests/test_budget_race_regressions.py`.

Emergency stop, project kill switch and host deregistration did not need a change: a cancel that loses a race there
is caught by the next lease renewal, which re-checks the kill conditions itself (verified by the deregistration
race).

## Capacity limits that exist (and those that do not)

Enforced atomically today: **host** `max_concurrent` (configured, capped by what the host reports) and **agent
profile** `max_concurrent`, both as slot sets updated in the claim transaction. There is **no account-level or
project-level concurrency limit** in the code at this point, so none is tested; budget reservations are a separate
workstream. Any future account/project limit should be another slot item in the same claim transaction (the
DynamoDB transaction limit of 100 items leaves room).

## Opt-in procedure against isolated non-production AWS tables (not run)

`scripts/run_concurrency_tests_aws.sh` runs the same suite against tables it creates and deletes itself in a real
AWS account. It refuses to run unless all of these hold:

* `PML_AWS_CONCURRENCY_TEST=1` and an explicit `AWS_REGION`;
* `PML_AWS_CONCURRENCY_ACCOUNT=<12 digits>` equals the account of the current credentials (`sts get-caller-identity`);
* no `AWS_ENDPOINT_URL*` / `PML_DDB_LOCAL_URL`;
* every table name contains `concurrency-test` and does not contain `prod`/`amplify` nor equal or start with a platform
  table name (`pml-platform`, …) — checked for create **and** delete (`scripts/concurrency_tables.py`).

Tables are `pml-concurrency-test-<run id>-{accounts,api_keys,agents,messages,platform}`, on-demand, deleted on exit
(also on failure or Ctrl-C; the script prints the names to delete manually if deletion fails). Use a sandbox account.
Minimal IAM: `dynamodb:CreateTable`, `DeleteTable`, `DescribeTable`, `GetItem`, `PutItem`, `UpdateItem`,
`DeleteItem`, `Query`, `ConditionCheckItem` on `arn:aws:dynamodb:<region>:<account>:table/pml-concurrency-test-*`
(and its `/index/*`), plus `sts:GetCallerIdentity`. Default repetitions are 10; cost is a few thousand on-demand
requests per run.

What it would add over DynamoDB Local: real transaction conflict handling under load (`TransactionConflict`
cancellations and SDK retries), real network latency and concurrency between distinct connections to a regional
endpoint, eventually consistent `gsi1` reads for the host queue (the claim then re-reads the job with a consistent
read, so a stale index entry can only cause a skipped or lost claim, never a double claim — this is the property the
AWS run would confirm), throttling behaviour and real item-size/transaction limits. It would still not exercise
multiple Lambda instances, API Gateway or real hosts.

## Remaining distributed-system limitations

* **Clock skew.** Lease expiry is decided by server clocks only (`lease_expires_at` is written and compared by the
  Lambdas), so host clock skew does not affect fencing. Host requests must carry `X-PML-Timestamp` within ±300 s.
  Lambda clocks are NTP-synchronised by AWS but not perfectly; a skew of a few seconds between the Lambda that
  renews and the maintenance Lambda shifts expiry by that amount. Tests move one in-process clock; real skew was not
  tested.
* **Lease expiry window.** A lease is valid until the maintenance evaluator (every minute) expires it, so a late
  renewal after `lease_expires_at` but before expiry is processed still wins (verified as an allowed outcome).
  Worst case a job is reclaimable only `lease_seconds` + ~60 s after the host went silent. During that window a host
  that lost connectivity keeps running the agent locally for up to `max_offline_seconds`; the server marks such a job
  `recovery_required` (never re-run automatically) because side effects are possible. Fencing prevents the old
  worker from writing results after a reclaim; it cannot stop local side effects (commits, pushes) the agent made.
* **At-least-once events.** Activity events and notifications after a transition are written outside the
  transaction (best effort; notifications use dedupe keys, activity entries may duplicate on Lambda retries).
  EventBridge/SQS-driven paths deliver at least once. Task side effects of a completion are recorded only by the
  winning completion.
* **Disconnected hosts.** A host that is offline cannot be told to cancel; cancellation takes effect at its next
  successful renewal or heartbeat, or the lease expires. Credential revocation and deregistration reject every later
  host call (`401`), but a request authenticated just before the revocation committed can still complete
  (observed in the revocation race: renewals/completions racing the revocation sometimes succeed). The job then
  follows the normal lease-expiry path (`recovery_required` once running).
* **DynamoDB Local is not DynamoDB.** It is a single-process Java emulator on one machine: it evaluates condition
  expressions and transactions correctly for these tests, but it has no partitions, no replication, no throttling,
  strongly consistent global secondary indexes in practice, and different latency and internal locking. The tests
  ran threads in one Python process (plus one multi-process test) against one endpoint; they do not prove behaviour
  under real Lambda concurrency, API Gateway retries or network partitions.
* **Repetition is not proof.** Each race ran a fixed number of times; rare interleavings may not have occurred. The
  conditions themselves are additionally covered by deterministic regression tests.
