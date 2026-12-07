# Work-in-progress limits

Work-in-progress (WIP) limits stop a project, a person's agents or a machine from taking on more work than it
can finish. Since v0.5.1 they are **enforced**: a request that would exceed a limit is refused with
`409 wip_limit_reached` and a message that names the limit and the current count, for example
`WIP limit reached: The in development stage allows 3 tasks (3 now).`

## What can be limited

| Limit | Where it is set | What is counted |
| --- | --- | --- |
| Kanban stage (per status) | Workflow settings → *Kanban stages* (`wip_limits`) | every task in that status |
| Project | Workflow settings → *Tasks in progress in the project* (`project_wip_limit`) | tasks in progress |
| Capability group | Workflow settings → *Capability groups* (`capability_groups[].wip_limit`) | the group's tasks in progress, and separately its active jobs |
| Agent (v0.4) | Account-wide limits (`/v1/wip/settings`, `agents`) | tasks in progress assigned to the agent, in every project |
| Agent profile (v0.5) | Account-wide limits (`agent_profiles`) | active jobs of the profile |
| Host | Account-wide limits (`hosts`) | active jobs dispatched to or running on the host |

* A task is **in progress** while its status is *Assigned*, *In development*, *Code review* or *Integration*.
* A job is **active** while it is dispatched to a host and waiting to be claimed, or claimed, starting,
  running or cancelling. A host's `max_concurrent` (slots for *running* jobs) still applies; the WIP limit also
  counts jobs that wait in the host's queue.
* A **capability group** is a named group in the project's workflow settings: `{name, capability, agent_ids,
  wip_limit}`. Its members are the agent profiles whose *capabilities* include the tag and the v0.4 agents
  listed in `agent_ids` (v0.4 agents have no capability tags). A task belongs to the group when its
  *agent group* is the group's name or it is assigned to one of the listed agents.

Stage limits were already stored before v0.5.1 and shown on the board; they are now enforced. Existing tasks
are counted the first time a limit is used, so a stage that is already over its limit simply accepts no new
task until enough leave it.

## Where limits are enforced

* **Status changes** (task page, board drag and drop, keyboard moves, bulk transitions): entering a limited
  stage, or entering *in progress* for a project, agent or group limit.
* **Assignment** (`PATCH` of `assigned_agent_id` / `assigned_agent_group` on a task that is in progress).
* **Task creation** directly into a limited stage (for example *Ready for development*).
* **Dispatch** of an execution job (manual and automatic): the host, the job's agent profile and every
  capability group whose tag the profile has. The dispatch preview lists a host at its limit as *not
  eligible* with the reason, and shows agent-profile/group limits as job-level reasons.
  Order of the dispatch checks: account gates (remote execution disabled, emergency stop) and the other job
  rules first, then prerequisites and host choice, then **WIP limits**, then **budgets**. Dispatch reserves no
  budget: the reservation is made atomically when a host claims the job, so a WIP rejection never leaves a
  reservation behind, and a budget rejection takes no WIP slot.

Leaving a stage, leaving *in progress*, unassigning, and a job finishing (completed, failed, cancelled,
expired…) free the slot. The task page lists each status change that a limit blocks, with the reason.

## Overrides

A project can allow overrides: Workflow settings → *Allow users to override WIP limits*
(`allow_wip_override`, off by default). Then a signed-in **user** may exceed a limit:

* status change: `override: true` and a `reason` in the transition request (the same switch as a dependency
  override; each gate still needs its own project permission);
* assignment: `wip_override: true` and `override_reason` in the task `PATCH`;
* dispatch: `wip_override: true` and `wip_override_reason` in `POST /v1/jobs/{jobId}/dispatch`.

Every override is recorded in the **audit log** (`work.task_wip_override` or `execution.job_wip_override`, with
the limits that were exceeded and the reason) and in the **task history** (a `wip_override` entry). Agents,
GitHub events, synchronisation and automatic dispatch never override.

## How concurrent requests are kept within a limit

Each limited scope has one *count item* in the platform table (`ACCT#<account>#WIP` / `CNT#<scope>`) holding
the set of task or job ids it currently counts. Entering a scope adds the id with a **conditional write**
(`size(members) < limit` unless the id is already a member) and leaving it removes the id; both run in the
**same DynamoDB transaction** as the task's versioned update or the job's dispatch update. Two requests racing
for the last slot are therefore serialised by DynamoDB on the count item: one succeeds, the other's whole
transaction is cancelled (its task or job is left unchanged) and it is answered `409 wip_limit_reached` with
the fresh count. Adding or removing an id twice has no effect, so retries cannot double count.

* Count items are built lazily from the stored tasks/jobs the first time a limited scope is used (a
  conditional put, so a concurrent builder cannot overwrite a count that is already in use).
* Removing a limit, or changing a capability group's tag or agents, deletes the count item; it is rebuilt if
  the limit is set again.
* Job count items are pruned before each dispatch: ids of jobs that are no longer active (or no longer on
  that host) are removed, so a job that ends by any path frees its slot.
* `POST /v1/projects/{projectId}/work/wip/reconcile` rebuilds every count item of the project (and the
  account-wide ones) from the stored data.

### What the tests prove, and what they do not

The backend tests run against **moto**. They cover every enforcement path, overrides and their audit entries,
the conditional write refusing a member beyond the limit, a transaction cancelled because another writer took
the last slot after the pre-check (simulated stale read), and six threads racing for two slots with a barrier
that makes all of them pass the pre-check first. moto's DynamoDB backend is not thread-safe, so that test makes
each backend call atomic with a lock (which is what DynamoDB guarantees per request); it verifies the logic,
not the real service. **Real-concurrency verification has not been performed.**

A DynamoDB Local suite (planned in another branch) can add: many processes transitioning tasks into the same
stage at once against a real transaction coordinator; verifying `TransactionCanceledException` reasons map to
`wip_limit_reached` versus `version_conflict`; a count-item rebuild racing with writers; and throughput of a
hot count item (all writers of one stage contend on one item — acceptable for team-sized limits, and the
reason limits are per scope rather than global).

Known limitations: the lazy build of an *agent* count reads the agent index (`gsi1`), which is eventually
consistent; run *reconcile* if a count looks wrong right after enabling a limit. A job that is moved back to the
queue without a host keeps its host slot until it is dispatched again or ends.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/work/wip` | every limit of the project with its current count |
| POST | `/v1/projects/{projectId}/work/wip/reconcile` | rebuild the count items from stored data |
| GET | `/v1/wip` | account-wide limits with current counts |
| GET / PUT | `/v1/wip/settings` | account-wide limits: `{hosts, agents, agent_profiles}` (id → limit, 1–10000), optimistic `expected_version` |

Additive fields: workflow settings `project_wip_limit`, `allow_wip_override`, `capability_groups`; allowed
transitions `wip_limited`, `wip`; dispatch preview `wip` and candidate `wip_limited`; dispatch body
`wip_override`, `wip_override_reason`; task `PATCH` `wip_override`, `override_reason`.
