# Remote orchestration overview

Pjs Midnight Labs v0.5 can hand an **approved** development task to an AI coding agent that runs on a computer you
own. The cloud side decides *what* may run and records *what happened*; the **Orchestrator**, a small Python service
on your computer, decides *whether and how* it runs locally. Everything is **off by default**.

```
React dashboard ──► API Gateway ──► dashboard Lambda (Cognito)          jobs, approvals, hosts, rules, notifications
                                          │
                                          ▼
                                  DynamoDB pml-platform  ◄── maintenance Lambdas (every minute: leases, host health)
                                          ▲
                                          │
Your computer: Orchestrator ──► (outbound HTTPS only) ──► API Gateway ──► Orchestrator API Lambda (host credential)
      │
      ├─► git worktree (new branch, never your checkout)
      └─► AI CLI (Claude Code, Codex CLI, a custom local adapter or the simulated provider)
```

| Guide | What it covers |
| --- | --- |
| [Installation](installation.md) | Virtual environment, registration with a one-time token, local configuration |
| [Platform notes](install-platforms.md) | Installer prerequisites: Linux Mint, Ubuntu, Debian, WSL 2, EC2, venv, systemd user unit |
| [Upgrade and uninstall](upgrade-and-uninstall.md) | Upgrading with the installer, rollback, `uninstall.sh` (keeps config unless `--purge`) |
| [Linux and systemd](linux-systemd.md) | Running the Orchestrator as a systemd user service |
| [Windows (WSL)](windows-wsl.md) | WSL 2 with and without systemd |
| [AWS EC2 host](aws-ec2.md) | Optional cloud development host with no inbound ports |
| [Claude Code](claude-code.md) and [Codex CLI](codex.md) | Provider configuration with verified flags only |
| [Jobs and approvals](jobs-and-approvals.md) | Job lifecycle, approval, dispatch, leases, fencing, recovery |
| [Worktrees](worktrees.md) | The non-destructive Git worktree policy |
| [Rules and recommendations](rules-and-recommendations.md) | The deterministic workflow rules engine |
| [Notifications](notifications.md) | Stored notifications, preferences, flood control |
| [Emergency shutdown](emergency-shutdown.md) | Every way to stop execution, from one job to the whole account |
| [Threat model](threat-model.md) and [security](security.md) | Assets, attackers, mitigations, residual risks |
| [Troubleshooting](troubleshooting.md) | Error codes and fixes |
| [Costs](costs.md) | What v0.5 adds to the AWS bill |
| [Migration from v0.4](migration.md) | Upgrade notes and existing agent environments |
| [Samples](samples.md) | Example configurations and prompt templates (fake values) |
| [Owner QA checklist](owner-qa-checklist.md) and [owner QA test plans](owner-qa-plans.md) | Verifying v0.5 in your account |

Reference: [API contract](api-contract.md), [provider CLI verification notes](provider-cli-verification.md),
the [Orchestrator package README](../../orchestrator/README.md) and the complete configuration reference
`orchestrator/config.example.toml`.

## Concepts

* **Host** — a computer running the Orchestrator, enrolled with a short-lived, single-use enrollment token. It gets
  its own host credential (`pmlh_…`), which only works against the Orchestrator API and only for that host and the
  jobs leased to it. Host status (online, delayed, offline, busy, maintenance, disabled, unknown) is computed from
  heartbeats.
* **Agent profile** — a configured execution agent: provider, role, projects, repositories, optional bound host,
  execution profile, limits and approval policy. Separate from the v0.1–v0.4 *monitoring* agents that report status;
  an agent profile may link to one with `reporting_agent_id`.
* **Execution profile** — a provider plus one fixed **command template** (`claude_code_print`, `codex_exec`,
  `copilot_prompt`, `custom_local`, `simulated_*`) and validated parameters. There is no field for a command line.
* **Prompt template** — deterministic `{{variable}}` substitution for ten prompt kinds. Task and external text is
  inserted inside a block labelled as untrusted data.
* **Execution job** — one run of one task by one agent profile, with an exact prompt, its `prompt_hash`, an
  approval bound to that hash, a lifecycle of 15 statuses, attempts, leases and a fencing token.
* **Worktree** — every job runs in a new `git worktree` on its own branch under a configured worktree root.
* **Rule** — a catalogue trigger plus an action; recommends by default, acts automatically only for safe actions
  you opt into.
* **Notification** — stored, deduplicated, rate-limited inbox entries in addition to the v0.3 computed warnings.

## What has to be true before anything runs

A host claims a job only when **all** of these hold at claim time (each is checked again, whatever was true when
the job was dispatched):

1. Account: remote execution enabled (`confirm: "ENABLE REMOTE EXECUTION"`), no emergency stop.
2. Project: execution enabled, kill switch off, the provider in `allowed_providers`, the repository in
   `allowed_repositories`.
3. Host: enabled, execution enabled on the website, not in maintenance, and **`execution.enabled = true` in its
   local configuration** (reported in heartbeats), in `managed` or `hybrid` mode, with a free slot.
4. Agent profile enabled, its execution profile valid for the provider (Copilot CLI only with an explicit
   acknowledgement), the job's template valid for the provider.
5. The job approved (when approval is required) for its current `prompt_hash` and execution hash.
6. The task's gating dependencies satisfied (checked at dispatch).

On the host the Orchestrator checks again: known provider and template, `prompt_hash` equals the SHA-256 of the
prompt it received, parameters allowed by the local configuration, repository/remote/base branch configured
locally, not running as root.

## Defaults

| Setting | Default | Where |
| --- | --- | --- |
| Account `remote_execution_enabled` | `false` | Infrastructure → Execution settings |
| Account `automatic_dispatch_enabled` | `false` | Infrastructure → Execution settings |
| Account `require_approval`, `reapprove_on_prompt_change` | `true`, `true` | Infrastructure → Execution settings |
| Project `execution_enabled`, `automatic_dispatch_enabled` | `false`, `false` | Project execution policy |
| Project `allowed_repositories`, `allowed_providers` | empty (nothing allowed) | Project execution policy |
| Host `execution_enabled` | `false` | Host detail → Configuration |
| Local `operation_mode` | `monitoring` (never claims) | `config.toml` |
| Local `execution.enabled` | `false` | `config.toml` |
| Local providers | all disabled except `simulated` | `config.toml` |
| Rules | `mode: recommend` | Orchestrator → Rules |
| Email notifications | not available | Notification preferences |

## What v0.5 does not do

* No inbound connection to your computer, no SSH from the cloud, no remote shell, no public IP needed.
* No AWS credentials on hosts; hosts never see SQS or DynamoDB.
* No command strings from the website, task descriptions, agent reports, Trello cards or GitHub issues.
* No provider permission-bypass options, ever (they cannot be configured).
* No automatic restart of a job that may have had side effects: it becomes *Recovery Required*.
* No completion or verification of a task by a job: only a signed-in user with evidence verifies a task.
* No AI-generated prompts or AI scheduling (deterministic templates and dispatch rules only).
