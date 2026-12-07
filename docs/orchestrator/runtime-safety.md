# Runtime safety: disconnected hosts, local limits and resource enforcement (v0.5.1)

The website can ask a host to stop a job, but it cannot *make* a machine it cannot reach stop anything.
**Immediate remote cancellation cannot be guaranteed when a host is disconnected, asleep or compromised.** What the
Orchestrator guarantees instead is a *local* bound: a managed job never keeps running for long without the website
being able to see and stop it, and every limit below is enforced on the machine itself.

## Disconnected-host safety

Every running job has a watchdog thread (`[watchdog] check_interval_seconds`, default 1 s) that is independent of
the network calls, so a hanging connection cannot delay it.

| Event | What the host does locally | Reported as |
| --- | --- | --- |
| No successful lease renewal for `watchdog.connectivity_timeout_seconds` (default 60) | Logs and records a warning event; the job keeps running | (event, delivered later) |
| No successful lease renewal for the **offline bound** | Stops the agent's whole process tree (SIGTERM, SIGKILL after `cancel_grace_seconds`) | `interrupted`, `side_effects_possible: true` → *Recovery Required* |
| Lease renewals keep failing until the lease would expire (`0.9 × lease_seconds`) | Same stop | same |
| `409 stale_lease` (the server already gave the attempt up) | Same stop | nothing (the server owns the outcome) |
| `401`/`403` on renewal or heartbeat (credential revoked, host disabled) | Stops every managed job, stops claiming | `interrupted` if the website still accepts the report; otherwise recorded locally as `abandoned` |
| Lease renewal answers `cancel: true` + `cancel_reason` (`budget_exhausted`, `time_limit`, `emergency_stop`, `execution_stopped`, `cancel_requested`; unknown reasons cancel too) or `cancel_requested` | Cancels (process tree) | `cancelled`, side effects possible |
| Heartbeat answers `emergency_stop: true` or lists the job in `cancel_job_ids` | Cancels every / that job | `cancelled` |
| Free disk space drops below `resources.min_free_disk_mb` | Stops the job | `interrupted` |

**Offline bound.** `limits.max_offline_seconds` from the job assignment (default 300 s, at most 3600 s) is the
longest a job may run without a successful lease renewal. The local `[watchdog] max_offline_seconds` (default 300)
can only *lower* it: the effective bound is `min(assignment, local, 3600)`. Leases are renewed every
`min(lease_seconds, offline bound) / 3` so a healthy connection never comes near it.

**Reconciliation after reconnect.** A job stopped while disconnected is persisted locally first (state
`reporting`, outcome `interrupted`, `side_effects_possible: true`) and reported as soon as the API answers again
(every poll cycle, and immediately after the first successful heartbeat). While such a report is pending the host
claims nothing new. If the server already expired the lease it answers `stale_lease` and the local record becomes
`abandoned`; either way the website shows *Recovery Required* and a person decides. **Nothing is ever retried or
re-run automatically**, and the Orchestrator never kills a process it did not start.

**If the Orchestrator itself dies** (crash, `kill -9`, power loss) the watchdog dies with it. With a systemd scope
(below) the scope carries `RuntimeMaxSec = max duration + grace + 60 s`, so systemd still stops the agent. Without
it, the agent may keep running until it exits by itself; at the next start the job is reported as `interrupted` (or
as `orphaned` and left running if its process is still alive — it is never killed or adopted automatically). This is
why a compromised or broken host cannot be stopped remotely: revoke its credential, then stop it on the machine
([emergency shutdown](emergency-shutdown.md)).

## Local job limits

| Limit | Source | Enforcement |
| --- | --- | --- |
| Maximum duration | `limits.max_duration_seconds` (bounded by local `execution.max_duration_seconds`) | local timer → `timed_out`, process tree stopped |
| Job expiry | `expires_at` of the assignment (top level or in `limits`), when present | refused if already expired; otherwise the duration is capped at the remaining time |
| Output forwarded | `limits.max_output_bytes` (bounded locally) | output beyond it is not forwarded |
| Offline execution | `limits.max_offline_seconds` (lowered locally) | watchdog, above |
| Tokens / cost | `limits.max_tokens`, `limits.max_cost_usd` | **only when the provider reports usage while running** (below); otherwise they cannot be enforced on the host. Never presented as exact or hard monetary enforcement |

### Usage path (one path, provider-parsed)

Every stdout line of the agent goes to the provider adapter's `parse_event(line)` (Claude Code, Codex, Copilot and
the simulated provider parse their JSON event streams). When the returned event carries `usage` — the cumulative
provider-reported usage of this run, e.g.
`{"input_tokens": 1200, "output_tokens": 300, "total_tokens": 1500, "cost_usd": 0.02}` — the runner passes it to
`JobRunner.report_usage(usage)`. That is the only way usage reaches the watchdog (the adapters' `usage_callback`
is not used by the runner, so nothing is counted twice).

`report_usage` (thread-safe) keeps the highest value per key. When `total_tokens` (or input + output) reaches
`max_tokens`, or `cost_usd` reaches `max_cost_usd`, the job is cancelled locally (`cancelled`, side effects
possible, summary "token/cost limit reached locally … (provider-reported)"). Once usage was reported, lease
renewals carry `usage: {provider_reported: {...}, elapsed_seconds}`; a server that does not accept the field yet
(422) is detected once and renewals continue without it. The website answers a renewal with `cancel: true` and a
`cancel_reason` (`budget_exhausted`, `time_limit`, `emergency_stop`, …) when the account/project budget is used
up; the host then stops the process tree and reports `cancelled`. Providers with a native spending cap (Claude
Code `--max-budget-usd`) additionally receive `limits.max_cost_usd` through `CommandContext.max_cost_usd`. The
completion `usage` adds `cost_kind` (the assignment's `limits.cost_enforcement`, or `provider_reported` when the
provider reported a cost).

## Resource limits

Configured in `[resources]` (see `orchestrator/config.example.toml`); the website can never raise or set them.
Every limit is reported in each heartbeat as `resource_enforcement.<limit>`:

* `enforced` – configured and applied;
* `unavailable` – configured, the OS could enforce it but the mechanism is not usable here (no systemd user manager,
  controller not delegated, `isolation = "none"`);
* `unsupported` – configured, but this operating system has no mechanism;
* `not_configured` – no local value.

`isolation` is `systemd_scope`, `rlimit` or `none`. The host detail page (Resources tab) shows both.
A limit named in `resources.required` that is not `enforced` makes the host report local execution as disabled
and refuse every job ("required resource limits cannot be enforced") — nothing is ignored silently.

| Limit | Setting | Linux / WSL 2 with systemd user manager + cgroup v2 delegation | Linux / WSL 2 without (rlimit) | macOS (development only) | Windows (native, not supported for execution) |
| --- | --- | --- | --- | --- | --- |
| `max_concurrent_jobs` | `execution.max_concurrent` | enforced (slots) | enforced | enforced | enforced |
| `max_duration` | `execution.max_duration_seconds` + job | enforced (timer; scope `RuntimeMaxSec` too) | enforced (timer) | enforced | enforced |
| `memory` | `memory_max_mb` | `MemoryMax=` (whole job tree) | `RLIMIT_AS` per process (virtual memory: runtimes that reserve large address space may fail; set generously) | unsupported | unsupported |
| `cpu` | `cpu_quota_percent` / `cpu_time_seconds` | `CPUQuota=` (needs the `cpu` controller delegated) and/or `RLIMIT_CPU` | `RLIMIT_CPU` only (CPU seconds per process, not a rate); a quota alone is `unavailable` | `RLIMIT_CPU` | unsupported |
| `process_count` | `max_processes` | `TasksMax=` (whole job tree) | `RLIMIT_NPROC` (counts **all** processes of the user, not only the job's) | `RLIMIT_NPROC` | unsupported |
| `min_disk_free` | `min_free_disk_mb` (default 256) | checked before start, while running, before claiming | same | same | same |
| `max_log_bytes` | `max_log_bytes` (default 20 MiB) | local job log truncated | same | same | same |
| `max_artifact_bytes` | `max_artifact_bytes` | `RLIMIT_FSIZE` (largest single file the agent writes) | same | same | unsupported |

`isolation = "auto"` (default) probes once whether `systemd-run --user --scope` works and which controllers are
delegated (`/sys/fs/cgroup/user.slice/user-<uid>.slice/user@<uid>.service/cgroup.controllers`); limits not covered
by the scope fall back to rlimits. `"systemd_scope"` requires the scope (no fallback: limits are reported
`unavailable` instead), `"rlimit"` never uses systemd, `"none"` applies nothing beyond the always-enforced limits.
The agent runs as `systemd-run --user --scope --unit=pml-job-<job>-<attempt> -p … -- env -u XDG_RUNTIME_DIR -u
DBUS_SESSION_BUS_ADDRESS <agent argv>`; rlimits are lowered in the forked child just before `exec`. **Nothing needs
root**, and the Orchestrator process itself is never limited.

Only the systemd scope (cgroup) mode has been designed for, not verified, on a real systemd host in this release:
the test environment has no systemd user manager. The rlimit mode and every other limit are covered by tests.

### Process-tree termination

Agents start in their own process group (and their own scope when available). On cancel, timeout, offline stop or
shutdown the Orchestrator signals SIGTERM, then SIGKILL after `cancel_grace_seconds`, to: the process group; every
descendant recorded while the job ran (scanned about once a second, so children that called `setsid` are included);
every process of the same user that still carries the job's random `PML_JOB_MARK` environment value (descendants
re-parented after their parent exited); and the systemd scope. Processes are matched by PID *and* kernel start
time, so a reused PID is never signalled. Leftover descendants are also stopped when the agent exits by itself. A
process that deliberately clears its environment and escapes between two scans is only caught by the cgroup
(systemd scope) mode — use it where available.

### Containers (optional, documentation only)

The Orchestrator does not ship a container runtime. If you want container isolation, run the whole Orchestrator in
the provided non-root image (`orchestrator/Dockerfile`, user `pml`, uid 10001) with the runtime's own limits
(`docker run --memory 8g --cpus 2 --pids-limit 512 --read-only --cap-drop ALL --security-opt no-new-privileges …`).
Inside a container there is usually no systemd user manager: the host reports `isolation = "rlimit"` and the
container runtime's limits apply to the whole Orchestrator and its agents.

## Never as root (owner decision)

The Orchestrator never executes jobs as root, simulated jobs included, and there is **no bypass of any kind**
(the former `--allow-root-simulated` option of `scripts/simulate_host.py` was removed). Demos, containers and CI
use a dedicated unprivileged user:

* containers: the image runs as `pml`;
* GitHub Actions runners are unprivileged; CI sets `PML_TESTS_REQUIRE_NON_ROOT=1`, which turns the root skip of
  job-executing tests into a failure, so coverage is never lost silently;
* root-only sandboxes: `scripts/setup_sim_user.sh` creates `pmlsim` once; `scripts/run_tests_unprivileged.sh
  <paths>` runs pytest as that user, and the Playwright helper (`frontend/e2e/simulatedHost.ts`) starts the
  simulated host as that user through `setpriv` when the test process is root. `scripts/simulate_host.py` itself
  refuses to start as root.
