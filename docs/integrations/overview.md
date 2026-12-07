# Integrations overview — the Universal Integration Engine

v0.4 connects the native [Task Manager](../work/task-manager.md) to external project-management tools through one
provider-neutral engine. The initial providers are **Trello** and **GitHub Issues**. The Task Manager never depends on
them: every task feature works without any integration, and an integration can be disconnected at any time without
losing tasks.

| Guide | Contents |
| --- | --- |
| [Trello](trello.md) | Setup (API key, token, application secret), webhooks, rate limits, what is imported, write capabilities, disconnect |
| [GitHub Issues](github-issues.md) | Linking and importing issues with the existing read-only GitHub App, issue drafts |
| [Synchronization policies](synchronization-policies.md) | Field ownership, status policies, conflicts, loop prevention, retries |

Design decisions: [ADR-0020](../architecture/adr/0020-universal-integration-engine.md) (engine and adapters),
[ADR-0021](../architecture/adr/0021-integration-credentials-secrets-manager.md) (credentials),
[ADR-0022](../architecture/adr/0022-field-ownership-no-last-write-wins.md) (field ownership).

## Architecture

```
            dashboard routes (Cognito)                  public webhook (signature)
   connections · bindings · conflicts · actions      HEAD|POST /v1/integrations/trello/webhooks/{id}
                    │                                            │ identifiers only
                    ▼                                            ▼
            integrations.store ───────────────►  integration-sync queue (SQS + DLQ)
                    │                                            │
                    │                         processor: initial · incremental · webhook · manual · reconcile
                    ▼                                            ▼
            providers.registry ──► TrelloAdapter / GitHubIssuesAdapter   (the only provider-specific code)
                    │
            integrations.sync ──► integrations.taskbridge ──► work.tasks (validation, history, policy)
```

* **Adapters** implement one interface (`backend/integrations/providers/base.py`): verify credentials, discover
  capabilities, list and describe containers (boards or repositories), list and get items (cards or issues), create
  and update items, add comments, register and delete webhooks. Items are normalized to task-shaped records
  (`ExternalItem`: title, description, status key, label keys, member keys, due date, comments, custom fields,
  change marker).
* **The registry** is the only place that maps a provider name to its adapter. Adding Jira, Linear, Asana or Azure
  DevOps later means one adapter and one registry entry; no change to the Task Manager. Those providers are not
  implemented in v0.4.
* **The task bridge** is the engine's only way into the Task Manager. Every change goes through the same task
  validation, optimistic concurrency, history, activity and workflow rules as a user edit, with the actor type
  `sync` (or `github`), so a synchronization can never verify or complete a task.

## Standard operations

| Operation | How |
| --- | --- |
| Connection management | `GET /v1/integrations`, `GET|PATCH /v1/integrations/{connectionId}` |
| Authentication | `POST /v1/integrations/trello` with key, token and optional application secret; verified with the provider before anything is stored |
| Credential rotation | `POST /v1/integrations/{connectionId}/credentials`; verified first; must be the same external account |
| Capability discovery | On connect and rotation; stored as `capabilities` (`read`, `webhooks`, `create_item`, `update_item`, `move_item`, `comment`) |
| Board / project discovery | `GET …/containers` (boards), `GET …/containers/{containerId}` (lists, labels, members, custom fields) |
| External task mapping | Bindings: `POST|GET|PATCH|DELETE …/bindings[/{bindingId}]` map one board to one project with list/label maps and field ownership |
| Initial synchronization | Queued automatically when a binding is created |
| Incremental synchronization | Items changed since the binding's last provider change marker |
| Webhook processing | Public receiver → queue → processor re-reads the item from the provider |
| Conflict resolution | `GET /v1/integrations/conflicts`, `POST …/conflicts/{conflictId}/resolve` |
| Retry processing | Queue visibility and exponential backoff for rate limits; dead-letter queue for invalid messages |
| Synchronization status | `GET …/sync-runs` (type, status, counts, errors); per-task `external_refs[].sync_status` |
| Disconnect and revoke | `POST …/disconnect`; a provider 401 marks the connection `revoked` |

## Connections and capabilities

A **connection** (`int_…`) is one set of provider credentials in one account. It records the external identity
(Trello member id and username), the discovered capabilities, and the user's write settings. It never contains a
credential.

| Field | Meaning |
| --- | --- |
| `status` | `active`, `error`, `revoked` (provider rejected the credentials; sync stopped), `disconnected` |
| `capabilities` | What the stored credentials can do, discovered from the provider |
| `write_enabled` | Master switch for external writes; **false by default** |
| `write_permissions` | Write capabilities the user granted (a subset of `capabilities`) |
| `auto_sync` | Include the connection in scheduled reconciliation |
| `webhooks_enabled` | Webhooks can be used (an application secret was given and the deployment has a webhook URL) |
| `token_expires_at`, `last_sync_at`, `last_error` | Status information |

Changing `write_enabled`, `write_permissions` or `auto_sync` is audited. Granting a permission the credentials do not
have is refused.

## Bindings and field ownership

A **binding** (`bnd_…`) connects one external container (a Trello board) to one Midnight Labs project, with:

* `list_status_map`: Trello list → task status (verified, completed and archived cannot be mapped);
* `label_priority_map`, `label_type_map`: Trello label → priority / task type;
* `field_ownership`: for `title`, `description`, `status`, `due_date`, `labels`, `assignees`, who owns the field:
  `external`, `midnight_labs`, `shared` or `none`;
* `status_sync_policy`: `none` (default), `import_only` or `export_verified_only`;
* `allowed_move_lists` and `completion_lists` for authorized card moves;
* `import_comments`, `import_members`.

Midnight Labs always owns execution history, QA evidence, verification and dependencies; they are never imported.
See [synchronization policies](synchronization-policies.md).

## Conflicts

A **conflict** (`cfl_…`) is opened only for a `shared` field that changed on both sides since the last synchronized
value. Nothing is overwritten until a user chooses `keep_midnight_labs`, `keep_external` or `dismiss` in
**Integrations → Conflicts**. Every resolution is audited. There is no last-write-wins.

## Loop prevention, duplicates and ordering

* **Loops**: every write we make (import into a task, export to a card) records the resulting value hashes as the new
  synchronization `base`. When the provider echoes our own write back (webhook or next poll), it compares equal and is
  ignored.
* **Duplicates**: each webhook event id is claimed once (`WHEVT#…`, kept 7 days); repeats are dropped. Imports claim
  the external item before creating a task, so concurrent imports of the same card create one task.
* **Out of order**: webhook payloads are never trusted for data. The processor re-reads the current item from the
  provider and skips anything older than the stored change marker.

## External writes

Disabled by default. A write action (`POST /v1/projects/{projectId}/tasks/{taskId}/external-actions` or the defect
equivalent) runs only when **all** of these hold, otherwise `403 external_write_disabled`:

1. the connection is active and `write_enabled` is true;
2. the action's capability is in `write_permissions`;
3. the provider discovered that capability for the stored credentials.

Actions: `create_card`, `update_card` (exports only fields owned by Midnight Labs), `move_card` (only to
`allowed_move_lists`; a completion list also needs a verified/completed task and `export_verified_only`), `comment`,
`link_pull_request` and `qa_comment`. **There is no delete, archive or close action**, and the engine never removes
external items on its own.

## Security summary

* Credentials live only in AWS Secrets Manager, one secret per connection, never in DynamoDB, SQS, S3, logs or API
  responses.
* The webhook receiver is public but authenticated by the provider signature, and queues identifiers only.
* External text is untrusted data: stored and rendered as plain text, never executed or treated as instructions.
* Every connection, binding, conflict and synchronized item is in the account's own partition; other accounts get 404.

More in [docs/work/security.md](../work/security.md) and [docs/security/security.md](../security/security.md).
