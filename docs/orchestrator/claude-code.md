# Claude Code provider

Provider id `claude_code`, command template `claude_code_print`. The adapter is in
`orchestrator/src/pml_orchestrator/providers/claude_code.py`. Flags were checked against the official Claude Code
headless and CLI reference documentation on 2026-12-07 ([verification notes](provider-cli-verification.md)). **No real
Claude Code execution was performed for this release**; the adapter is tested by building and validating argv lists.

## What the Orchestrator runs

```
claude -p --output-format stream-json --verbose [--max-turns N] [--model M] [--allowedTools T1,T2] [--permission-mode acceptEdits]
```

* `-p` (print mode, non-interactive). The prompt is written to **stdin**, never placed on the command line.
* `--output-format stream-json --verbose` — the final `result` event provides the summary and, when reported, cost and
  token usage (stored as `usage.provider_reported`).
* `--max-turns`, `--model`, `--allowedTools` come from the job's execution profile and are accepted only if the local
  configuration allows them.
* `--permission-mode acceptEdits` is added **only** when `permission_mode = "acceptEdits"` is set locally; otherwise
  no permission-mode flag is passed and Claude Code uses its default permission behaviour.
* `--dangerously-skip-permissions` and `--permission-mode bypassPermissions` are **never** used. They cannot be
  configured: the local configuration accepts only `default` or `acceptEdits`, and any argv containing a known bypass
  option is refused.

The process runs with `shell=False` in its own process group, `cwd` = the job's worktree, and a minimal environment
(see [security](security.md)).

## Local configuration

```toml
[providers.claude_code]
enabled = true
binary = "claude"                 # or an absolute path
allowed_models = []               # model names a job may request; empty = provider default only
allowed_tools = ["Read", "Edit", "Write", "Glob", "Grep"]   # tools a job may pre-approve with --allowedTools
permission_mode = "default"       # "default" (flag omitted) or "acceptEdits"
max_turns_limit = 50
```

Model names are whatever your Claude Code installation accepts; this documentation deliberately names none. Leave
`allowed_models` empty to always use the provider default.

### About tools and permissions

In print mode, tools that are neither pre-approved nor allowed by your Claude Code settings are refused rather than
prompted. Pre-approving a broad shell tool lets the agent run arbitrary commands inside the worktree (and anywhere the
user can reach). Prefer read/edit tools and narrowly scoped command patterns, and keep project or user settings
(`.claude/settings.json`) restrictive. Repository content can contain its own Claude Code settings; review those in
repositories you let agents work on.

## Dashboard side

1. **Agents → Execution profiles → New**: provider *Claude Code*, template `claude_code_print`, parameters `model`
   (optional), `max_turns`, `allowed_tools` (each must also be allowed locally), environment allowlist (names only),
   duration and output limits.
2. **Agents → Agent profiles → New**: role, projects, repositories, optional host, that execution profile, approval
   policy.
3. Allow `claude_code` in the project's execution policy.

## Authentication

Log in to Claude Code on the host as the Orchestrator user before enabling the provider (run `claude` once
interactively, or configure an API key in that user's environment/settings according to the Claude Code
documentation). The Orchestrator never handles these credentials. No documented non-interactive authentication check
was confirmed, so the host reports authentication as **unknown**; a missing login shows up as a failed job.

`claude --version` is used for availability and version reporting.

## Costs

Every job consumes provider usage on the account Claude Code is logged into. `max_cost_usd` on agent profiles is
recorded but not enforced in v0.5. Use the provider's own spending limits and keep `max_turns` low.
