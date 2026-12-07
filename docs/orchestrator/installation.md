# Installing and registering the Orchestrator

The Orchestrator (`orchestrator/` in this repository, package `pjsmidnightlabs-orchestrator`, command
`pml-orchestrator`) is a standard-library Python service for Python 3.11 or newer. It runs as an ordinary user,
makes outbound HTTPS requests only and stores its state in SQLite under your XDG directories. Docker is optional.

Supported in v0.5: Linux (Ubuntu, Debian, Linux Mint, Amazon Linux and similar), Windows through WSL 2, and Linux
EC2 instances. Native Windows and macOS are not supported yet (the host facts already allow `windows` and `macos`).

> Nothing below has been run against a deployed Midnight Labs environment for this release. The commands are those of
> the implemented CLI and are exercised by the package's automated tests against a fake API.

## 1. Install

### Option A — virtual environment (recommended)

```bash
git clone https://github.com/<owner>/<this-repository>.git ~/src/pjsmidnightlabs   # or copy the orchestrator/ folder
python3 -m venv ~/.local/share/pml-orchestrator/venv
~/.local/share/pml-orchestrator/venv/bin/pip install ~/src/pjsmidnightlabs/orchestrator
# optional: monitoring-mode status forwarding through the reporting SDK
~/.local/share/pml-orchestrator/venv/bin/pip install ~/src/pjsmidnightlabs/sdk/python
export PATH="$HOME/.local/share/pml-orchestrator/venv/bin:$PATH"   # add to ~/.profile
pml-orchestrator --version
```

### Option B — pipx

```bash
pipx install ~/src/pjsmidnightlabs/orchestrator
pml-orchestrator --version
```

### Option C — container (optional)

`orchestrator/Dockerfile` builds a non-root image with the Orchestrator and Git only. Install the AI CLIs you enable
in a derived image and mount the configuration read-only, the data and state directories, and your repositories (see
the comment at the top of the Dockerfile).

## 2. Create the local configuration

```bash
pml-orchestrator init --api-url https://<your-api-host>     # writes ~/.config/pml-orchestrator/config.toml (0600)
pml-orchestrator validate
```

The new file is in **monitoring** mode with `execution.enabled = false`: it reports host facts and heartbeats and
never claims a job. Every option is documented in `orchestrator/config.example.toml`; unknown keys are errors.

## 3. Create an enrollment token

In the dashboard: **Infrastructure → Add host** (`/infrastructure/enroll`). Optionally name the token, choose its
lifetime (default 1 hour, 5 minutes to 24 hours) and the projects the host may serve. The token (`pmle_…`) is shown
**once** together with the command to run. Tokens are single-use; unused tokens can be revoked under *Active tokens*.

## 4. Register with the token (stdin, never the command line)

The CLI refuses `--token`: a token on the command line would be visible in `ps` and in your shell history.

```bash
pml-orchestrator register --token-stdin
# paste the token, press Enter, then Ctrl-D
```

or from a private file:

```bash
umask 077
cat > ~/.pml-token          # paste the token, then Ctrl-D
pml-orchestrator register --token-file ~/.pml-token && rm ~/.pml-token
```

Registration sends host facts only (hostname, OS and version, architecture, CPU/memory/disk capacity, Orchestrator
version, provider availability and versions, operation mode, slots). The response contains the host credential
(`pmlh_…`), stored in `~/.local/share/pml-orchestrator/credentials.json` with mode 0600. The Orchestrator refuses to
load it if group or others can read it, and never prints, logs or passes it to agents.

The host now appears under **Infrastructure** with status *unknown* until its first heartbeat, and with
**execution disabled**.

## 5. Start it

```bash
pml-orchestrator doctor        # configuration, credential, API reachability, providers, git, systemd
pml-orchestrator start         # foreground; Ctrl-C stops gracefully
```

For a service see [Linux and systemd](linux-systemd.md) or [Windows (WSL)](windows-wsl.md).

## 6. Enable execution (only when you want jobs to run here)

Execution needs **both** the local configuration and the website. Locally:

```toml
operation_mode = "managed"            # or "hybrid" with [agents.<agent_profile_id>] entries

[execution]
enabled = true
max_concurrent = 1
allowed_roots = ["/home/me/src", "/home/me/pml-worktrees"]
env_allowlist = ["GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"]

[repositories.my-app]
path = "/home/me/src/my-app"
worktree_root = "/home/me/pml-worktrees/my-app"     # inside allowed_roots, not inside path
allowed_remotes = ["git@github.com:me/my-app.git"]
base_branches = ["main"]
repository = "me/my-app"

[providers.simulated]
enabled = true                         # start with the simulated provider
```

Rules enforced by `pml-orchestrator validate`:

* `allowed_roots` are absolute; `~`, `.`, `..` and relative paths are rejected; symlinks are resolved.
* Every repository `path` and `worktree_root` is inside an allowed root; the worktree root is not inside the checkout.
* Each repository lists at least one allowed remote; `base_branches` default to `main`.
* `execution.enabled = true` in managed/hybrid mode needs at least one repository.
* Environment allowlist entries on the deny list (AWS keys, `PML_HOST_CREDENTIAL`) are errors.

Then on the website (each step asks for the confirmation text `ENABLE REMOTE EXECUTION` and is audited):

1. **Infrastructure → Execution settings**: enable remote execution for the account.
2. Project execution policy: enable execution, add `allowed_repositories` (`me/my-app`) and `allowed_providers`.
3. **Host detail → Configuration**: enable execution for this host.

Restart the Orchestrator (or wait for the next heartbeat) and check the host shows local execution enabled.

## 7. Preview before the first real job

Save a job assignment as JSON (see [samples](samples.md)) and run:

```bash
pml-orchestrator dry-run job.json
```

It prints the exact argv, environment variable names, worktree plan and prompt delivery without executing anything or
changing Git state.

## Everyday commands

| Command | Purpose |
| --- | --- |
| `pml-orchestrator status` | Local state, mode, execution switch, running jobs |
| `pml-orchestrator agents` | Locally registered agents and provider availability |
| `pml-orchestrator jobs [--limit N]` | Local job records |
| `pml-orchestrator logs [job_id] [-f]` | Service log or one job's log |
| `pml-orchestrator stop` | Stop a running service (SIGTERM via the pid file) |
| `pml-orchestrator rotate-credentials` | New host credential; the old one stays valid for 15 minutes |
| `pml-orchestrator recover [--report]` | List jobs interrupted by a restart (never restarts them) |
| `pml-orchestrator worktrees [list\|cleanup <path> --dry-run]` | Worktrees created by the Orchestrator ([policy](worktrees.md)) |
| `pml-orchestrator unregister --yes` | Deregister the host and delete the local credential |

## Uninstall

```bash
pml-orchestrator unregister --yes          # revokes the credential on the server
systemctl --user disable --now pml-orchestrator 2>/dev/null
rm -rf ~/.local/share/pml-orchestrator ~/.local/state/pml-orchestrator ~/.config/pml-orchestrator
```

Worktrees and branches created for jobs are **not** removed by uninstalling; review and remove them yourself.
