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
* `--json` — JSONL events on stdout; the last agent message becomes the summary and `turn.completed` usage
  (input, cached input and output tokens) is stored as `usage.provider_reported`.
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
```

## Dashboard side

Execution profile: provider *Codex*, template `codex_exec`, parameters `model` (optional) and `sandbox`
(`read-only` or `workspace-write`). Allow `codex` in the project's execution policy.

## Authentication and limits

Log in with the Codex CLI as the Orchestrator user before enabling the provider. Authentication status is reported
as unknown. The `workspace-write` sandbox limits file writes to the workspace, but its network and read behaviour are
defined by Codex, not by Midnight Labs; review its documentation. Use provider spending limits.

## GitHub Copilot CLI (unverified)

Provider id `copilot_cli`, template `copilot_prompt`. The official documentation could not be verified, so:

* the website requires `acknowledge_unverified: true` on the execution profile;
* the host refuses the provider unless `acknowledged_unverified = true` **and** an explicit `argv` template are set;
* the argv is entirely your local configuration, with placeholders `{prompt_file}`, `{worktree}` and `{model}` only;
  bypass options are refused.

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
