# Claude Code provider

Provider id `claude_code`, command template `claude_code_print`. The adapter is in
`orchestrator/src/pml_orchestrator/providers/claude_code.py`. Flags were checked against the official Claude Code
headless and CLI reference documentation on 2026-12-07 ([verification notes](provider-cli-verification.md)). **No real
Claude Code execution was performed for this release**; the adapter is tested by building and validating argv lists.

## What the Orchestrator runs

```
claude -p --output-format stream-json --verbose [--max-turns N] [--model M] [--allowedTools T1,T2] [--permission-mode acceptEdits] [--max-budget-usd X]
```

* `-p` (print mode, non-interactive). The prompt is written to **stdin**, never placed on the command line.
* `--output-format stream-json --verbose` — the final `result` event provides the summary and, when reported, cost and
  token usage (stored as `usage.provider_reported`).
* `--max-budget-usd X` (v0.5.1) is added when the job's limits carry `max_cost_usd` and `pass_budget_limit` is not
  turned off locally. Claude Code checks it against its **client-side cost estimate**, which can differ from your
  bill, and spend can pass the cap — it is a provider-side brake, not exact monetary enforcement. Needs Claude Code
  2.0.28 or newer (`doctor` warns on older versions).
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
check_auth = false                # true: run 'claude auth status' for heartbeats (cached for an hour)
pass_budget_limit = true          # pass a job's max_cost_usd as --max-budget-usd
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
interactively and sign in, or `claude auth login`, or configure an API key according to the Claude Code
documentation). The Orchestrator never handles these credentials and never reads credential files.

Authentication status comes only from the documented `claude auth status` command (JSON output, exit 0 when logged in,
1 when not; Claude Code 2.1.41 or newer). It runs only when you ask:

```bash
pml-orchestrator doctor --provider claude_code --check-auth
```

or, for heartbeats, with `check_auth = true` (result cached for an hour). Otherwise — and on older versions — the host
reports authentication as **unknown**. Only the exit code and the documented `authMethod` value are used (to tell a
subscription login from API billing); the output is never logged or sent. `claude --version` is used for availability
and version reporting. Neither command starts a prompt.

Note: the probe runs with a minimal environment (`PATH`, `HOME`, `LANG`). If you authenticate through an environment
variable that only the job environment receives, the probe can report "not logged in" while jobs work.

## Live events and usage

While a job runs, each stream-json line is classified (`parse_event`): `system/api_retry`, `permission_denied`,
warning-level `informational` messages and `rate_limit_event` warnings become **warnings**; assistant errors and
rejected rate limits become **errors**; `result` is the **completion**. Token usage is summed from assistant messages
while the job runs (deduplicated by message id) and replaced by the result's `modelUsage` totals at the end. Cost
(`total_cost_usd`) arrives only with the result and is a client-side estimate. See
[provider CLI verification](provider-cli-verification.md).

## Costs

Every job consumes provider usage on the account Claude Code is logged into. In v0.5.1 a job's `max_cost_usd` is passed
as `--max-budget-usd` (an estimate-based cap enforced by Claude Code itself; spend can exceed it) and the reported cost
is shown as an estimate. With a subscription login the reported figure does not correspond to a per-job charge. Keep
using the provider's own spending limits and keep `max_turns` low.
