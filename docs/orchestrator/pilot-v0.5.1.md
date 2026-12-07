# Real-world Orchestrator pilot (v0.5.1)

This is the step-by-step procedure for the **first real remote-execution pilot**. It uses one noncritical computer, one
disposable repository, one real AI coding agent (Claude Code **or** Codex), one project and one small development
task, with manual approval and conservative limits. The owner authorises and performs the pilot after reviewing
these instructions. **None of these steps has been performed yet.** v0.5.1 was verified only with automated tests (a
simulated provider, mocked AWS, DynamoDB Local and temporary Git repositories). No real host, real provider or real
AWS verification was performed.

## Ground rules (read first)

* **Never run this pilot against Learning Adventure Island, PJSStocks or any other important or production
  repository.** Use a new, disposable repository that contains nothing of value (step 2). Do not add your real
  repositories to the host configuration during the pilot.
* **Noncritical computer only.** Use a spare machine, a VM, a WSL 2 distribution or an EC2 instance that holds no
  production credentials, SSH keys or important checkouts. Existing agents, tmux sessions and worktrees on it are
  left alone, but you still should not pilot on your main development machine.
* **Ordinary non-root user.** Install and run the Orchestrator as an ordinary unprivileged user (for example a
  dedicated `pmlpilot` account). The Orchestrator refuses to execute jobs as root and there is no bypass
  ([ADR-0029](../architecture/adr/0029-v051-owner-decisions.md)). Never use `sudo` to run it.
* **Safe defaults stay in place.** Remote execution, automatic dispatch and external writes (Trello, GitHub) are
  **off** by default and stay off globally. The procedure enables remote execution **only for the pilot account, the
  pilot project and the pilot host**, and only for the duration of the pilot. Automatic dispatch and external writes
  remain **off throughout**. Rollback (below) turns everything off again.
* **Manual approval** for every job. Do not change the approval policy.
* **Conservative limits**: one job at a time, short durations, small budgets (step 8).
* **Provider charges.** A real Claude Code or Codex job is billed by its provider. Budgets in Midnight Labs limit new
  work; a hard monetary limit exists only where the provider reports cost, and even then it can be overshot between
  lease renewals ([budgets](budgets.md)).
* **Credentials.** Never paste enrollment tokens, host credentials, API keys or provider tokens into task text,
  prompts, QA evidence, defects or screenshots.
* If anything behaves unexpectedly, stop and use [Rollback and emergency shutdown](#rollback-and-emergency-shutdown).

Record each step's result in the QA Manager (plans QA-09 … QA-15 and QA-18 of the
[v0.5.1 owner QA](../qa/v0.5.1-owner-qa.md)) or on paper: date, time (UTC), outcome and evidence.

## What you need

| Item | Pilot choice |
| --- | --- |
| Computer | One noncritical Linux (Ubuntu 24.04, Debian 12, Linux Mint 22) or WSL 2 machine with Python 3.11+, Git and outbound HTTPS ([platform notes](install-platforms.md)) |
| User | A dedicated non-root account on that machine, for example `pmlpilot` |
| Repository | A **new** GitHub repository you create for the pilot, for example `<you>/pml-pilot-sandbox`, with only a README |
| Agent | Claude Code **or** Codex CLI, installed and signed in as the pilot user ([Claude Code](claude-code.md), [Codex](codex.md)) |
| Midnight Labs | Your account on the deployed site; one new project; the GitHub App installed on the pilot repository only |
| Time | About 3 hours, plus the network and shutdown tests |

## The procedure

### 1. Create a test project
Projects → **New project** named `Pilot v0.5.1`. Leave its execution policy at the defaults (execution off, no allowed
repositories or providers).
*Verify:* the project exists and its status is Planning.

### 2. Connect a test GitHub repository
1. On GitHub create the disposable repository `<you>/pml-pilot-sandbox` (private, README only, no secrets, no
   Actions secrets). It must not be a fork or copy of Learning Adventure Island, PJSStocks or any production code.
2. GitHub → **Connect GitHub** (or the App's settings on github.com) and grant the App access to **this repository
   only** ("Only select repositories").
3. Track the repository and link it to the `Pilot v0.5.1` project (project Settings tab).

*Verify:* the repository reaches *Synced* and appears on the project's Repositories tab. The App still has read-only
permissions.

### 3. Install the Orchestrator
As the pilot user on the pilot computer:

```bash
git clone https://github.com/<owner>/<this-repository>.git ~/src/pjsmidnightlabs
cd ~/src/pjsmidnightlabs && git checkout <reviewed v0.5.1 tag or merge commit>
bash orchestrator/install/install.sh --api-url https://<api-host> --mode monitoring --systemd
git clone git@github.com:<you>/pml-pilot-sandbox.git ~/src/pml-pilot-sandbox
```

The installer runs without `sudo`, refuses root, and writes `~/.config/pml-orchestrator/config.toml` (mode 0600) with
`execution.enabled = false`.

*Verify:* `pml-orchestrator config validate` and `pml-orchestrator doctor` pass. `doctor` confirms the version is
compatible with the server.

### 4. Register the computer
1. Infrastructure → **Add host** → create an enrollment token (lifetime 10 minutes, linked to `Pilot v0.5.1`).
2. Save it to a private file and register (the token is never accepted on the command line):

   ```bash
   umask 077; cat > ~/pml-token      # paste the token, then Ctrl-D
   pml-orchestrator register --token-file ~/pml-token && rm ~/pml-token
   ```

*Verify:* `~/.local/share/pml-orchestrator/credentials.json` exists with mode 0600. The token now shows as used.

### 5. Verify heartbeats
```bash
systemctl --user enable --now pml-orchestrator
journalctl --user -u pml-orchestrator -f
```
*Verify:* the host shows **online** in Infrastructure, with OS, architecture, resources, Orchestrator version and
**execution disabled**. No username, home path, environment variable or IP address is shown. Stop the service for 4
minutes and confirm it shows *delayed*, then start it again.

### 6. Configure a development agent
1. Edit `~/.config/pml-orchestrator/config.toml` (keep `chmod 600`):

   ```toml
   operation_mode = "managed"

   [execution]
   enabled = false                 # stays false until step 12
   max_concurrent = 1
   max_duration_seconds = 1200     # 20 minutes
   allowed_roots = ["/home/pmlpilot/src/pml-pilot-sandbox", "/home/pmlpilot/pml-worktrees"]

   [watchdog]
   max_offline_seconds = 120       # stop locally after 2 minutes without a lease renewal

   [resources]
   isolation = "auto"
   memory_max_mb = 4096
   max_processes = 256
   min_free_disk_mb = 2048
   max_log_bytes = 10485760

   [repositories.pilot]
   path = "/home/pmlpilot/src/pml-pilot-sandbox"
   worktree_root = "/home/pmlpilot/pml-worktrees/pilot"
   allowed_remotes = ["git@github.com:<you>/pml-pilot-sandbox.git", "https://github.com/<you>/pml-pilot-sandbox"]
   base_branches = ["main"]
   repository = "<you>/pml-pilot-sandbox"

   [providers.claude_code]          # or [providers.codex] with allowed_sandboxes = ["workspace-write"]
   enabled = true
   allowed_tools = ["Read", "Edit"]
   permission_mode = "default"
   max_turns_limit = 10

   [providers.simulated]
   enabled = true
   ```

   `allowed_roots` and `[repositories.pilot]` are the **explicit repository and directory restrictions**: the
   website can only name the `pilot` entry, and every path must lie inside `allowed_roots`. Do not list any other
   repository.
2. On the website: Agents → **Execution profiles** → new profile with the `claude_code_print` (or `codex_exec`)
   template, maximum duration 900 s and, for Claude Code, `max_cost_usd` 1.00. Then **Agent profiles** → new profile
   for project `Pilot v0.5.1`, this host and repository `<you>/pml-pilot-sandbox`, with approval required.

*Verify:* `pml-orchestrator config validate` passes. Restart the service; the host detail **Resources** tab shows
each limit as *enforced*, *unavailable* or *unsupported*.

### 7. Verify provider availability
```bash
pml-orchestrator doctor --check-auth
```
*Verify:* the provider shows as installed, with its version and authentication **authenticated**. "Unknown" means
the provider could not be checked without running it; fix the provider sign-in before continuing. The host detail
page lists the provider's capabilities: execution availability, cost enforcement, usage reporting, cancellation and
resource isolation. Copilot CLI stays disabled.

### 8. Configure execution permissions
Turn on only what the pilot needs, each time with the typed confirmation `ENABLE REMOTE EXECUTION` (each change is
audited):

1. Infrastructure → **Execution settings**: remote execution **on** for your account. Automatic dispatch stays
   **off**. Approval stays **required**. Set `max_offline_seconds` 120.
2. Project `Pilot v0.5.1` → execution policy: execution **on**, allowed repository `<you>/pml-pilot-sandbox`,
   allowed provider Claude Code (or Codex), automatic dispatch **off**.
3. Host detail → Configuration: execution **on**.
4. Infrastructure → **Budgets**: account daily limit $5.00, project daily limit $3.00, agent profile daily limit
   $2.00. Optionally turn on `require_hard_cost_limit` for the project if you use Claude Code.

Leave Trello and GitHub writes **off**. Do not enable rules in automatic mode.

*Verify:* Settings → Audit lists every change with your user and time.

### 9. Create a small development task
Tasks → new task in `Pilot v0.5.1`: *"Add a CONTRIBUTING.md with three short sections"*, with two acceptance criteria
and the repository `<you>/pml-pilot-sandbox`. Add a branch association in the task's **Branches** panel: base `main`,
branch `pml/pilot-1`.

*Verify:* the task has no warning about a missing branch.

### 10. Review the generated prompt
Orchestrator → **New job** from the task, with the pilot agent and execution profiles. Read the rendered prompt in
full. Task text must appear inside an UNTRUSTED DATA block, and no secrets or unrelated repository names may appear.

*Verify (recommended):* save the job's assignment JSON as described in the
[Orchestrator package README](../../orchestrator/README.md) and run `pml-orchestrator dry-run job.json`. It prints the
exact argv, environment variable names, worktree plan and prompt delivery without executing anything. The argv must
not contain any permission-bypass option.

### 11. Approve the job
Approve the reviewed prompt. Approval is bound to the prompt hash and the execution settings.

*Verify:* editing the prompt after review makes approval fail with `prompt_changed`. Review and approve again.

### 12. Dispatch the job
Set `execution.enabled = true` in the local config and restart the service. Open the dispatch preview: the pilot host
must be the only eligible host. Choose **Dispatch**.

*Verify:* the job moves to claimed and then running. The budget panel shows a reservation with its cost kind
(provider reported for Claude Code when the result includes a cost, estimated for Codex).

### 13. Monitor execution
Watch the job page and its log viewer.

*Verify:* the log updates incrementally and is redacted; secrets appear as `[redacted]`. Elapsed time and lease
renewals advance. If the job reaches its time or budget limit, it is cancelled and reported as such.

### 14. Verify branch and worktree isolation
On the pilot computer:

```bash
git -C ~/src/pml-pilot-sandbox worktree list
git -C ~/src/pml-pilot-sandbox status
```

*Verify:* the job ran in `~/pml-worktrees/pilot/…` on branch `pml/pilot-1`; the checkout at
`~/src/pml-pilot-sandbox` is unchanged. The task's Branches panel shows the job, branch and worktree.

### 15. Verify GitHub commits
Review the commit in the worktree (`git -C <worktree> log -p -1`). Push the branch **yourself** after reviewing it and
open a pull request on the disposable repository. The Orchestrator never pushes, force-pushes or merges.

*Verify:* the pull request appears on the task and in GitHub Manager. Nothing was verified or completed
automatically.

### 16. Verify execution logs
Download the job log from the job page. Check the local log in `~/.local/state/pml-orchestrator/logs/`.

*Verify:* both are plain text. Neither contains provider tokens, the host credential or the enrollment token. The
job history lists every transition.

### 17. Execute QA
Run the task's acceptance criteria as a person. Record a QA run (or the matching cases of plan QA-11) with the
deployed commit and environment.

*Verify:* only you can move the task to verified, and only with evidence for every acceptance criterion.

### 18. Test job cancellation
Create a second small job (or a `simulated_slow` job on the same host), approve and dispatch it, and choose
**Cancel** while it runs.

*Verify:* the job becomes `cancelling` and then `cancelled` within one lease renewal. `ps -u pmlpilot -f` shows no
remaining agent process for the job.

### 19. Test network interruption
Start a `simulated_slow` job (slow_seconds 600), then disconnect the computer from the network (disable Wi-Fi,
unplug, or `nmcli networking off`).

*Verify:* after about 60 s the local log records lost connectivity. Once 120 s (`max_offline_seconds`) pass without
a lease renewal, the Orchestrator stops the job's process tree locally. Reconnect: the host reports the job as
interrupted before claiming anything new, and the website shows **Recovery Required**. Nothing is retried
automatically. Reconcile the job with a decision.

### 20. Test emergency shutdown
Start another `simulated_slow` job and press Infrastructure → Execution settings → **Emergency stop** with a reason.

*Verify:* the running job is cancelled, queued jobs are held, and heartbeats return `emergency_stop: true`. Clear the
emergency stop (reason + `ENABLE REMOTE EXECUTION`) only after checking that nothing is running. Also stop the
service locally once (`systemctl --user stop pml-orchestrator`) and confirm agents stop.

### 21. Revoke host credentials
Host detail → Security → **Revoke credentials** (with a `simulated_slow` job running, to test revocation during
execution).

*Verify:* the next lease renewal or heartbeat gets `401`. The host stops every managed job locally and stops claiming.
The job ends as Recovery Required. The audit log lists the revocation.

### 22. Verify cleanup
1. Host detail → Security → **Deregister**.
2. On the pilot computer:

   ```bash
   systemctl --user disable --now pml-orchestrator
   pml-orchestrator worktrees                       # review every job worktree first
   pml-orchestrator worktrees cleanup <path> --dry-run
   pml-orchestrator worktrees cleanup <path>        # only after reviewing the diff
   bash ~/src/pjsmidnightlabs/orchestrator/install/uninstall.sh --dry-run
   bash ~/src/pjsmidnightlabs/orchestrator/install/uninstall.sh --purge --yes
   ```

3. Turn off what step 8 turned on (see Rollback).

*Verify:* no `pml-orchestrator` process remains. The checkout and branches are intact, because cleanup never uses
`--force` and never deletes branches. The host shows as deregistered. Execution settings show remote execution
**off**.

## Rollback and emergency shutdown

Use this at the end of the pilot, or immediately if anything looks wrong. Every step is safe to repeat.

1. **Stop all execution now:** Infrastructure → Execution settings → **Emergency stop** with a reason.
2. **Turn the pilot permissions off again:** account remote execution **off**; project `Pilot v0.5.1` execution
   **off** and kill switch **on**; host execution **off** (or **Deregister**). Confirm automatic dispatch is **off** at
   account and project level and that Trello and GitHub writes are **off**.
3. **On the computer:** `systemctl --user stop pml-orchestrator` (or `pml-orchestrator stop`). Set
   `execution.enabled = false` and `operation_mode = "monitoring"` in the config.
4. **If a process is still running** that the Orchestrator started (check `ps -u pmlpilot -f` and the job id), stop
   it yourself. Never kill processes the Orchestrator did not start.
5. **Credentials:** revoke the host credentials. If the computer may be compromised, also rotate the provider sign-in
   and any Git credentials used on it ([emergency shutdown](emergency-shutdown.md#suspected-host-compromise)).
6. **Repository:** do not merge anything you have not reviewed. Close the pilot pull request if needed. Delete the
   disposable repository only when you no longer need the evidence.
7. **Budgets:** leave the limits in place or remove them; they only restrict.
8. **Software rollback:** to return the host to a previous Orchestrator version, follow
   [Upgrade and uninstall](upgrade-and-uninstall.md#rollback). To return the platform to a previous release, revert
   the merge on `main`. Amplify redeploys it, and the data items added in v0.5.1 are ignored by older code.

Immediate remote cancellation **cannot be guaranteed** while a host is disconnected or compromised. The local watchdog
bounds how long a managed job runs without contact (`max_offline_seconds`). Anything else needs action on the machine
itself ([runtime safety](runtime-safety.md)).

## After the pilot

* Record the outcome of every step, with evidence, in the QA Manager.
* Note any provider behaviour that differs from [Claude Code](claude-code.md) or [Codex](codex.md), and any limit
  reported as `unavailable` or `unsupported`.
* Only after a successful pilot should you consider a second pilot with a slightly larger task. Real repositories come
  later and need a separate owner decision.
