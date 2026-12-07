# Remote orchestration security

Summary of the controls; the reasoning, attackers and residual risks are in the [threat model](threat-model.md), and
platform-wide rules in [docs/security/security.md](../security/security.md).

## Opt-in at every layer

* Account `remote_execution_enabled`, project `execution_enabled`, host `execution_enabled` and the host's local
  `execution.enabled` must **all** be on; enabling any of the website switches requires
  `confirm: "ENABLE REMOTE EXECUTION"` and is audited. Automatic dispatch is a separate opt-in at account and project
  level. Approval is required by default.
* Kill switches: account emergency stop, project kill switch, host disable/execution off, agent profile disable,
  local stop ([emergency shutdown](emergency-shutdown.md)).

## No remote shell ([ADR-0027](../architecture/adr/0027-no-remote-shell.md))

* The website, task descriptions, agent reports and external content never supply a command. Jobs name a fixed
  template; parameters come from a closed schema and cannot start with `-`; argv is built on the host from local
  configuration; processes start with `shell=False`.
* Permission-bypass options (`--dangerously-skip-permissions`, `bypassPermissions`,
  `--dangerously-bypass-approvals-and-sandbox`, `danger-full-access`) cannot be configured and are refused in any argv.
* Copilot CLI is unverified and requires explicit acknowledgement on both sides.

## Outbound only ([ADR-0024](../architecture/adr/0024-outbound-only-host-orchestrator.md))

Hosts initiate HTTPS to the Orchestrator API. No inbound ports, SSH, public IP or AWS credentials on hosts; hosts never
see SQS or DynamoDB.

## Host identity and credentials

* Enrollment tokens: short-lived (default 1 h, max 24 h), single-use (consumed in the registration transaction), hash
  only, shown once, revocable, read from stdin/file only.
* Host credentials `pmlh_<key_id>_<secret>` (~256-bit secret): hash only in a global lookup, strongly consistent
  checks, rotation with a 15-minute grace period, immediate revocation, deregistration. Scope: one host, its queue and
  the jobs leased to it. Reporting keys, enrollment tokens and Cognito tokens are rejected by the host API, and host
  credentials by the reporting API.
* Local storage: `credentials.json` mode 0600, refused if group/other readable, never logged or passed to agents.
* Replay protection: `X-PML-Request-Id` (UUID, remembered 1 day) + `X-PML-Timestamp` (±300 s) on mutating calls;
  `complete` idempotent per attempt.

## Coordination

Atomic claim, leases, fencing tokens, idempotent completion, Recovery Required instead of automatic re-execution
([ADR-0025](../architecture/adr/0025-job-leases-and-fencing.md)); approval bound to the prompt hash and execution hash
([ADR-0026](../architecture/adr/0026-approval-bound-to-prompt-hash.md)).

## Local execution safety

* Refuses to run jobs as root. Systemd user unit with `NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`,
  `UMask=0077`.
* Repositories and worktree roots only inside `allowed_roots` (symlinks resolved); the website names repository
  entries, never paths. Remote URL and base branch checked against local configuration.
* A new worktree and branch per job; no destructive Git commands, no force-push, no discarding changes, owner
  worktrees untouched ([worktrees](worktrees.md)).
* Minimal environment (`PATH`, `HOME`, `LANG` + names allowed by both the execution profile and local
  `env_allowlist`), deny list for AWS keys and the host credential; prompt on stdin or in a 0600 file outside the
  worktree.
* Duration and output limits (the lower of job and local caps); SIGTERM then SIGKILL on cancel/timeout, sent to the
  whole managed process tree (process group, recorded descendants, the job's environment marker, systemd scope) and
  never to processes the Orchestrator did not start.
* Disconnected-host bound: a job is stopped locally after `max_offline_seconds` (assignment, lowered locally;
  default 300 s) without a successful lease renewal, after lease loss, or when the host credential is rejected; it
  is reported `interrupted` → *Recovery Required* and never retried automatically. Immediate remote cancellation
  cannot be guaranteed for a disconnected or compromised host.
* Local resource limits (`[resources]`: memory, CPU, process count, free disk, log and artifact size) through systemd
  user scopes or rlimits, never root; per-limit enforcement status is reported to the website, and limits marked
  `required` that cannot be enforced block execution. See [runtime safety](runtime-safety.md).
* No root, no bypass: the former `--allow-root-simulated` demo option was removed (owner decision); demos,
  containers and CI use a dedicated unprivileged user.

## Data minimisation and redaction

* Host facts: closed schema; no usernames, home paths, environment variables, file listings or IP addresses.
* Output redacted on the host, on ingestion and on read; size-capped; stored with a retention TTL; exports in private
  S3 with 5-minute pre-signed URLs; rendered as plain text, never executed.
* Neither API logs request headers or credentials.

## Tenant isolation

All v0.5 items live in account partitions derived from the authenticated principal; foreign or malformed ids are 404;
log cursors are bound to their job. Host API identity comes from the credential only.

## Untrusted content

Task, requirement, defect, test case, Trello and GitHub text is inserted into prompts inside a delimited block marked
as untrusted data; the owner reviews the exact prompt before approval. Agent-reported commits, pull requests and
summaries are recorded as agent assertions and never verify a task.

## Limitations of local AI coding agents

The Orchestrator constrains what it starts, not what an agent does. Inside its worktree an agent can read files
readable by its user, run tools its provider allows and reach the network. Provider credentials on the host are
available to it by design. Use provider tool allowlists and sandboxes, a dedicated unprivileged user or container,
scoped Git credentials and provider spending limits, and review every change before merging.
