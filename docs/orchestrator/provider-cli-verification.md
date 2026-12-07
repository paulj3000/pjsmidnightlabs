# Provider CLI verification (v0.5.1)

What the provider adapters rely on, where each fact came from, and what was **not** verified. Last checked
2026-12-07. **No real provider CLI was executed for this release** — not Claude Code, not Codex, not Copilot CLI.
Every parser and probe is tested with synthetic output written from the documentation or source listed below, and
with fake executables. Treat the first real run on your host as the real verification (`pml-orchestrator doctor
--check-auth`, then one small job with tight limits).

## Sources

| Source | Status |
| --- | --- |
| `https://code.claude.com/docs/en/cli-reference` | read |
| `https://code.claude.com/docs/en/headless` | read |
| `https://code.claude.com/docs/en/agent-sdk/typescript.md` (message types: `SDKResultMessage`, `SDKAssistantMessage`, `SDKSystemMessage`, `SDKPermissionDeniedMessage`, `SDKRateLimitEvent`, `ModelUsage`) | read |
| `https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md` (official changelog; versions in which `claude auth status` and `--max-budget-usd` appeared) | read |
| `https://developers.openai.com/codex/noninteractive` (Codex non-interactive docs) | **blocked** (not reachable from the verification environment) |
| `openai/codex` source on GitHub (raw): `codex-rs/exec/src/exec_events.rs`, `codex-rs/exec/src/event_processor_with_jsonl_output.rs`, `codex-rs/exec/src/cli.rs`, `codex-rs/cli/src/main.rs`, `codex-rs/cli/src/login.rs` | read (source, not documentation) |
| `https://docs.github.com/en/copilot/...` (Copilot CLI docs) | **blocked** |
| `github/copilot-cli` on GitHub (raw): `README.md`, `changelog.md` | read (vendor repository, not the documentation site) |

## Claude Code (`claude_code`) — documentation-verified

| Fact | Source | Used for |
| --- | --- | --- |
| `claude -p` print mode; prompt via stdin | headless | job command |
| `--output-format stream-json`; the docs pair it with `--verbose` in every print-mode example (the CLI reference does not state it is required, so `--verbose` is always passed — unchanged from v0.5) | headless, cli-reference | job command |
| `claude auth status` prints JSON, exit **0 when logged in, 1 when not**; `authMethod` ∈ `none, claude.ai, oauth_token, api_key, api_key_helper, third_party`; added in **2.1.41** (changelog) | cli-reference, changelog | auth status (only on ≥ 2.1.41; exit codes trusted only together with JSON output; output never logged) |
| `result` message: `subtype` (`success`, `error_max_turns`, `error_during_execution`, `error_max_budget_usd`, …), `is_error`, `total_cost_usd`, `usage`, `modelUsage` (per model `inputTokens`, `outputTokens`, `cacheReadInputTokens`, `cacheCreationInputTokens`, `costUSD`) | agent-sdk/typescript | completion + final usage |
| `total_cost_usd` is a **client-side estimate**, not a bill | headless, agent-sdk/typescript | reported as `cost_usd`, labelled an estimate |
| `assistant` messages carry the API `message.usage`; several messages of one API call share `message.id` | agent-sdk/typescript | live token usage (deduplicated by `message.id`) |
| `system/api_retry`, `system/permission_denied`, `system/informational` (`level: warning`), `rate_limit_event` | headless, agent-sdk/typescript | warnings / errors |
| `--max-budget-usd` stops the run when the client-side estimate reaches the cap; spend can pass the cap; added in 2.0.28 | cli-reference, changelog | passed from the job's `limits.max_cost_usd` |
| a `-p` run with no permission host denies tool calls that would prompt | headless | unchanged: no permission flag beyond optional `acceptEdits` |

Never used: `--dangerously-skip-permissions`, `--permission-mode bypassPermissions` (refused in any argv).

## OpenAI Codex CLI (`codex`) — source-verified only

The documentation site was blocked, so these come from the open-source CLI and can change between versions.

| Fact | Source file | Used for |
| --- | --- | --- |
| `codex exec - --json --sandbox workspace-write -C <dir>` | `exec/src/cli.rs` | job command (unchanged) |
| `--json` events: `thread.started`, `turn.started`, `turn.completed {usage}`, `turn.failed {error.message}`, `item.started` / `item.updated` / `item.completed {item}`, `error {message}` | `exec_events.rs` | event classification |
| item types: `agent_message`, `reasoning`, `command_execution` (status `in_progress/completed/failed/declined`), `file_change`, `mcp_tool_call`, `collab_tool_call`, `web_search`, `todo_list`, `error` | `exec_events.rs` | progress; `error` items = warnings |
| configuration warnings, deprecation notices and model reroutes are emitted as completed `error` items | `event_processor_with_jsonl_output.rs` | classified as **warnings** |
| `turn.completed.usage` = thread totals so far (`input_tokens`, `cached_input_tokens`, `cache_write_input_tokens`, `output_tokens`, `reasoning_output_tokens`) | `event_processor_with_jsonl_output.rs` | last value wins (never summed) |
| `codex login status`: exit 0 when credentials exist (`Logged in using ChatGPT`, `API key configured - <masked>`, …), exit 1 with `Not logged in` or on error | `cli/src/login.rs`, `cli/src/main.rs` | auth status — only exit code + fixed leading phrase; output never stored |

Codex reports tokens only, no cost. Never used: `--dangerously-bypass-approvals-and-sandbox`, `danger-full-access`.

## GitHub Copilot CLI (`copilot_cli`) — NOT verified

The documentation site was blocked. The vendor repository's changelog mentions `copilot -p/--prompt`,
`--output-format json` (JSONL), `--allow-tool` / `--deny-tool`, `--silent`, `--no-ask-user`, `--max-ai-credits`,
`copilot login`, and the wholesale-approval options `--allow-all-tools`, `--allow-all-paths`, `--allow-all-urls`,
`--allow-all` / `--yolo`. That is not enough to ship a verified command, so:

* the adapter stays **disabled and unverified**: it runs only with `enabled = true`, `acknowledged_unverified = true`
  and an explicit local `argv` template (and `acknowledge_unverified` on the website's execution profile);
* `--allow-all`, `--allow-all-tools`, `--allow-all-paths`, `--allow-all-urls` and `--yolo` are refused in the
  configuration and again when the command is built;
* authentication is always **unknown** (no non-interactive status command could be verified); usage and cost are not
  parsed; only event types containing `warning`/`error` are classified.

## OpenCode (`opencode`) — documentation, help and source verified; not executed

Added in v0.6 ([OpenCode runtime](opencode.md)). Sources (2026-12-07): official docs `https://opencode.ai/docs/`
(2.x) and `https://opencode.ai/v1/docs/` (1.x) — read; `--help` of `opencode-ai@1.19.6` and `@opencode/cli@2.4.5`
captured as a non-root user with an isolated HOME (fixtures in `orchestrator/tests/fixtures/opencode/`); the 2.4.5
source (tag `v2.4.5`, MIT) and strings of the 1.19.6 binary — read. **No real OpenCode run against a real model was
performed**; tests use fake 1.x/2.x binaries (`orchestrator/tests/fake_opencode.py`).

| Fact | Source | Used for |
| --- | --- | --- |
| `--version` prints `1.19.6` (1.x) or `opencode v2.4.5` (2.x) | help captures | version and flavour detection |
| `run --format json --model provider/model --agent <a>`; 2.x `--standalone` (private server), `--archived`; 1.x `--pure` | help captures, docs | job command; required flags checked in `run --help` |
| a piped stdin is read to EOF as the message | 1.x binary, 2.x `run.rs` | prompt via stdin, then closed |
| `--auto` approves every permission not denied | docs, help | never used; refused by the argv check |
| JSON events: `step_start`, `text`, `tool_use`, `step_finish {part.tokens, part.cost}`, `error` (2.x `error.message`, 1.x `error.data.message` / `error.name`) | 2.x source, 1.x binary | events, usage, failure |
| `cost` is an estimate from the models.dev catalog; 0 for subscription logins, local and unknown models | docs (providers) | cost kind `estimated` |
| no native cost/token cap | docs, source | Orchestrator-side budget |
| `OPENCODE_DISABLE_PROJECT_CONFIG`, `_CLAUDE_CODE`, `_AUTOUPDATE`, `_MODELS_FETCH`, `_FREE_MODELS`, `OPENCODE_CONFIG_DIR`; 1.x `OPENCODE_PURE`, `_DISABLE_EXTERNAL_SKILLS`, `OPENCODE_PERMISSION` | docs, binaries | lockdown |
| 2.x ordered `permissions` and hard-deny `policies` (2.2.3+, `websearch.use` 2.2.6+) | docs, source | deny-by-default config; version floor 2.2.6 |
| `/etc/opencode` managed configuration is the highest layer | docs | job refused unless trusted |
| 2.x tears a run down within 10 s | source | `cancel_grace_seconds` ≥ 12 advice |
| 1.x `auth list` with no credentials prints `0 credentials` | help capture (reconstructed) | auth readiness |

Not executed: 2.x `auth list` and `models` (server-backed). Unverified: see [OpenCode — Unverified](opencode.md#unverified).

## Capability facts

Each provider reports (register + heartbeat, additive `capabilities`; shown on the host page):

| | Claude Code | Codex | Copilot CLI | OpenCode (v0.6) | Simulated | Custom |
| --- | --- | --- | --- | --- | --- | --- |
| auth status | `claude auth status` (opt-in) | `codex login status` (opt-in) | unknown | 1.x `opencode auth list` (opt-in); 2.x unverified | unknown | unknown |
| cost_enforcement | `provider_reported` (estimate; `subscription` when logged in with a claude.ai/OAuth-token login) | `unknown` (`subscription` with a ChatGPT login) | `unknown` | `estimated` (models.dev pricing; budget enforced by the Orchestrator) | `provider_reported` (always 0, simulated) | `unknown` |
| usage_reporting | `tokens_and_cost` | `tokens` | `none` | `tokens_and_cost` | `tokens_and_cost` | `none` |
| live_usage | yes (tokens; cost only with the result) | no (end of turn) | no | yes (per step) | no | no |
| cancellation | `process_group` | `process_group` | `process_group` | `process_group` (includes the private server) | `process_group` | `process_group` |
| resource_isolation | `none` | `provider_sandbox` | `none` | `none` (permissions, no sandbox) | `none` | `none` |
| version compatibility | — | — | — | 2.x 2.2.6 to < 3.0.0 (verified 2.4.5); 1.x 1.19.6 to < 2.0 opt-in | — | — |

OpenCode also reports `compatible`, `runtime_flavor` (`v1`/`v2`), `lockdown` (`full`/`reduced`/`unavailable`),
`budget_enforcement = orchestrator`, `native_budget = false`, `cost_source = catalog_estimate` and
`unsupported_controls`. It is reported only when enabled in the host's configuration.

`execution_available` = installed, enabled locally, and (Copilot) acknowledged with an argv template. Host-level
isolation (systemd scope / rlimits) is reported separately as `resource_enforcement`.

Auth status is checked only when asked: `pml-orchestrator doctor --check-auth` / `providers --check-auth`, or
`check_auth = true` in `[providers.claude_code]` / `[providers.codex]` (heartbeats; result cached for one hour).
Otherwise it is `unknown`. Credential files are never read to infer authentication.

## Event interface for the runtime watchdog

`adapter.parse_event(line)` classifies one stdout line as
`{kind: progress|warning|error|completion|usage, message?, usage?, is_error?, final?}`. `usage` is the cumulative
provider-reported usage so far in the lease-renewal `usage.provider_reported` shape (`input_tokens`, `output_tokens`,
`total_tokens`, `cost_usd`, plus provider-specific token fields). `adapter.usage_callback` (optional) is called with
the new cumulative usage whenever it changes. One adapter instance per job (`adapter_for_job`).
`CommandContext(max_cost_usd=...)` passes a job's cost limit to providers that enforce one themselves (Claude Code).

`total_tokens` for Claude Code = input + output + cache creation + cache read tokens (all tokens processed);
for Codex = input + output (cached input and reasoning output are already included in those).
