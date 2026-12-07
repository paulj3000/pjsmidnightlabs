# Upgrade and uninstall (v0.5.1)

## Upgrade

1. Read the release notes. **Upgrade the server first**: a v0.5.1 host reports provider `capabilities`, which a v0.5.0
   server rejects (422 on register/heartbeat). `pml-orchestrator doctor` compares the local version with the
   server's `min_orchestrator_version` and fails when the Orchestrator is too old.
2. Let running jobs finish, or stop the service (running jobs are stopped gracefully and reported as interrupted —
   they are never re-run automatically):

   ```bash
   systemctl --user stop pml-orchestrator      # or: pml-orchestrator stop
   ```

3. Re-run the installer with the new pinned source. Your configuration is kept:

   ```bash
   cd ~/src/pjsmidnightlabs && git fetch --tags && git checkout v0.5.1
   bash orchestrator/install/install.sh --api-url https://<api-host>
   # or from git without a checkout (pinned ref required):
   bash install.sh --api-url https://<api-host> --git-url https://github.com/<owner>/<repo>.git --git-ref v0.5.1
   ```

4. Check and restart:

   ```bash
   pml-orchestrator config validate             # new keys are optional; unknown keys are errors
   pml-orchestrator doctor --check-auth
   systemctl --user start pml-orchestrator
   ```

New optional provider keys in v0.5.1: `check_auth` (Claude Code, Codex) and `pass_budget_limit` (Claude Code). The
installer never edits an existing configuration; compare with `orchestrator/config.example.toml` if you want them.
If you installed the systemd unit with `--systemd`, re-running with `--systemd` refreshes it (only if the installer
wrote it).

### Rollback

Re-run the installer with the previous tag or commit. The configuration format of v0.5.1 is a superset: remove the
new keys (`check_auth`, `pass_budget_limit`) before rolling back to v0.5.0, which rejects unknown keys.

## Uninstall

```bash
pml-orchestrator unregister --yes            # FIRST: revokes the host credential on the server
bash orchestrator/install/uninstall.sh       # removes the venv, the ~/.local/bin link and the user unit
```

By default the configuration (`~/.config/pml-orchestrator`), the credential file (`~/.local/share/pml-orchestrator`)
and state/logs (`~/.local/state/pml-orchestrator`) are **kept**, so you can reinstall later. To remove them too:

```bash
bash orchestrator/install/uninstall.sh --purge --yes
```

`--purge` without `--yes` is refused. `--dry-run` shows what would be removed.

The uninstaller:

* stops and disables the user unit only if the installer wrote it (a unit you wrote yourself is left alone);
* removes `~/.local/bin/pml-orchestrator` only if it is the installer's link into the venv;
* deletes only directories named `pml-orchestrator` under your XDG directories (a guard against a malformed variable);
* **never** touches repositories, worktrees or branches (including those created for jobs), tmux sessions, agent
  processes or their configuration (`~/.claude`, `~/.codex`, …). Review and remove job worktrees yourself
  (`pml-orchestrator worktrees` lists them — run it before uninstalling).
