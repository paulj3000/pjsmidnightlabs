# Running the Orchestrator with systemd (Linux and WSL)

The Orchestrator runs as a **user** service: no root privileges, no inbound ports.

```bash
mkdir -p ~/.config/systemd/user
cp pml-orchestrator.service ~/.config/systemd/user/
# edit ExecStart (path of your virtual environment) and ReadWritePaths (repositories, worktree roots)
systemctl --user daemon-reload
systemctl --user enable --now pml-orchestrator     # automatic start only once you enable it
loginctl enable-linger "$USER"                      # optional: start at boot without an open session
journalctl --user -u pml-orchestrator -f            # service output; structured logs: pml-orchestrator logs -f
```

* `Restart=on-failure` restarts the service after a crash. On start it recovers its local job state: jobs
  that were running are reported as *interrupted* with `side_effects_possible`, so the website marks them
  *Recovery Required*. Nothing is restarted automatically.
* `systemctl --user stop pml-orchestrator` sends SIGTERM: no new jobs are claimed, running agents get SIGTERM
  (SIGKILL after `cancel_grace_seconds`) and are reported as interrupted.
* Per-job limits from `[resources]` run each agent in its own transient user scope (`pml-job-<job>-<attempt>`,
  `systemctl --user list-units 'pml-job-*'`) with `MemoryMax`/`CPUQuota`/`TasksMax`/`RuntimeMaxSec` when the
  user manager has the cgroup v2 controllers delegated; otherwise rlimits apply. Scopes are separate from this
  service: `RuntimeMaxSec` bounds them even if the Orchestrator is killed. See
  `docs/orchestrator/runtime-safety.md`.
* `ProtectSystem=strict` makes the file system read-only except `ReadWritePaths`. Add every configured
  repository path (git writes worktree metadata into `<repo>/.git/worktrees`), every `worktree_root`, and the
  directories your AI CLIs write to. Some sandboxing options in user units need a recent systemd and
  unprivileged user namespaces; remove an option if your systemd refuses to start the unit.

## WSL

systemd is available in WSL 2 when enabled per distribution:

```ini
# /etc/wsl.conf
[boot]
systemd=true
```

Then run `wsl --shutdown` from Windows and reopen the distribution. Check with `systemctl --user status`.
Without systemd, run `pml-orchestrator start` in a terminal (or another supervisor). `pml-orchestrator doctor`
reports whether systemd is available. WSL hosts are reported with `os = "wsl"`.

## Log rotation

The service log (`<state>/logs/orchestrator.log`) is rotated by the Orchestrator itself
(`[logging] max_bytes`, `backup_count`). Per-job logs (`<state>/logs/jobs/*.log`) can be rotated or expired
with the example in `../logrotate/pml-orchestrator`.
