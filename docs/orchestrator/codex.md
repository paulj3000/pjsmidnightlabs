# OpenAI Codex CLI provider

Provider id `codex`, command template `codex_exec`. Adapter: `orchestrator/src/pml_orchestrator/providers/codex.py`.
Flags were verified from the Codex CLI source code (`codex-rs/exec/src/cli.rs` and shared options) on 2026-12-07; the
documentation website was not reachable from the build environment ([verification notes](provider-cli-verification.md)).
**No real Codex execution was performed for this release.**

## What the Orchestrator runs

```
codex exec - --json --sandbox workspace-write -C <worktree> [--model M]
```

* `exec -` — non-interactive; the prompt is read from **stdin**.
* `--json` — JSONL events on stdout; the last agent message becomes the summary and the last `turn.completed` usage
  (thread totals: input, cached input, output and reasoning tokens) is stored as `usage.provider_reported`. Codex
  reports tokens, never cost.
* `--sandbox` — `workspace-write` by default; `read-only` if the execution profile asks for it and the local
  configuration allows it. **`danger-full-access` is never accepted.**
* `-C <worktree>` — the job's worktree.
* `--dangerously-bypass-approvals-and-sandbox` is **never** used and cannot be configured.

## Local configuration

```toml
[providers.codex]
enabled = true
binary = "codex"
allowed_models = []                       # empty = provider default only
allowed_sandboxes = ["workspace-write"]   # "read-only" and/or "workspace-write"
check_auth = false                        # true: run 'codex login status' for heartbeats (cached for an hour)
```

## Live events (v0.5.1)

Each `--json` line is classified for the runtime watchdog (`parse_event`), following the event schema of the
open-source CLI (the documentation site was not reachable — see [verification](provider-cli-verification.md)):

| Event | Kind |
| --- | --- |
| `thread.started`, `turn.started`, `item.started`, `item.updated`, most `item.completed` | progress |
| `item.completed` with `item.type = "error"` (configuration warnings, deprecations, model reroutes) | warning |
| `item.completed` `command_execution` with `status = "declined"` | warning |
| `error` (stream error; the turn may continue) | error |
| `turn.failed` | error (final) |
| `turn.completed` | completion, with token usage |

Usage is only known at the end of a turn, so token limits cannot stop a Codex job mid-turn.

## Dashboard side

Execution profile: provider *Codex*, template `codex_exec`, parameters `model` (optional) and `sandbox`
(`read-only` or `workspace-write`). Allow `codex` in the project's execution policy.

## Authentication and limits

Log in with the Codex CLI as the Orchestrator user before enabling the provider. Authentication status is checked
only on request (`pml-orchestrator doctor --provider codex --check-auth`, or `check_auth = true`) with
`codex login status`: exit 0 → authenticated, exit 1 with "Not logged in" → unauthenticated, anything else → unknown.
Its output can contain a masked API key or an account e-mail, so only the exit code and a fixed leading phrase are
used; nothing is logged or sent. This behaviour was verified from the CLI source, not from documentation. The `workspace-write` sandbox limits file writes to the workspace, but its network and read behaviour are
defined by Codex, not by Midnight Labs; review its documentation. Use provider spending limits.

## GitHub Copilot CLI (unverified)

Provider id `copilot_cli`, template `copilot_prompt`. The official documentation could not be verified, so:

* the website requires `acknowledge_unverified: true` on the execution profile;
* the host refuses the provider unless `acknowledged_unverified = true` **and** an explicit `argv` template are set;
* the argv is entirely your local configuration, with placeholders `{prompt_file}`, `{worktree}` and `{model}` only;
  `--allow-all`, `--allow-all-tools`, `--allow-all-paths`, `--allow-all-urls` and `--yolo` are refused;
* authentication is always reported as unknown and usage/cost are not parsed.

```toml
[providers.copilot_cli]
enabled = false                    # opt in deliberately
acknowledged_unverified = false
# argv = ["/usr/local/bin/<copilot-binary>", "<flags you verified>", "{prompt_file}"]
prompt_via = "file"
```

Check the flags against the version you installed before enabling it. No compatibility is claimed.

## Custom local adapters

For an in-house agent, define a fixed command in `[custom_adapters.<name>]` and bind it to an agent profile in
`[agents.<agent_profile_id>] custom_adapter = "<name>"`. The website only selects the `custom_local` template; which
program runs is decided locally.
