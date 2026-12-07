# Platform notes for the installer (v0.5.1)

`orchestrator/install/install.sh` is the same on every platform below: it runs as your normal user, never calls
`sudo`, creates a virtual environment under `~/.local/share/pml-orchestrator/venv` and writes a configuration with
**job execution disabled**. Only the prerequisites differ. The commands that need administrator rights (`sudo apt …`,
`sudo dnf …`) are for **you** to run; the installer only tells you when something is missing.

> These steps were exercised in a Linux container (temporary home directories, the package installed from a local
> checkout). They were **not** run on a real Linux Mint, Ubuntu, Debian, WSL 2 or EC2 machine for this release.

Requirements everywhere: Python 3.11 or newer with the `venv` module, Git, outbound HTTPS to your Midnight Labs API
(and to PyPI only if you install from git — the package itself has no dependencies).

## Ubuntu (22.04, 24.04 and newer)

```bash
sudo apt update && sudo apt install -y python3 python3-venv git
python3 --version            # 22.04 ships 3.10: install a newer Python (see "Older Python" below)
git clone https://github.com/<owner>/<this-repository>.git ~/src/pjsmidnightlabs
cd ~/src/pjsmidnightlabs && git checkout <reviewed tag or commit>
bash orchestrator/install/install.sh --api-url https://<api-host> --mode monitoring --systemd
```

Ubuntu 24.04 ships Python 3.12; 22.04 ships 3.10, which is too old.

## Linux Mint (21.x, 22.x)

Mint is based on Ubuntu LTS: Mint 22 (Ubuntu 24.04 base, Python 3.12) works with the Ubuntu commands above. Mint 21
(Ubuntu 22.04 base) has Python 3.10 — see "Older Python". Mint uses systemd, so `--systemd` works; the user unit
starts when you log in to the desktop (or at boot with `loginctl enable-linger "$USER"`).

## Debian (12 "bookworm" and newer)

```bash
sudo apt update && sudo apt install -y python3 python3-venv git
bash orchestrator/install/install.sh --api-url https://<api-host> --systemd
```

Debian 12 ships Python 3.11, the minimum. A Debian server without a desktop session needs
`loginctl enable-linger "$USER"` (run by you) for the user service to start at boot.

## Windows with WSL 2

Install a distribution (`wsl --install -d Ubuntu` in PowerShell), then follow the Ubuntu steps **inside** WSL. Keep
the virtual environment, repositories and worktrees in the Linux file system (`/home/<you>/…`), not under `/mnt/c`.
For `--systemd`, enable systemd in `/etc/wsl.conf` (`[boot]` / `systemd=true`) and restart WSL
(`wsl --shutdown`); without systemd, run `pml-orchestrator start` in a terminal instead. More: [Windows (WSL)](windows-wsl.md).

## AWS EC2 (your own account)

Use Amazon Linux 2023 or Ubuntu LTS as described in [AWS EC2](aws-ec2.md) (no inbound ports, Session Manager, a
dedicated non-root user). On Amazon Linux 2023:

```bash
sudo dnf install -y python3.11 git      # AL2023's default python3 is 3.9
bash orchestrator/install/install.sh --api-url https://<api-host> --python python3.11 --systemd
sudo loginctl enable-linger <user>      # start the user service at boot without a login session
```

Never run the installer as `root` or `ec2-user` with broad instance-role permissions; create a dedicated user.

## Older Python

If `python3` is older than 3.11, install a newer interpreter from your distribution (for example `python3.11` or
`python3.12` packages where available, or the deadsnakes PPA on Ubuntu — your decision) and pass it with
`--python python3.12`. The installer refuses older interpreters.

## Manual virtual environment (no installer)

```bash
python3 -m venv ~/.local/share/pml-orchestrator/venv
~/.local/share/pml-orchestrator/venv/bin/pip install ~/src/pjsmidnightlabs/orchestrator
cp ~/src/pjsmidnightlabs/orchestrator/install/templates/monitoring.toml ~/.config/pml-orchestrator/config.toml
# replace @API_URL@ and @HOME@ in that file, then:
chmod 600 ~/.config/pml-orchestrator/config.toml
~/.local/share/pml-orchestrator/venv/bin/pml-orchestrator config validate
```

## systemd user service

`--systemd` copies `orchestrator/systemd/pml-orchestrator.service` to `~/.config/systemd/user/` and runs
`systemctl --user daemon-reload`. It does **not** enable or start the service: register the host first, then

```bash
systemctl --user enable --now pml-orchestrator
journalctl --user -u pml-orchestrator -f
```

The unit expects the default paths (`~/.local/share/pml-orchestrator/venv`); if you set `XDG_DATA_HOME` or keep
repositories outside `~/src` and worktrees outside `~/pml-worktrees`, edit `ExecStart` and `ReadWritePaths` in the
copied unit. An existing unit that the installer did not write is never replaced. More:
[Linux and systemd](linux-systemd.md).
