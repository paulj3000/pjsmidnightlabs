# Provider CLIs — verified 2026-12-07
## Claude Code (code.claude.com/docs/en/headless, /cli-reference)
- Non-interactive: `claude -p "<prompt>"` (prompt may also come via stdin).
- `--output-format text|json|stream-json` (json includes result, session_id, total_cost_usd, usage). `--json-schema` for structured output.
- `--allowedTools "Read,Edit,Bash(...)"` auto-approves listed tools; `--disallowedTools` deny rules.
- `--permission-mode default|plan|acceptEdits|auto|bypassPermissions...`; `--dangerously-skip-permissions` == bypassPermissions — NEVER enabled automatically.
- `--max-turns N` (print mode), `--max-budget-usd X`, `--model`, `--append-system-prompt`, `--add-dir`, `--settings`, `--bare` (uses ANTHROPIC_API_KEY, no OAuth/keychain).
- Version: `claude --version`. Auth status: no dedicated documented non-interactive check confirmed here → treat as "unknown until first run".
## OpenAI Codex CLI (github.com/openai/codex source: codex-rs/exec/src/cli.rs, utils/cli/src/shared_options.rs)
- Non-interactive: `codex exec [PROMPT|-]` (prompt from stdin with `-`).
- `--json` prints events to stdout as JSONL; `--output-last-message FILE`; `--output-schema FILE`.
- `-m/--model`, `-s/--sandbox read-only|workspace-write|danger-full-access` (default read-only; we use workspace-write, never danger-full-access), `-C/--cd DIR`, `--add-dir DIR`, `--skip-git-repo-check`, `--ephemeral`, `-p/--profile`.
- Dangerous flag exists: `--dangerously-bypass-approvals-and-sandbox` — NEVER used.
- developers.openai.com docs were not reachable from this environment (403); flags verified from source only.
## GitHub Copilot CLI
- docs.github.com not reachable (403). NOT verified → adapter shipped as disabled/experimental "unverified" with configurable command template requiring explicit owner configuration.
