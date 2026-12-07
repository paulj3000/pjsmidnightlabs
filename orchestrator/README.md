# Pjs Midnight Labs Orchestrator

A small Python service (standard library only, Python 3.11+) that runs **approved** development jobs from
Pjs Midnight Labs on your own Linux or WSL machine. It only makes outbound HTTPS requests: no inbound ports,
no SSH access, no AWS credentials on the host.

```
Dashboard → Orchestrator API ← (outbound HTTPS polling) ← Orchestrator → git worktree → AI CLI (claude / codex / …)
```

Everything is **off by default**. A job runs only when the account, the project and the host enable remote
execution on the website *and* `execution.enabled = true` in the local configuration. The website never sends
a command: a job names a fixed command template (`claude_code_print`, `codex_exec`, …) and validated parameters;
the Orchestrator builds the argv list locally from its own configuration.

## Install (virtual environment)

Recommended: `bash orchestrator/install/install.sh --api-url https://<api-host> [--mode monitoring|hybrid|managed] [--systemd]`
(user-level, no sudo, execution stays disabled; `install/uninstall.sh` removes it). See
`docs/orchestrator/installation.md`. Manual steps:

```bash
python3 -m venv ~/.local/share/pml-orchestrator/venv
~/.local/share/pml-orchestrator/venv/bin/pip install ./orchestrator          # from a checkout of this repository
# optional, for monitoring-mode status forwarding through the reporting SDK:
~/.local/share/pml-orchestrator/venv/bin/pip install ./sdk/python
export PATH="$HOME/.local/share/pml-orchestrator/venv/bin:$PATH"

pml-orchestrator init --api-url https://<your-api-host>    # creates ~/.config/pml-orchestrator/config.toml (0600)
$EDITOR ~/.config/pml-orchestrator/config.toml             # see config.example.toml for every option
pml-orchestrator validate
pml-orchestrator doctor
```

Run it as an ordinary user. The Orchestrator refuses to execute jobs as root (there is no override).

## Register

Create an enrollment token on the website (**Hosts → Add host**). Tokens are single-use and expire. Never put
a token on the command line (it would be visible in `ps` and your shell history) — the CLI refuses `--token`:

```bash
umask 077; cat > /tmp/pml-token        # paste the token, then Ctrl-D
pml-orchestrator register --token-file /tmp/pml-token && rm /tmp/pml-token
# or: pml-orchestrator register --token-stdin
```

The host credential is stored in `~/.local/share/pml-orchestrator/credentials.json` with mode 0600; the
Orchestrator refuses to load it if group or others can read it. It is never logged, never printed and never
passed to agent processes. Rotate it with `pml-orchestrator rotate-credentials` (the previous credential stays
valid for 15 minutes); `pml-orchestrator unregister --yes` revokes it and deletes the local copy.

Registration and heartbeats send host facts only: hostname, OS and version, architecture, CPU/memory/disk
capacity and utilisation, Orchestrator version, provider availability/versions, operation mode, slots, the jobs
it is running and detected conflicts. Never usernames, home paths, environment variables, file listings or IP
addresses.

## Run

```bash
pml-orchestrator start            # foreground; Ctrl-C / SIGTERM stops gracefully
pml-orchestrator start --once     # one poll cycle (waits for a claimed job), useful for testing
pml-orchestrator status | jobs | agents | logs [job_id] [-f]
pml-orchestrator stop
```

For a service, see [`systemd/README.md`](systemd/README.md) (Linux and WSL). An optional, non-root
`Dockerfile` is provided; Docker is not needed for normal use.

## Enable execution

1. Add repositories under `[repositories.<name>]` (absolute paths inside `execution.allowed_roots`, allowed
   remote URLs, base branches, a `worktree_root` outside the checkout).
2. Enable one or more providers under `[providers.*]` and restrict models/tools.
3. Choose `operation_mode = "managed"` (or `"hybrid"` with `[agents.<agent_profile_id>]` entries).
4. Set `execution.enabled = true`, run `pml-orchestrator validate` and `pml-orchestrator doctor`.
5. On the website: enable remote execution (account), the project's execution policy and allowed repositories,
   and the host's execution switch.

Before relying on it, preview any job: save its assignment JSON and run
`pml-orchestrator dry-run job.json` — it prints the exact argv, environment variable names, worktree plan and
prompt delivery without executing anything or changing git state.

### What happens for a job

1. **Claim** (`POST /jobs/claim`) — only when execution is enabled locally, a slot is free, no emergency stop is
   active and the mode allows claiming. The job is recorded in the local SQLite state before anything runs.
2. **Local checks** — known provider/template, `prompt_hash` equals the SHA-256 of the prompt, parameters valid
   for the provider and allowed by the local configuration, agent registered (hybrid), repository/remote/base
   branch allowed. Any failure → `failed` with `side_effects_possible: false`, nothing executed.
3. **Worktree** — `git fetch`, then `git worktree add -b <branch> <worktree_root>/<job>-<attempt> <remote>/<base>`.
   A branch already checked out elsewhere or used by another active job is refused. The owner's checkout is
   never modified.
4. **Agent** — started with `shell=False`, its own process group, `cwd` = the worktree, a minimal environment
   (PATH, HOME, LANG + names allowed by both the job and `execution.env_allowlist`, minus the deny list), the
   prompt on stdin or in a 0600 temporary file outside the worktree. Output is redacted, size-limited and
   streamed as events with a monotonic sequence number. The lease is renewed every `lease_seconds / 3`.
5. **Completion** — outcome (`completed`, `failed`, `timed_out`, `cancelled`, `interrupted`), exit code, summary
   and usage when the provider reports them, commits on the branch, worktree head/dirty state. The completion
   is persisted first and retried until acknowledged (`complete` is idempotent per attempt).

Cancellation from the website (including `cancel: true` on lease renewal), an account emergency stop, the
duration limit and service shutdown stop the agent's whole process tree with SIGTERM, then SIGKILL after
`cancel_grace_seconds`. After `409 stale_lease` the agent is stopped and nothing more is reported for that attempt.

**Disconnected hosts.** A watchdog thread per job stops the agent locally when it ran `max_offline_seconds`
(assignment `limits.max_offline_seconds`, default 300 s; `[watchdog] max_offline_seconds` can only lower it)
without a successful lease renewal, when the lease could not be renewed before expiry, or when the website rejects
the host credential. Such jobs are recorded locally and reported `interrupted` with `side_effects_possible` as
soon as the website answers again (no new claims meanwhile); they are never retried. Immediate remote
cancellation cannot be guaranteed while a host is unreachable. Details: `docs/orchestrator/runtime-safety.md`. After a crash or reboot,
jobs that were running are reported as `interrupted` with `side_effects_possible: true` (the website marks them
*Recovery Required*); they are never restarted automatically. `pml-orchestrator recover` lists them.

## Providers

| Provider | Command | Notes |
| --- | --- | --- |
| `claude_code` | `claude -p --output-format stream-json --verbose [--max-turns N] [--model M] [--allowedTools …] [--permission-mode acceptEdits]` | prompt on stdin. `--permission-mode acceptEdits` only if `permission_mode = "acceptEdits"` is set locally. `--dangerously-skip-permissions` / `bypassPermissions` are never used. Authentication status is reported as unknown. |
| `codex` | `codex exec - --json --sandbox workspace-write -C <worktree> [--model M]` | prompt on stdin. `danger-full-access` and the approvals/sandbox bypass flag are never used. |
| `copilot_cli` | your local `argv` template | **unverified** — disabled unless `acknowledged_unverified = true` and an explicit template are configured. |
| `custom` | `[custom_adapters.<name>] argv` | fixed local commands only; placeholders `{prompt_file}`, `{worktree}`, `{model}`; selected per agent profile in `[agents]`. |
| `simulated` | built-in | deterministic, no AI and no credentials; for tests and demonstrations. |

Any argv containing a known permission-bypass option is refused, including locally configured templates.

## Existing agents (migration)

`operation_mode = "monitoring"` (the default) never claims jobs: existing tmux sessions and manually started
`claude`/`codex` processes keep running and are reported as conflicts (read-only `tmux list-sessions` / `ps`).
With `[monitoring] forward_status = true` and a reporting API key (file, mode 0600), their presence is also
forwarded as agent heartbeats through the reporting SDK. `hybrid` keeps them running and only executes jobs for
agent profiles registered locally; `managed` executes all eligible jobs. The Orchestrator never stops, attaches
to or modifies processes it did not start. No compatibility with a specific pre-existing orchestrator
implementation is claimed: this package *is* the adapter, and the contract it implements is the host API in
`docs/orchestrator/api-contract.md` §A.

## Worktree cleanup

`pml-orchestrator worktrees` lists worktrees the Orchestrator created. `pml-orchestrator worktrees cleanup <path>
[--dry-run] [--confirm-unmerged]` removes one with `git worktree remove` (never `--force`) only if it was created
by the Orchestrator, is clean, is not in use, and its branch is merged (or you confirm). Branches are never
deleted, nothing is reset, cleaned or force-pushed, and worktrees you created yourself are never touched.

## Security limitations

* **AI coding agents are powerful local programs.** Inside its worktree an agent can read files, run tools its
  provider allows, and reach the network. The Orchestrator constrains *what it starts* (fixed templates,
  validated parameters, no bypass flags, minimal environment, isolated worktree, time and output limits) but it
  is not a sandbox. Files readable by the Orchestrator user are readable by the agent. Use a dedicated
  unprivileged user (and optionally the container image) for stronger isolation.
* Provider CLIs keep their own credentials (e.g. in `~/.claude`, `~/.codex`); they are available to the agent by
  design. Prefer provider accounts with spending limits.
* Prompts include task and external text (issues, cards, QA evidence). They are untrusted data; the website
  labels them as such, but a model may still follow instructions embedded in them. Review prompts before
  approval and keep the provider's own permission prompts/tool allowlists strict.
* Redaction of output and logs recognises common token formats (bearer tokens, Midnight Labs keys, AWS keys,
  GitHub tokens, private keys, Authorization headers, `password=`-style assignments); it cannot recognise every
  secret.
* Exactly-once execution cannot be guaranteed across a network. Fencing tokens and leases prevent two hosts
  from running the same attempt; anything uncertain becomes *Recovery Required* for a person to reconcile.
* Resource limits (`[resources]`) are enforced per job through a systemd **user** scope (cgroup v2: `MemoryMax`,
  `CPUQuota`, `TasksMax`, `RuntimeMaxSec`) when available, otherwise rlimits in the child (`RLIMIT_AS`,
  `RLIMIT_NPROC` — per user, `RLIMIT_CPU`, `RLIMIT_FSIZE`); never with root. Each limit's status (`enforced`,
  `unavailable`, `unsupported`, `not_configured`) is reported to the website; list limits in
  `resources.required` to refuse execution when they cannot be enforced.
* Never as root, with no bypass (simulated jobs included). In a root-only sandbox or container create an
  unprivileged user (`scripts/setup_sim_user.sh`).

## Development

```bash
cd <repository root>
python -m pytest -q -p no:cacheprovider orchestrator/tests
ruff check orchestrator && ruff format --check orchestrator
```

Tests use an in-process fake of the host API (`tests/fake_api.py`), temporary git repositories and the
simulated provider: no network, no real hosts and no AI credentials. Tests that execute agent processes are
skipped as root (the Orchestrator refuses root, with no bypass) and fail instead when
`PML_TESTS_REQUIRE_NON_ROOT=1` (CI). In a root-only sandbox: `scripts/setup_sim_user.sh` once, then
`scripts/run_tests_unprivileged.sh orchestrator/tests backend/tests/test_orchestrator_e2e.py`.
