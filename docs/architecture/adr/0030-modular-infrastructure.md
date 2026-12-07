# ADR-0030: Modular infrastructure with Amplify-managed nested stacks

* Status: Accepted (v0.5.2)
* Related: [ADR-0010](0010-amplify-gen2-backend.md) (Amplify Gen 2 backend),
  [ADR-0032](0032-shared-resources-and-cross-stack-references.md), [ADR-0033](0033-deployment-strategy.md),
  [ADR-0034](0034-capacity-management.md), [ADR-0035](0035-stateful-resource-protection.md)

## Context

All platform infrastructure lives in one Amplify custom nested stack, `pml` (`amplify/pml/resources.ts`, construct
`Pml`). At v0.5.1 its synthesized template has **461 resources** (470 with SES e-mail) against the **fixed** limit of
500 resources per CloudFormation template, and its HTTP API has **271 routes** against a default quota of 300 routes
per API ([inventory](../infrastructure-inventory.md)). v0.6 (shared AI Engine, AI project management) and v0.7 (AI
engineering intelligence) each add functions, queues, routes and alarms. They do not fit into `pml`.

`pml` also owns production data: five DynamoDB tables, the QA evidence bucket, the GitHub App secret, the API endpoint
URLs that agents, CI, GitHub, Trello and Orchestrator hosts are configured with. Moving any of these between stacks
changes or deletes physical resources ([ADR-0035](0035-stateful-resource-protection.md)).

Options considered:

1. **Keep growing `pml`.** Impossible beyond 500 resources; already above the 90 % block threshold.
2. **Split `pml` into several stacks by moving resources.** Every moved resource is deleted from one stack and created
   in another (new physical IDs, lost data for tables and buckets unless imported). High risk, no benefit for
   existing features.
3. **Independent CDK app(s) deployed by GitHub Actions.** A second deployment system next to Amplify, with its own
   credentials, ordering and rollback, and cross-application references through exports or Parameter Store. Two
   systems could fight over the same resources.
4. **New Amplify-managed nested stacks (`backend.createStack(...)`)** for new domains, referencing shared resources.

## Decision

* **Amplify Gen 2 stays the only deployment system.** New infrastructure is added as nested stacks of the Amplify
  root stack with `backend.createStack('<name>')` in `amplify/backend.ts`. No independent CDK app, no second
  pipeline.
* **`pml` is frozen for identity.** Its construct id (`Pml`), stack name, and every existing logical ID stay
  unchanged. No resource is moved out of it, renamed or replaced. Only additive changes are allowed (for example an
  output another stack needs, or code updates of its functions). The template diff guard enforces this
  ([ADR-0035](0035-stateful-resource-protection.md)).
* **New domains get new stacks.** v0.5.2 adds `ai` (`amplify/ai/resources.ts`, construct `AiResources`, id `Ai`): the
  shared AI Engine foundation with its own HTTP API, queue, DLQ, functions, IAM boundary and alarms
  ([ADR-0036](0036-ai-infrastructure-foundation.md)).
* **Logical boundaries are not all stacks.** The target boundaries are: core/shared services, agent monitoring,
  external integrations, QA, tasks/requirements, Orchestrator, shared AI Engine, AI engineering intelligence,
  build/release, analytics and commercial. They are code and ownership boundaries first. A boundary gets its own stack
  only when **all** of these hold:
  1. it needs its own deployable resources (an API, functions, queues, schedules), not just code in existing ones;
  2. its resources would push an existing stack over the 70 % warn threshold, or need a separate scaling, IAM or
     monitoring boundary (AI providers, untrusted workloads);
  3. it can depend only on `auth` and on the shared resources of `pml` (or other lower stacks) without cycles
     ([ADR-0032](0032-shared-resources-and-cross-stack-references.md));
  4. its expected size justifies a stack (rule of thumb: more than ~20 resources, or a separate API).
  Small additions that fit these rules go into the domain's existing stack; nothing goes into `pml`.
* Each new stack follows the `ai` pattern: a construct in `amplify/<domain>/resources.ts`, settings in
  `amplify/<domain>/settings.ts`, synth tests in `amplify/<domain>/resources.test.ts`, tags `Application` and
  `Environment`, and an entry in the capacity report.

## Consequences

* Existing production resources keep their identity: v0.5.2's synthesized diff for `pml` is 0 creates, 15 Lambda code
  updates, 0 replacements and 0 deletions (`infra/capacity/diff-v0.5.2.md`).
* The 500-resource limit now applies per domain stack; the `ai` stack starts at 26 resources (5.2 %).
* One nested-stack update operation may touch at most 2,500 resources across the whole hierarchy (fixed). The total
  is 504 synthesized resources at v0.5.2; the capacity gate checks it.
* Amplify deploys all stacks of a branch together, so a failure in any nested stack rolls back the whole branch
  deployment ([ADR-0033](0033-deployment-strategy.md)). This is the price of a single deployer and is accepted.
* `pml` keeps its temporary baseline exception (461–470 resources, 271 routes) until v0.6
  ([ADR-0034](0034-capacity-management.md)). It must not grow; new work goes elsewhere.
