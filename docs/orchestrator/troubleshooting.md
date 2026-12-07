# Troubleshooting remote orchestration

Start with `pml-orchestrator doctor` and `pml-orchestrator status` on the host, and the host detail page (warnings,
recent errors, conflicts) and the job's **Dispatch preview** on the website.

## Registration

| Symptom / code | Cause | Fix |
| --- | --- | --- |
| `invalid_enrollment_token` (401) | Token mistyped, truncated or from another environment | Paste the whole `pmle_…` value; check `api_url` |
| `enrollment_token_expired` | Older than its lifetime (default 1 hour) | Create a new token |
| `enrollment_token_used` | Single-use token already consumed | Create a new token; if you did not use it, deregister the unknown host |
| `enrollment_token_revoked` | Revoked in the dashboard | Create a new token |
| `too_many_hosts` / `too_many_tokens` | Account limits | Deregister unused hosts / revoke unused tokens |
| CLI says `--token` is not accepted | By design | `register --token-stdin` or `--token-file` |
| `invalid_timestamp` | Clock skew over 300 s | Enable NTP (`timedatectl set-ntp true`); on WSL run `sudo hwclock -s` after sleep |
| Validation error listing a field | Host facts outside the schema | Upgrade the Orchestrator to the version matching the platform |

## Host shows offline / delayed / unknown

* *unknown*: no heartbeat yet — is the service running? `systemctl --user status pml-orchestrator`.
* *delayed*/*offline*: heartbeats stopped for 180 s / 600 s (account settings). Check network, proxy, sleep (WSL,
  laptops), `pml-orchestrator logs`.
* `invalid_host_credential` / `missing_host_credential` (401): credential revoked or file missing/unreadable. The
  credentials file must be mode 0600. After a revocation, re-enroll with a new token.
* `host_deregistered` (401) / `host_disabled` (403): the host was deregistered, or disabled in the dashboard (a disabled
  host can still heartbeat and finish its leased jobs, but cannot claim).
* `reporting_key_rejected`: a `pml_live_…` reporting key was configured instead of the host credential; they are not
  interchangeable.

## A job is never claimed

Open **Dispatch preview** — it lists, per host, why the host is not eligible. Common reasons:

* Remote execution disabled for the account, the project or the host; emergency stop or kill switch active.
* The host reports **local execution disabled** (`execution.enabled = false` or `operation_mode = "monitoring"`).
* Hybrid mode and the agent profile is not listed in `[agents]` on the host.
* Provider not in the project's `allowed_providers`, repository not in `allowed_repositories`, provider unavailable
  on the host.
* Job not approved for its current prompt (`approval_required`, `prompt_changed`) or dependencies incomplete.
* No free slot: `max_concurrent` on the host (website and local, the lower applies) or on the agent profile.
* Scheduled for later (`scheduled_at`), or the host is in maintenance.
* Not dispatched: with automatic dispatch off (default) someone must press **Dispatch**.

## A job fails immediately with no output

The Orchestrator's local checks failed before anything ran (`side_effects_possible: false`). The job's events state the
reason, for example: unknown repository reference, remote URL not in `allowed_remotes`, base branch not allowed,
target branch is a base branch or in use, model/tool/sandbox not allowed locally, provider disabled, `prompt_hash`
mismatch, running as root. Fix the configuration, `pml-orchestrator validate`, then **Retry**.

## Jobs in Recovery Required

See [jobs and approvals → reconciliation](jobs-and-approvals.md#recovery-required-and-reconciliation). Typical causes:
the service was stopped or the machine slept/rebooted while an agent ran, or the host lost connectivity longer than
the lease (`lease_seconds`, default 300).

## `409 stale_lease` in the host log

Another attempt owns the job (lease expired and the job was requeued, cancelled or reconciled). The Orchestrator stops
the agent; this is expected after long network outages. Keep `lease_seconds` comfortably above outage durations you
expect.

## `409 duplicate_request`

A retried request reached the server twice; the Orchestrator treats it as delivered. Repeated occurrences with a
different body indicate a clock or state problem — check `pml-orchestrator logs`.

## Logs are truncated

Each attempt keeps at most 5 MiB (or the job's `max_output_bytes`); the rest is replaced by one `truncated` event.
The full local log is in `~/.local/state/pml-orchestrator/logs/jobs/`.

## Provider problems

* `claude` / `codex` not found: install it for the Orchestrator user or set `binary` to an absolute path; check
  `ReadWritePaths` of the systemd unit for its configuration directory.
* Authentication shows *unknown*: expected — log in to the CLI as the Orchestrator user; failures appear in the job's
  stderr.
* Copilot CLI refused: requires `acknowledged_unverified = true` and an explicit `argv` locally, and
  `acknowledge_unverified: true` on the execution profile.

## Existing tmux sessions or agent processes reported as conflicts

Informational: in monitoring and hybrid modes the Orchestrator detects existing `tmux` sessions and `claude`/`codex`
processes (read-only) and reports them. It never stops or attaches to them.

## Dashboard errors

| Code | Meaning |
| --- | --- |
| `confirmation_required` | Enabling execution needs `confirm: "ENABLE REMOTE EXECUTION"` |
| `version_conflict` | Reload and retry |
| `builtin_read_only` | Built-in prompt templates cannot be edited; copy one |
| `rule_limit_reached` | At most 50 rules per account |
| `not_available` | A v0.4 function a rule needs is not available in this deployment |
| `recommendation_resolved` / `recommendation_in_progress` | Already applied/dismissed or being applied |
| `invalid_cursor` | Restart paging without the cursor |
