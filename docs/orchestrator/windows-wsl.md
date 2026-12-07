# Windows with WSL 2

Native Windows is not supported in v0.5. Run the Orchestrator inside a WSL 2 Linux distribution (Ubuntu is the
usual choice); it is reported with `os = "wsl"`.

## 1. Prepare WSL

```powershell
wsl --install -d Ubuntu          # in an administrator PowerShell, once
```

Inside the distribution:

```bash
sudo apt update && sudo apt install -y python3 python3-venv git
```

Keep repositories and worktrees **inside the Linux file system** (for example `/home/me/src`), not under `/mnt/c`:
Git and file watching are much faster there and Windows permissions do not interfere with the 0600 checks.

## 2. Install and register

Follow [installation](installation.md) inside WSL. The enrollment token is pasted into the WSL terminal
(`pml-orchestrator register --token-stdin`).

## 3a. With systemd (recommended)

Enable systemd for the distribution:

```ini
# /etc/wsl.conf
[boot]
systemd=true
```

From Windows run `wsl --shutdown`, reopen the distribution, check `systemctl --user status`, then follow
[Linux and systemd](linux-systemd.md). `pml-orchestrator doctor` reports whether systemd is available.

WSL stops a distribution when no process keeps it alive; with `loginctl enable-linger` and systemd the user service
keeps running while WSL itself runs. Starting WSL when Windows starts is outside the Orchestrator (for example a
scheduled task running `wsl -d Ubuntu --exec /bin/true`).

## 3b. Without systemd

Run it in a terminal (or tmux):

```bash
pml-orchestrator start
```

Closing the terminal or `wsl --shutdown` stops it like a SIGTERM/SIGKILL: running jobs are reported as interrupted at
the next start and become *Recovery Required* if they had started.

## Notes

* Windows sleep and hibernation pause WSL. Heartbeats stop, the host shows *delayed* then *offline*, and leases of
  running jobs expire → *Recovery Required*. Disable sleep on hosts that run jobs.
* Install the AI CLIs inside WSL, not on Windows; the Orchestrator only starts programs found in the Linux `PATH` or
  given as absolute Linux paths.
* Resource figures are those of the WSL VM (its memory limit in `.wslconfig`), not of Windows.
* Per-job resource limits: with systemd enabled (3a) and cgroup v2 (the WSL 2 default kernel uses it), jobs run in
  systemd user scopes like on Linux; without systemd (3b) only rlimits apply (`RLIMIT_AS`, `RLIMIT_NPROC`,
  `RLIMIT_CPU`, `RLIMIT_FSIZE`). The host's Resources tab shows what is enforced. See
  [runtime safety](runtime-safety.md).
* Sleep, hibernation and network changes look like a disconnection. A job keeps running at most `max_offline_seconds`
  (default 300 s) without a lease renewal, then the Orchestrator stops it locally and reports it `interrupted` when
  WSL is back. While WSL itself is suspended nothing runs, including the watchdog; the job is stopped as soon as
  the VM resumes and the bound is found exceeded.
