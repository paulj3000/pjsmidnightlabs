# Migrating to v0.5

## From v0.4 (platform upgrade)

v0.5 is **additive** and everything it adds is **off by default**:

* No existing route, response field, item or index changes meaning. v0.1–v0.4 reports, API keys, monitoring agents,
  GitHub, QA, tasks, requirements, milestones and integrations keep working unchanged.
* New data is stored as new items in the existing `pml-platform` table (`ACCT#<a>#ORCH`, `ACCT#<a>#JOBS`,
  `ACCT#<a>#JOBLOG#<job>`, `ACCT#<a>#NTF` and a few global lookups) with new sparse `gsi1` uses; there is no new
  table, key schema or index. See [database](../architecture/database.md).
* New infrastructure: the Orchestrator API Lambda and routes, two every-minute maintenance functions and their alarms
  ([costs](costs.md)). Deploying it enables nothing: remote execution, automatic dispatch, project execution and host
  execution are all `false`, no host exists, no rule exists.
* `GET /v1/notifications` now also returns stored notifications (with `unread` flags); the v0.3 computed warnings and
  `POST /v1/notifications/{id}/dismiss` are unchanged. Clients that ignore unknown fields need no change.
* Task completion rules are unchanged: jobs never verify or complete tasks.
* Navigation gains **Infrastructure** and **Orchestrator**; **Agents** gains agent and execution profiles. Existing
  monitoring agents are not converted into execution agents.

After deploying, nothing needs to be migrated. To start using remote execution, follow [installation](installation.md).

### Rollback

Because v0.5 only adds items and routes, rolling the application back to v0.4 leaves v0.5 items unused in the table
(they carry TTLs where they are transient: heartbeat samples 7 days, job logs `log_retention_days`, rule executions and
notifications 90 days, replay guards 1 day). Before rolling back, use **Emergency stop** and stop Orchestrators on hosts
so no job is left leased; leases cannot be evaluated once the maintenance functions are removed.

## From an existing Python / tmux / systemd orchestrator

Midnight Labs does not contain or modify any pre-existing orchestrator implementation, and **no compatibility with a
specific one is claimed**. The `pml-orchestrator` package is the adapter, and the host API in
[api-contract.md §A](api-contract.md) is the migration contract. The older reporting-only integration
([integration guide](integration-guide.md)) keeps working in parallel.

The Orchestrator supports three operation modes:

| Mode | Existing agents | Midnight Labs jobs |
| --- | --- | --- |
| `monitoring` (default) | Keep running independently; detected (read-only `tmux list-sessions`, `ps`) and reported as conflicts | Never claimed; remote dispatch effectively disabled for this host |
| `hybrid` | Keep running | Claimed only for agent profiles listed under `[agents.<agent_profile_id>]` |
| `managed` | Keep running (still never touched) | All eligible jobs claimed through the provider adapters |

The Orchestrator never stops, attaches to, signals or modifies tmux sessions, `claude`/`codex` processes, worktrees or
branches it did not create.

### Suggested path

1. **Monitor** — install alongside the existing setup in `monitoring` mode. Optionally forward the presence of
   existing sessions as agent heartbeats through the reporting SDK (`[monitoring] forward_status = true`, a reporting
   API key in a 0600 file). Check host facts, heartbeats and the conflicts list. With SDK 2.1 or later each
   forwarded heartbeat also carries a structured report context (this host's id, and the provider for a detected
   `claude`/`codex`/`copilot` process); with SDK 2.0 the heartbeats are sent exactly as before. The ids are labels on
   the dashboard only and grant nothing.
2. **Hybrid** — create one agent profile for new work, list it under `[agents]`, add a repository entry with its own
   `worktree_root` (separate from directories your existing agents use), enable execution locally and on the website
   for one project, run a job with the **simulated** provider, then with a real provider.
3. **Managed** — when you are confident, switch to `managed`. Keep existing systemd units/tmux scripts as they are or
   retire them yourself.

### Mapping

| Existing orchestrator concept | v0.5 equivalent |
| --- | --- |
| Agent process launched by a script | Agent profile + execution profile + local provider config |
| Hard-coded command line | Fixed command template, argv built locally |
| Task file / queue | Execution job created from a task, approved, dispatched, claimed |
| Shared checkout per agent | One new worktree per job attempt |
| Status JSON in S3 / reports | Job events, lease status, completion report; reporting API still available |
| Restart loop | systemd `Restart=on-failure`; interrupted jobs become Recovery Required, never re-run |
