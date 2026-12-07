# Linux service with systemd

The Orchestrator runs as a systemd **user** service: no root, no inbound ports. The unit file is
`orchestrator/systemd/pml-orchestrator.service`; log rotation for per-job logs is in `orchestrator/logrotate/`.

## Install the unit

```bash
mkdir -p ~/.config/systemd/user
cp ~/src/pjsmidnightlabs/orchestrator/systemd/pml-orchestrator.service ~/.config/systemd/user/
$EDITOR ~/.config/systemd/user/pml-orchestrator.service     # ExecStart path and ReadWritePaths
systemctl --user daemon-reload
systemctl --user enable --now pml-orchestrator               # starts now and at login
loginctl enable-linger "$USER"                               # optional: start at boot without a login session
```

Automatic start happens only because you ran `enable`; nothing is enabled by installing the package.

## What the unit does

| Setting | Effect |
| --- | --- |
| `ExecStart=%h/.local/share/pml-orchestrator/venv/bin/pml-orchestrator start --quiet` | Foreground service, logs to its own file |
| `Restart=on-failure`, `RestartSec=15` | Restart after a crash; jobs that were running are reported as interrupted with possible side effects and become *Recovery Required* — they are not restarted |
| `KillSignal=SIGTERM`, `KillMode=mixed`, `TimeoutStopSec=90` | Graceful stop: no new claims, agents get SIGTERM then SIGKILL after `cancel_grace_seconds` |
| `UMask=0077`, `NoNewPrivileges=true`, `PrivateTmp=true` | Private files, no privilege gain |
| `ProtectSystem=strict` + `ReadWritePaths=` | File system read-only except the listed paths |

Add to `ReadWritePaths` every configured repository path (Git writes worktree metadata into `<repo>/.git/worktrees`),
every `worktree_root`, and the directories your AI CLIs write to (for example `~/.claude`, `~/.codex`, `~/.cache`).
Some sandboxing options in user units need a recent systemd and unprivileged user namespaces; remove an option if your
systemd refuses to start the unit.

### Optional resource limits

The Orchestrator enforces duration and output limits only. For CPU and memory, add a drop-in:

```bash
systemctl --user edit pml-orchestrator
```

```ini
[Service]
MemoryMax=8G
CPUQuota=200%
TasksMax=512
```

## Operate

```bash
systemctl --user status pml-orchestrator
journalctl --user -u pml-orchestrator -f       # service output
pml-orchestrator logs -f                       # structured service log
pml-orchestrator logs <job_id>                 # one job
systemctl --user restart pml-orchestrator      # after editing config.toml
systemctl --user stop pml-orchestrator         # see emergency-shutdown.md for what happens to running jobs
```

## Logs and rotation

The service log (`~/.local/state/pml-orchestrator/logs/orchestrator.log`) rotates itself (`[logging] max_bytes`,
`backup_count`). Per-job logs under `logs/jobs/` can be rotated with `orchestrator/logrotate/pml-orchestrator`,
run as your user (replace `/home/me`, logrotate does not expand `~`):

```bash
logrotate --state ~/.local/state/pml-orchestrator/logrotate.state ~/.config/pml-orchestrator/logrotate.conf
```

## Dedicated user (stronger isolation)

Running agents under a dedicated account keeps your personal files, SSH keys and browser data out of their reach:

```bash
sudo useradd --create-home --shell /bin/bash pml-agent
sudo -iu pml-agent      # install the Orchestrator and the AI CLIs as this user, log in to the providers here
sudo loginctl enable-linger pml-agent
```

Give that user its own clones of the repositories and deploy keys limited to them.
