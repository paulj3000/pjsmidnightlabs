# Owner QA checklist — v0.5 (Remote Orchestration)

Run after deploying v0.5, in addition to the [v0.4 checklist](../work/owner-qa-checklist.md). For a structured run with
results recorded in the QA Manager, import the [owner QA test plans](owner-qa-plans.md) (QA-V05-01 … QA-V05-07). Use a
test project, a disposable repository clone and your own Linux or WSL machine. Tick each item and note the date.

Environment: ________  Date: ________  Site URL: ____________________  Host OS: ____________

## 0. Deployment and defaults

- [ ] Amplify build succeeded; the stack includes the Orchestrator API Lambda and routes, the two every-minute
      maintenance functions and their alarms
- [ ] Existing v0.1–v0.4 data and pages work as before
- [ ] Navigation shows **Infrastructure** and **Orchestrator**; Agents shows agent and execution profiles
- [ ] Execution settings show remote execution **off**, automatic dispatch **off**, approval required
- [ ] A project's execution policy shows execution off with no allowed repositories or providers
- [ ] The public docs show the *Remote orchestration* section

## 1. Host enrollment

- [ ] Create an enrollment token; it is shown once with `pml-orchestrator register --token-stdin`
- [ ] `register --token …` is refused; `register --token-stdin` works; `credentials.json` is mode 0600
- [ ] Reusing the token fails (`enrollment_token_used`); an expired token fails; a revoked token fails
- [ ] The host appears with OS, architecture, resources, providers and **execution disabled**
- [ ] No username, home path, environment variable or IP address is shown for the host
- [ ] `pml-orchestrator doctor` and `validate` pass

## 2. Heartbeats and status

- [ ] Status online while running; delayed after ~3 min and offline after ~10 min without heartbeats
- [ ] One `host.offline` notification per transition
- [ ] Maintenance mode makes the host ineligible in dispatch preview
- [ ] Rotate credentials: heartbeats continue; the audit lists the rotation

## 3. Configuration and opt-in

- [ ] Enabling account/project/host execution requires `ENABLE REMOTE EXECUTION`; each change is audited
- [ ] Local `execution.enabled = false` → dispatch preview names local execution disabled
- [ ] `permission_mode = "bypassPermissions"`, Codex `danger-full-access` and unacknowledged Copilot CLI are refused by
      `pml-orchestrator validate`
- [ ] Execution profiles accept only fixed templates; unknown parameters and values starting with `-` are refused

## 4. Simulated job end to end

- [ ] New job from a task: prompt rendered, task text inside an UNTRUSTED DATA block
- [ ] Changing the prompt after review makes approval fail with `prompt_changed`
- [ ] Approve → dispatch → claimed → running → completed; log viewer updates incrementally; download works
- [ ] A worktree on `pml/<task-key>` exists under the worktree root; your checkout is unchanged
- [ ] The task is **not** verified or completed by the job; its history shows the agent report
- [ ] Automatic dispatch needs both account and project opt-in

## 5. Failure, cancellation and recovery

- [ ] Cancel a running `simulated_slow` job: cancelled within a lease renewal; agent stopped
- [ ] Stop the service during a running job, start it again: job is **Recovery Required**, not restarted;
      `pml-orchestrator recover` lists it; reconcile works and is in the history
- [ ] Disconnect the network longer than the lease: Recovery Required; on reconnect the host logs `stale_lease`
- [ ] `simulated_failure`, `simulated_crash` and a timeout produce failed/timed_out; retry creates attempt 2

## 6. Worktrees

- [ ] Two jobs for the same branch: the second is refused before running
- [ ] A job targeting `main` is refused
- [ ] Cleanup of a dirty worktree is refused; owner worktrees are refused; `--dry-run` prints `git worktree remove`
      without `--force`; branches remain after cleanup

## 7. Security and emergency procedures

- [ ] Second account cannot open the first account's hosts, jobs, profiles, templates or rules (404)
- [ ] Reporting key on the host API → 401; host credential on `/v1/report` → rejected; replayed request id → 409
- [ ] Group-readable `credentials.json` is refused
- [ ] Emergency stop cancels running jobs and holds queued jobs; clearing needs a reason and the confirmation
- [ ] Project kill switch cancels the project's running jobs
- [ ] Revoke credentials and deregister work and are audited
- [ ] `pml-orchestrator stop` / `systemctl --user stop pml-orchestrator` stop gracefully

## 8. Rules and notifications

- [ ] Automatic mode is refused for recommend-only actions
- [ ] Dry run writes nothing; PR-opened rule creates a recommendation; applying records you as the actor
- [ ] Notifications: unread filter, mark read, mark all read; no duplicates for the same job event
- [ ] Preferences: muting a type hides it; `email: true` is refused (not available)

## 9. Optional: real provider (provider charges apply)

- [ ] `pml-orchestrator dry-run` for a Claude Code or Codex assignment shows no bypass flags
- [ ] A small approved documentation job completes in its worktree; review the diff before merging

## 10. Service setup

- [ ] systemd user unit enabled; restarts after a crash; `journalctl --user -u pml-orchestrator` shows output
- [ ] WSL (if used): systemd enabled in `/etc/wsl.conf`; service survives closing the terminal

Result: ☐ pass ☐ pass with notes ☐ fail     Notes: ______________________________________________
