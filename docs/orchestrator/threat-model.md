# Threat model — remote orchestration (v0.5)

Remote execution lets a website cause programs to run on your computer. This document lists what is worth
protecting, where the trust boundaries are, which attackers were considered, what the implementation does about
each, and what risk remains. Mitigations below describe the code as implemented in `backend/execution/`,
`backend/hosts/`, `backend/orchestrator_api/`, `backend/rules/`, `backend/notifications/` and `orchestrator/`.
Emergency procedures are in [emergency shutdown](emergency-shutdown.md).

**Verification status:** every mitigation below is covered by automated tests against the simulated provider, an
in-process fake host API, temporary Git repositories and a mocked AWS (moto). No real host was enrolled against a
deployed environment, and no real Claude Code or Codex CLI run was performed for this release.

## Assets

| Asset | Why it matters |
| --- | --- |
| Source code and Git history on hosts | Integrity (no unwanted commits, no lost work) and confidentiality |
| Uncommitted work in owner checkouts and worktrees | Cannot be recovered if discarded |
| Provider credentials on hosts (`~/.claude`, `~/.codex`, API keys) | Spending and data access at the AI provider |
| Host credential (`pmlh_…`) | Lets its holder act as that host: claim its jobs and report results |
| Enrollment token (`pmle_…`) | Lets its holder register a host in the account until it expires or is used |
| Account data (tasks, requirements, QA, jobs, logs) | Tenant confidentiality and integrity |
| Approval decisions | The owner's consent to a specific prompt and execution |
| Other secrets on the host (SSH keys, cloud credentials, browser data) | Reachable by any local program running as the same user |
| AI provider budget | Excessive or looping executions cost money |

## Trust boundaries

1. **Browser ↔ dashboard API** — Cognito access token; the account comes only from the token.
2. **Host ↔ Orchestrator API** — host credential bearer token, `X-PML-Request-Id` + `X-PML-Timestamp` on every
   mutating request; own Lambda; Cognito tokens, reporting API keys and enrollment tokens are rejected (except the
   enrollment token on `register`).
3. **Orchestrator ↔ local configuration** — `config.toml` is the final authority on the machine: execution switch,
   repositories, allowed roots, providers, models, tools, sandboxes, environment allowlist.
4. **Orchestrator ↔ agent process** — the agent runs as the same unprivileged user inside a worktree with a minimal
   environment; it is *not* sandboxed by the Orchestrator.
5. **External content ↔ prompts** — task text, Trello cards, GitHub issues, QA evidence and repository files are
   untrusted data that can reach a model.
6. **Agent output ↔ platform** — logs, summaries, commits and pull request numbers reported by the host are agent
   assertions, not verified evidence.

## Attacker models

### A1. Compromised website account (stolen password or session)

*Goal:* run arbitrary code on the owner's hosts.

Mitigations:
* The website cannot send a command, argument list, flag or shell string. Execution profiles choose one of the fixed
  `COMMAND_TEMPLATES` and parameters from a closed schema (`PARAMETER_SCHEMAS`); unknown keys are 422 and no
  parameter value may start with `-`. Permission-bypass options do not exist in the schema.
* The host maps templates to argv itself and validates parameters against its own configuration: models,
  `allowed_tools` and Codex sandboxes must be listed locally; Claude Code `--permission-mode acceptEdits` is used
  only when set locally; an argv containing a known bypass option is refused even in a local template.
* The website cannot add a repository, choose a path or enable local execution: `working_directory_ref` names an
  entry of the local configuration, and `execution.enabled` is a local setting.
* Enabling remote execution (account, project, host) requires the typed confirmation `ENABLE REMOTE EXECUTION` and
  is audited; host audit trails record toggles.

Residual risk: **high impact remains.** An attacker with the account can write a malicious *prompt*, approve it and
dispatch it to a host where the owner enabled execution. The agent will then do whatever the model and the
provider's own permission system allow inside the worktree (and anything the provider's tools can reach as that
user). Protect the account (strong password, MFA when available), keep `execution.enabled = false` on hosts that do
not need it, keep provider tool allowlists strict, and use a dedicated OS user or container.

### A2. Compromised host

*Goal:* read or change other hosts' or accounts' data, or escalate inside the account.

Mitigations:
* A host credential only authenticates to the Orchestrator API (`HOSTKEY#` lookup, hash compare, status/grace check
  on every request with strongly consistent reads). Reporting API keys and host credentials are mutually rejected by
  each other's endpoints.
* The host identity comes from the credential, never from the request. A host claims only from its own queue
  (`ACCT#<a>#JOBQ#<host_id>`) and acts only on jobs leased to it, with the current `lease_id` and `fence`.
* Host facts are a closed schema (`hosts/facts.py`): usernames, home paths, environment variables, file listings and
  IP addresses are rejected rather than stored.
* Host-reported results never complete or verify a task (`record_completion_effects` writes history with actor type
  `agent` and links commits/PRs with `source="agent"`).
* Revocation (`revoke-credentials`, `deregister`) is immediate; deregistration also cancels the host's jobs.

Residual risk: a compromised host sees the prompts and repository content of jobs dispatched to it, can report false
summaries and commit references, and can spend the provider credentials stored on it. Treat agent-reported results as
claims until verified through GitHub and QA. **A compromised or disconnected host cannot be stopped remotely**:
revocation, cancellation and emergency stop take effect only when an honest host next contacts the API. An honest
but disconnected host stops its jobs locally after `max_offline_seconds` (default 300 s, at most 3600 s); a
compromised one may ignore every instruction — stop it on the machine ([runtime safety](runtime-safety.md)).

### A3. Malicious repository content and prompt injection

*Goal:* make the agent do something the owner did not intend (exfiltrate secrets, push to other branches, change CI,
alter other repositories) through text in issues, cards, task descriptions, QA evidence or files in the repository.

Mitigations:
* Prompt rendering is a single-pass substitution of known variables; values are never re-scanned; external text is
  placed inside a delimited block labelled as untrusted data and look-alike markers inside it are neutralised.
* The owner reviews the exact prompt before approval; any change re-hashes the job and invalidates the approval.
* Instructions in task text, agent output or logs are never executed by the platform or the Orchestrator; log
  downloads carry a header saying the content is untrusted output.
* The agent works in a fresh worktree on its own branch; the Orchestrator never force-pushes, never runs destructive
  Git commands and never discards uncommitted changes.
* Minimal environment: `PATH`, `HOME`, `LANG` plus names allowed by *both* the job's execution profile and the local
  `env_allowlist`; `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` and `PML_HOST_CREDENTIAL` are
  never forwarded. The host credential file is never passed to agents.

Residual risk: **prompt injection cannot be fully prevented.** A model may still follow instructions embedded in
data, and an agent can read any file readable by the Orchestrator user and reach the network if its provider permits.
Keep provider permission prompts and tool allowlists strict (for example no unrestricted shell tool), prefer Codex
`workspace-write` sandboxing, run under a dedicated user with no access to personal secrets, and review diffs before
merging.

### A4. Stolen credentials

| Credential | Mitigations | Residual risk |
| --- | --- | --- |
| Enrollment token | Default lifetime 1 hour (5 minutes – 24 hours), single use (consumed with a conditional write in the same transaction that creates the host), only a hash stored, shown once, revocable while unused, read from stdin or a 0600 file (the CLI refuses `--token`), enrollment audited | Until used or expired, a thief can enroll a rogue host. A rogue host is visible in Hosts and starts with execution disabled, so it receives no job until someone enables it |
| Host credential | Only a hash stored; file mode 0600 and refused if group/other readable; never logged, printed or passed to agents; rotation with a 15-minute grace period; immediate revocation; replay protection | A thief can impersonate the host until revoked: claim the host's queued jobs (seeing their prompts) and report fake results. Revoke credentials as soon as a host is suspected |
| Cognito session | Existing v0.1–v0.4 controls | See A1 |
| Provider credentials | Not managed by Midnight Labs; never sent to the platform | Available to every agent run by that user by design; use provider spending limits |

### A5. Network attacker / replay

* HTTPS only (the Orchestrator refuses `http` except for loopback development).
* Every mutating host request carries a UUID request id stored for one day (`HOSTREQ#<host>#<id>`, conditional put)
  and a timestamp within ±300 seconds: replays are `409 duplicate_request` and stale timestamps `400 invalid_timestamp`. `complete` is idempotent per
  job attempt instead.

### A6. Malicious or buggy concurrent workers

* Atomic claim: one DynamoDB transaction conditioned on status, `fence` and host, plus capacity sets
  (`SLOT#HOST#`, `SLOT#AGENT#`): two hosts can never both win ([ADR-0025](../architecture/adr/0025-job-leases-and-fencing.md)).
* Every later write carries `lease_id` and `fence`; a stale worker gets `409 stale_lease` and stops its agent.
* A job that may have had side effects is never restarted automatically: `recovery_required`.

### A7. Cross-account access

* All v0.5 items are in account partitions (`ACCT#<a>#ORCH`, `ACCT#<a>#JOBS`, `ACCT#<a>#JOBLOG#<job>`,
  `ACCT#<a>#NTF`) built from the authenticated principal; foreign or malformed ids are 404 on every route (tested).
* Log cursors carry the job id and are only accepted for the same job.

### A8. Spoofed external events and synchronization attacks

* Unchanged from v0.4: signed GitHub and Trello webhooks, re-reads from the provider, field ownership. Rules triggered
  by these events only recommend by default; automatic mode is allowed only for `notify`, `reevaluate_blocked` and
  `flag_jobs`, none of which dispatch or approve a job.
* Events caused by rules carry `origin: rule` and never trigger rules; each rule runs at most once per event.

### A9. Denial of service and cost abuse

* Body limits on the host API (64 KiB default; events 2 MiB; complete and worktrees 256 KiB), at most 200 events
  per request, 8,000 characters per message, 5 MiB of log per attempt (then one `truncated` event).
* Bounded queries everywhere (no scans); host heartbeat samples at most every 5 minutes with a 7-day TTL.
* Notification dedupe (1 hour) and flood cap (100 stored per account per hour).
* Per-job duration and output limits, local caps (`max_duration_seconds`, `max_output_bytes`), host and agent
  concurrency limits, `max_attempts` (default 3).
* Automatic dispatch is off; approval is required by default.

* v0.5.1: local resource limits per job (memory, CPU, processes, free disk, log and artifact size) via systemd user
  scopes or rlimits, with per-limit enforcement status reported; `max_tokens` / `max_cost_usd` are enforced on the
  host only when the provider reports usage while running, and the website can cancel at lease renewal
  (`cancel: true`).

Residual risk: token and cost limits depend on provider-reported usage; estimates are not exact and there is no hard
monetary enforcement where a provider does not report usage. Use the provider account's own spending limits.

### A10. Unsafe local file access

* Repository paths and worktree roots must be absolute, inside `execution.allowed_roots` (symlinks resolved), and the
  worktree root may not be inside the checkout.
* Prompt files are written with mode 0600 outside the worktree.
* The Orchestrator refuses to run jobs as root (no override; the former demo-only `--allow-root-simulated` was
  removed in v0.5.1); the systemd unit is a user unit with `NoNewPrivileges`, `ProtectSystem=strict` and explicit
  `ReadWritePaths`.

Residual risk: the agent itself is not confined to the worktree by the Orchestrator. Its provider's sandbox, a
dedicated user, systemd hardening or a container are the controls.

### A11. Credential exposure through logs

* The host redacts output before sending; the server redacts again on ingestion and once more on read: bearer tokens,
  `Authorization` values, platform/host/enrollment credentials, GitHub tokens, AWS keys, JWTs, private key blocks and
  `password=`-style assignments. Request headers are never logged by either API.

Residual risk: redaction is pattern-based and cannot recognise every secret format.

## Threats required by the specification

| Threat | Covered in |
| --- | --- |
| Stolen host credentials / enrollment tokens | A4 |
| Compromised hosts | A2 |
| Malicious task descriptions, prompt injection from GitHub or Trello, malicious repository content | A3 |
| Unauthorized job dispatch | A1, eligibility rules in [jobs and approvals](jobs-and-approvals.md) |
| Replay attacks | A5 |
| Duplicate job execution | A6 |
| Execution on unintended hosts | Host queue per host, `supported_project_ids`, agent profile `host_id`, local repository config (A2, A6) |
| Credential exposure through logs | A11 |
| Unsafe local file access | A10 |
| Cross-account data access | A7 |
| External webhook spoofing, synchronization attacks | A8 |
| Denial of service, excessive AI provider spending | A9 |

## Residual risks — summary

1. Local AI coding agents are powerful programs; the Orchestrator constrains what it starts, not what the agent does.
2. Prompt injection through untrusted data is mitigated, not prevented.
3. A compromised dashboard account can approve and dispatch malicious prompts to hosts that enabled execution.
4. Exactly-once execution is impossible across a network; uncertain attempts become Recovery Required and need a
   person.
5. Cost and token limits are enforced only where the provider reports usage while running; CPU/memory/process limits
   are enforced per job only where systemd user scopes or rlimits are available (each limit's status is reported).
6. Copilot CLI support is unverified; its command template is entirely the owner's local configuration.
7. Immediate remote cancellation cannot be guaranteed for a disconnected or compromised host; the local offline
   bound (`max_offline_seconds`) and `RuntimeMaxSec` of systemd scopes limit how long an honest host keeps running.
