# Emergency shutdown

From the narrowest to the widest action. All dashboard actions are audited. None of them deletes data, discards
uncommitted work or touches existing agent sessions the Orchestrator did not start.

> **Remote cancellation is not immediate for a host that cannot be reached.** Every website action below takes effect
> on a host only when it next talks to the API. A disconnected, sleeping or compromised host cannot be stopped
> remotely. The local bound is the offline limit: a managed job is stopped *on the host* after
> `max_offline_seconds` (default 300 s, lowered by the local `[watchdog]`) without a successful lease renewal, and
> reported `interrupted` → *Recovery Required* when the host reconnects. For a compromised host, revoke its
> credential **and** stop it on the machine. See [runtime safety](runtime-safety.md).

| Scope | Action | Where |
| --- | --- | --- |
| One job | Cancel | Job detail → **Cancel** (`POST /v1/jobs/{jobId}/cancel`) |
| One agent | Disable the agent profile | Agents → Agent profiles → profile → *Enabled* off (`PATCH /v1/agent-profiles/{id}`) |
| One project | Kill switch | Project execution policy → **Kill switch** on (`PUT /v1/projects/{projectId}/execution-policy {kill_switch: true}`) |
| One host | Disable / maintenance / execution off | Host detail → Configuration (`PATCH /v1/hosts/{hostId}`) |
| One host, credential suspected | Revoke credentials | Host detail → Security → **Revoke credentials** |
| One host, remove | Deregister | Host detail → Security → **Deregister** |
| Whole account | Emergency stop | Infrastructure → Execution settings → **Emergency stop** (`POST /v1/execution/emergency-stop`) |
| Whole account, permanently off | Remote execution off | Execution settings (`PUT /v1/execution/settings {remote_execution_enabled: false}`) |
| On the machine | Stop the service | `pml-orchestrator stop`, `systemctl --user stop pml-orchestrator` |
| On the machine, permanently | Local switch off | `config.toml`: `execution.enabled = false` or `operation_mode = "monitoring"`, restart |
| Automation | Rules off | Orchestrator → Rules → deactivate, or set mode to *recommend* |
| Automation | Automatic dispatch off | Execution settings and project policy (`automatic_dispatch_enabled: false`) |
| External sync | Disable writes / auto-sync / disconnect | Integrations (v0.4) |

## What happens to running jobs

| Action | Queued jobs | Leased jobs |
| --- | --- | --- |
| Cancel job | → `cancelled` | → `cancelling`; host stops the agent (SIGTERM, then SIGKILL after `cancel_grace_seconds`) and reports `cancelled` |
| Disable agent profile | Not claimable (claim re-checks) | Continue; cancel them if needed |
| Project kill switch / project execution off | Not claimable | Kill switch: cancel requested on every leased job of the project immediately; either way, the next lease renewal moves them to `cancelling` |
| Host disabled or host execution off | Not claimable by that host | Moved to `cancelling` at their next lease renewal (≤ `lease_seconds / 3`); the host stops the agent and completes them. A disabled host may still heartbeat, renew and report so it can finish this cleanly |
| Host maintenance | Not claimable by that host | Continue until finished; cancel them if needed |
| Revoke credentials | Stay queued for the host (re-dispatch elsewhere or cancel) | The host can no longer renew or report: leases expire → `queued` if not started, `recovery_required` if running. A connected host gets `401` at its next renewal or heartbeat and stops every managed job (v0.5.1). An unreachable host stops them only at its local offline bound; a compromised host may ignore all of this — stop it on the machine |
| Deregister | Cancelled | Cancel requested, credentials revoked, host disabled; same caveat as revocation if the host cannot be reached |
| Emergency stop | Held (no claims while active) | Cancel requested on every leased job of the account; every heartbeat returns `emergency_stop: true` and the Orchestrator cancels all its runners. Hosts that are offline stop at their local offline bound |
| (automatic) Host loses its connection | Not claimed | Stopped locally after `max_offline_seconds` without a lease renewal (process tree, SIGTERM → SIGKILL); reported `interrupted` with side effects when the host reconnects → `recovery_required`; never retried |
| Account remote execution off | Not claimable | Moved to `cancelling` at their next lease renewal |
| `pml-orchestrator stop` / `systemctl stop` | Not claimed by this host | Agents get SIGTERM then SIGKILL; reported as interrupted → `recovery_required` if they had started |
| Local `execution.enabled = false` (after restart) | Host reports local execution off; not eligible | Same as stop for jobs running at the restart |

Emergency stop is cleared with `POST /v1/execution/emergency-stop/clear` with a reason and the confirmation
`ENABLE REMOTE EXECUTION`. Clearing does not resume cancelled jobs; held queued jobs become claimable again.

## Procedures

### Disable remote execution now

1. **Emergency stop** with a reason (seconds).
2. Watch **Orchestrator → Running** drain to *cancelled*; jobs on unreachable hosts end as *Recovery Required* when
   their leases expire (≤ `lease_seconds` + 1 minute).
3. For a host you cannot reach over the platform, stop the service on the machine.

### Suspected host compromise

1. Host detail → **Revoke credentials** (immediate), then **Deregister**.
2. On the machine (if accessible): `systemctl --user stop pml-orchestrator`; kill remaining agent processes
   (`pkill -u <user> -f 'claude|codex'` after checking what matches); disconnect it from the network if needed.
3. Rotate provider credentials and Git deploy keys used on that host.
4. Review the host audit trail, recent jobs, branches and pull requests created from it.
5. Re-enroll only after rebuilding the machine, with a new enrollment token.

### Stolen enrollment token

Revoke it under Infrastructure → Add host → *Active tokens* if unused. If it was used, a new host appears in the list:
deregister it. New hosts start with execution disabled.

### Disable workflow automation

Deactivate rules or switch them to `recommend`; dismiss pending recommendations. Rules never dispatch or approve jobs.

### Disable external synchronization

Integrations → connection → turn off writes and auto-sync, or disconnect (v0.4; never deletes external data).
