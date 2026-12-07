# ADR-0020: Universal Integration Engine with provider adapters

* Status: Accepted (v0.4)

## Context
v0.4 integrates Trello and GitHub Issues with the native Task Manager, and Jira, Linear, Asana and Azure DevOps are
expected later. Each provider has its own authentication, data model, webhooks and rate limits. Embedding Trello
specifics in the Task Manager would make every future provider a cross-cutting change and risk provider data
bypassing task rules.

## Options considered
1. **Provider-specific code inside the Task Manager.** Fastest for one provider; does not scale and mixes trust levels.
2. **A generic engine with provider adapters behind one interface, and a single bridge into the Task Manager (chosen).**
3. **A third-party iPaaS / sync service.** Fewer lines of code, but credentials and task data leave the platform and
   the no-last-write-wins and verification rules cannot be enforced.

## Decision
* `backend/integrations/providers/base.py` defines `ProviderAdapter`: verify credentials, discover capabilities, list
  and describe containers, list/get items, create/update items, add comments, register/delete webhooks. Items are
  normalized (`ExternalItem`, `ExternalContainer`, `WebhookEvent`). Capability names: `read`, `webhooks`,
  `create_item`, `update_item`, `move_item`, `comment`. There is deliberately no delete/archive/close capability.
* `providers/registry.py` is the only place mapping a provider name to an adapter (`trello`, `github_issues`).
* `integrations/sync.py` implements initial, incremental, webhook, manual and reconcile synchronization for any
  adapter; `integrations/taskbridge.py` is the only module that changes tasks, always through `work.tasks` functions
  with actor type `sync`/`github`, so task validation, policy, history and the user-only verification rule apply.
* Storage: `pk = ACCT#<a>#INTEG` with `CONN#`, `BIND#`, `XRES#`, `XTASK#`, `CONFLICT#`, `SYNC#` and `WHEVT#` items; a
  global `INTEGCONN#<connection_id>` lookup maps a webhook's connection id to its account; the sparse `gsi1`
  `INTEG#ACTIVE` lists auto-sync connections for the reconciler (no scans).
* Asynchronous work goes through one SQS queue (`integration-sync`) with a dead-letter queue. A public webhook Lambda
  authenticates deliveries by provider signature and enqueues identifiers only; a processor re-reads items from the
  provider; a scheduled reconciler queues one job per active connection, spread over 15 minutes.
* GitHub Issues uses a read-only adapter over the already-synchronized GitHub store; it never calls GitHub.

## Consequences
+ New providers are an adapter plus a registry entry; the Task Manager is unchanged.
+ Provider data can never bypass task rules or verify work.
+ Webhook bursts are absorbed by the queue; provider rate limits are handled with queue backoff.
− One more queue, DLQ and three Lambdas to operate (pay-per-use; see `docs/work/costs.md`).
− Normalization loses provider-specific richness (for example checklists and attachments are not imported in v0.4).
