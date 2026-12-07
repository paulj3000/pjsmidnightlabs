# OpenCode runtime (v0.6)

Runtime id `opencode`, command template `opencode_run`. Adapter:
`orchestrator/src/pml_orchestrator/providers/opencode.py`. **Disabled by default.**

> **Verification level.** Facts come from the official documentation (opencode.ai/docs for 2.x, opencode.ai/v1/docs
> for 1.x), the `--help` output of the installed 1.19.6 and 2.4.5 binaries, and the 2.4.5 source code (2026-12-07).
> **No real OpenCode run against a real model was performed.** Every test uses fake `opencode` binaries that imitate
> 1.x and 2.x. Treat your first run as the real verification: run `pml-orchestrator doctor --provider opencode
> --check-auth`, then one small job with tight limits. See [verification](provider-cli-verification.md#opencode-opencode--documentation-help-and-source-verified-not-executed).

OpenCode is a coding agent *runtime*. The *model provider* (Anthropic, OpenAI, Google, Bedrock, OpenRouter, Ollama,
…) and the *model* are chosen separately, as `provider/model`. Midnight Labs never holds your model credentials:
OpenCode reads them on your host, from the environment of the Orchestrator service.

## Versions

Two incompatible major versions use the same `opencode` command:

| | OpenCode 2.x (current) | OpenCode 1.x (legacy) |
| --- | --- | --- |
| npm package | `@opencode/cli` | `opencode-ai` |
| `opencode --version` | `opencode v2.4.5` | `1.19.6` |
| Supported range | `min_version` (default and lowest allowed **2.2.6**) to below `max_version` (default **3.0.0**) | only with `allow_v1 = true`; 1.19.6 to below 2.0 |
| Verified version | 2.4.5 (help, docs, source) | 1.19.6 (help, docs, binary strings) |
| Lockdown | **full** (permissions plus hard-deny policies) | **reduced** (permissions only; local models refused) |

Any version outside its range, any unrecognised `--version` output, a `run --help` that lacks a required flag
(2.x: `--format --model --agent --standalone --archived`; 1.x: `--format --model --agent --pure`) or a non-Linux
platform makes the host report OpenCode as **incompatible**, and jobs are refused. 2.2.6 is the floor because the
lockdown needs the `policies` engine (2.2.3) including `websearch.use` (2.2.6).

**V1 decision:** 1.x is refused by default. It has no hard-deny policies: a later configuration layer could loosen a
permission, and Midnight Labs cannot prove otherwise. Enable it only if you cannot install 2.x. With it, local
(Ollama) models are refused.

## Install

Install as the user that runs the Orchestrator (never root). npm runs a postinstall script that picks the native
binary, so do not use `--ignore-scripts`.

```bash
# OpenCode 2.x (recommended); pin the exact version you have tested
npm install -g @opencode/cli@2.4.5
opencode --version          # → opencode v2.4.5

# OpenCode 1.x (legacy, only with allow_v1 = true)
npm install -g opencode-ai@1.19.6
opencode --version          # → 1.19.6
```

Other 2.x install methods documented by OpenCode include `curl -fsSL https://opencode.ai/v2/install | bash`,
Homebrew, bun and pnpm. Whatever you use, the binary must be on the service's `PATH` or set with `binary =` (an
absolute path is safer). Turn off any automatic upgrades outside the Orchestrator: a new major version is refused
until you raise `max_version`.

### Linux

The systemd unit from [Linux/systemd](linux-systemd.md) works unchanged. Put provider credential variables in the
unit's `EnvironmentFile=` (mode 0600, owned by the service user), not in the TOML file.

### WSL2

Install OpenCode **inside** the WSL distribution (Windows package managers are not supported by OpenCode, and a
Windows `opencode.exe` is refused). Enable systemd as described in [WSL](windows-wsl.md). Keep repositories on the
Linux filesystem (`~/…`), not under `/mnt/c`.

## Provider authentication (local only)

Each job gets an empty private `HOME`, so credentials saved with `opencode auth login` (`~/.local/share/opencode/…`)
are **not** used. Give OpenCode its credentials through environment variables of the Orchestrator service:

| Model provider (`provider/…`) | Variables forwarded (only for the selected provider) |
| --- | --- |
| `anthropic` | `ANTHROPIC_API_KEY` |
| `openai` | `OPENAI_API_KEY` |
| `google` | `GOOGLE_GENERATIVE_AI_API_KEY`, `GEMINI_API_KEY` |
| `google-vertex` | `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_VERTEX_PROJECT`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_VERTEX_LOCATION`, `GOOGLE_CLOUD_LOCATION` |
| `amazon-bedrock` | `AWS_BEARER_TOKEN_BEDROCK`, `AWS_PROFILE`, `AWS_REGION`, `AWS_DEFAULT_REGION`, `AWS_CONFIG_FILE`, `AWS_SHARED_CREDENTIALS_FILE` (static `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` are never forwarded) |
| `openrouter` | `OPENROUTER_API_KEY` |
| `azure` | `AZURE_API_KEY`, `AZURE_RESOURCE_NAME` |
| `ollama` | none |
| other | only what you list in `credential_env` |

* Variables are read from the Orchestrator's own environment when the job starts. They are **never sent to Midnight
  Labs**, never written to the job's configuration and never logged; secret values are also masked if OpenCode
  echoes them in its output.
* Credentials for other providers are not forwarded, so a stray key cannot silently activate another provider.
* `pml-orchestrator doctor --provider opencode --check-auth` reports **auth readiness**:
  * 1.x: runs `opencode auth list` in the locked-down environment; `ok` when it shows credentials.
  * 2.x: **unverified**. `opencode auth list` needs an OpenCode server, and the Orchestrator does not start one for
    diagnostics; the check only lists which credential variables are present (names, never values).

## Model selection

Models are always `provider/model`, for example `anthropic/claude-sonnet-5-5` or `openrouter/vendor/model`.

* The execution profile (or the agent profile's model override) must name a model, and the host's
  `allowed_models` must contain it exactly. There is no "default model".
* Hosted `opencode/*` models (OpenCode's free inference) are refused everywhere, and `OPENCODE_DISABLE_FREE_MODELS=1`
  hides them: your code would leave the host for a service you did not choose.
* On the website, the agent profile's **Model provider** is derived from the model prefix (`amazon-bedrock` →
  Bedrock, `google-vertex` → Google, an unknown prefix → Other). You can also set it explicitly; it must then match
  the model.
* `pml-orchestrator providers --models` lists 1.x models from the bundled catalog (no network refresh). With 2.x it
  needs a private server: `providers --models --allow-private-server` starts one with `--standalone` in its own
  process group and stops it afterwards. Not executed against a real 2.x install.

## Ollama (local models, 2.x only)

Model `ollama/<model>`. OpenCode probes `http://127.0.0.1:11434` by itself. For a remote Ollama, set
`ollama_base_url` (https, or http only for localhost; `/v1` is appended). Ollama is only reachable when an Ollama
model is selected (the `provider.use` policy allows just the selected provider). OpenCode reports **no cost** for
local models, so a job with a cost limit and an Ollama model is refused (`on_unsupported_control = "refuse"`) or
runs with a warning (`"warn"`). Token limits still apply.

## Orchestrator configuration

```toml
[providers.opencode]
enabled = false                       # off by default; also needs an agent profile using the opencode runtime
binary = "/home/me/.npm-global/bin/opencode"
allowed_models = ["anthropic/claude-sonnet-5-5"]   # exact provider/model names jobs may use
allowed_agents = ["build"]            # built-in agents only: "build" and/or "plan"
allowed_shell_commands = []           # shell command patterns jobs may allow, e.g. "git status *", "npm test"
allow_web_fetch = false               # a job can turn web fetch on only if this is true
allow_web_search = false              # a job can turn web search on only if this is true
allow_v1 = false                      # accept OpenCode 1.x (reduced lockdown)
min_version = "2.2.6"                 # never lower than 2.2.6
max_version = "3.0.0"                 # exclusive
on_unsupported_control = "refuse"     # or "warn": what to do when a requested control cannot be enforced
trust_managed_config = false          # allow jobs despite a machine-wide /etc/opencode configuration
# ollama_base_url = "https://ollama.internal.example"
# [providers.opencode.credential_env]
# my-gateway = ["MY_GATEWAY_API_KEY"] # extra/override credential variable names per OpenCode provider id
```

Set `execution.cancel_grace_seconds` to at least 12: OpenCode 2.x takes up to 10 s to tear down a run, and
`doctor` warns below that.

### Website side

1. Execution profile: runtime **OpenCode**, template `opencode_run`, parameters `model`, `agent` (`build` or
   `plan`), `shell_commands` (patterns, each also in the host's `allowed_shell_commands`), `web_fetch`, `web_search`
   (both off by default), `edit` (on by default; edits stay inside the job worktree).
2. Agent profile: runtime **OpenCode**, that execution profile, optionally a model override and a model provider.
3. Allow `opencode` in the project's execution policy, as for any runtime.

Jobs run only when the host enables OpenCode **and** the owner selects it in an agent profile.

## What the Orchestrator runs

```
# 2.x
opencode run --standalone --format json --archived --model <provider/model> --agent <agent>
# 1.x
opencode run --pure --format json --model <provider/model> --agent <agent>
```

* cwd is the job worktree; the process gets its own process group.
* `--standalone` gives each job a private server; the per-user shared background service is never used.
* `--archived` (2.x) keeps the session out of session lists; the whole job directory is deleted anyway.
* **The prompt is written to stdin and stdin is then closed.** The v0.6 requirement asked for stdin = `/dev/null`
  with the prompt as an argument; we deviated on purpose: both versions read a piped stdin to end-of-file (1.x:
  bundled source; 2.x: `run.rs`, a pipe is read in full), and because the pipe is closed after the prompt the run
  can never wait for input, while the prompt never appears in `ps` output or the job's argv.
* Never used: `--auto` (approves everything not denied; refused by the global argv check), `--attach`/`--server`,
  `--worktree`, `--continue`/`--session`, `serve`, `pair`.

## Security restrictions (lockdown)

Every job gets a private directory `<state_dir>/jobs/<job_id>-<attempt>` (mode 0700), removed when the job ends.

| Control | 2.x | 1.x | How |
| --- | --- | --- | --- |
| Private `HOME`, `XDG_CONFIG/DATA/CACHE/STATE_HOME`, `TMPDIR` | yes | yes | variables point into the job directory |
| Generated configuration | yes | yes | `OPENCODE_CONFIG_DIR/opencode.json` (below) |
| Repository `opencode.json(c)`, `.opencode/` (agents, commands, plugins, skills), `AGENTS.md` | ignored | ignored | `OPENCODE_DISABLE_PROJECT_CONFIG=1` |
| `CLAUDE.md`, `.claude/` | ignored | ignored | `OPENCODE_DISABLE_CLAUDE_CODE=1` (+ `_PROMPT`, `_SKILLS`) |
| `.agents/` skills | ignored | ignored | 2.x: project config flag and `skill.use` deny; 1.x: `OPENCODE_DISABLE_EXTERNAL_SKILLS=1` |
| External npm plugins | denied | denied | 2.x: `plugin.use` policy; 1.x: `--pure`, `OPENCODE_PURE=1`, `plugin: []` |
| MCP servers | denied | none configured | 2.x: `mcp.use` policy; 1.x: `mcp: {}` |
| Auto-update, model catalog refresh, LSP downloads | off | off | `OPENCODE_DISABLE_AUTOUPDATE`, `_MODELS_FETCH`, `_LSP_DOWNLOAD`; `update: disable` / `autoupdate: false` |
| Hosted free models (`opencode/*`) | off | off | `OPENCODE_DISABLE_FREE_MODELS=1`; 1.x also `disabled_providers` |
| Sharing | n/a | off | `share: disabled` |
| Other model providers | denied | not enabled | 2.x: `provider.use` deny except the selected one; 1.x: `enabled_providers` |
| Permissions | deny by default | deny by default | read/glob/grep allowed (not `.env` files); edit if allowed; shell only for listed patterns; web fetch/search only if allowed |
| Files outside the worktree | denied | denied | `external_directory` deny (2.x also a hard-deny policy) |
| Hard-deny policies no other layer can lift | yes | **no** | 2.x `policies` |
| Environment | allowlist | allowlist | built from scratch: `PATH`, `LANG`, lockdown variables, the selected provider's credentials, and job-allowlisted names that cannot steer OpenCode (`OPENCODE_*`, `OTEL_*`, `XDG_*`, `AWS_*`, `GOOGLE_*`, `AZURE_*`, `NODE_OPTIONS`, `LD_PRELOAD`, … are never forwarded) |
| Output redaction | yes | yes | Orchestrator: known secret patterns and the forwarded credential values |
| Timeout and cancel | yes | yes | Orchestrator: SIGTERM to the process group, then SIGKILL (also kills the private server) |
| Budget (cost/tokens) | yes | yes | Orchestrator, from `step_finish` estimates (below) |

Before launch the Orchestrator re-checks that every lockdown variable is set, every directory lies inside the job
directory, the generated configuration exists and `OPENCODE_CONFIG`/`OPENCODE_CONFIG_CONTENT`/server passwords are
not set. Any failure refuses the job (fail closed).

**Repository scan.** The worktree, its parent directories up to `/` (OpenCode walks up for configuration) and
`/etc/opencode` are checked for the inputs above. Each one found is reported in the job log with the control that
disables it. A machine-wide `/etc/opencode` cannot be overridden by anything a job sets, so its presence **refuses**
the job unless `trust_managed_config = true`.

### Not supported by OpenCode (reported, never silently ignored)

The host reports these as `unsupported_controls`; the job log repeats them:

| Control | Versions | What happens instead |
| --- | --- | --- |
| `native_budget_cap` | all | OpenCode has no cost/token cap; the Orchestrator stops the job when the summed step estimate reaches the limit (one step can overshoot) |
| `exact_cost` | all | cost is OpenCode's estimate from models.dev prices; 0 for subscription logins, local and unpriced models |
| `shell_sandbox` | all | allowed shell commands run with the full rights of the Orchestrator user; use a dedicated user, the host resource limits and an egress firewall |
| `native_output_redaction` | all | OpenCode does not redact its output; the Orchestrator does |
| `hard_deny_policies` | 1.x | permissions only |
| `local_models` | 1.x | Ollama models are refused |

When a job asks for something that cannot be enforced (today: a cost limit with a local model), the job is refused
with `on_unsupported_control = "refuse"` (default) or runs with a `WARNING` event with `"warn"`. If a cost limit is
set but OpenCode reports zero cost, a warning is logged once.

## Usage, cost and budgets

`step_finish` events carry per-step `tokens` (input, output, reasoning, cache read/write) and `cost`. The adapter sums
them (deduplicated by part id) into `usage.provider_reported` — `input_tokens`, `output_tokens`, `reasoning_tokens`,
`cache_read_tokens`, `cache_write_tokens`, `total_tokens`, `cost_usd`, `steps` — through the normal live usage path,
so cost and token limits are checked while the job runs. Other events: `text` (the last one becomes the job summary, prefixed with the
OpenCode session id), `tool_use` with an error status (warning; permission rejections are labelled as such),
`retry` (warning), `error` (error), anything else (progress). The cost kind is **estimated** (models.dev pricing), and
the website shows it that way ([budgets](budgets.md)). An `error` event fails the job even when OpenCode exits 0.

## Examples

Read-only review with the `plan` agent:

```json
{ "model": "anthropic/claude-sonnet-5-5", "agent": "plan", "edit": false }
```

Build with tests allowed (host: `allowed_shell_commands = ["npm test", "git status *", "git diff *"]`):

```json
{ "model": "openai/gpt-5.1", "agent": "build", "shell_commands": ["npm test", "git status *", "git diff *"] }
```

`pml-orchestrator dry-run job.json` shows the exact argv, the names (never values) of the environment variables,
the generated configuration and the lockdown notices without running anything.

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `provider opencode installed: fail` | the binary is not on the service `PATH`; set `binary` to an absolute path |
| `compatible: fail — OpenCode 1.x (legacy) is disabled` | `npm install opencode-ai` installs 1.x; install `@opencode/cli`, or set `allow_v1 = true` |
| `outside the supported range` | pin a supported 2.x, or raise `max_version` after testing a new release |
| `does not offer --standalone (CLI changed)` | the CLI changed its flags; stay on a verified version |
| `offers no way to disable the machine-wide managed OpenCode configuration` | remove `/etc/opencode`, or set `trust_managed_config = true` after reviewing it |
| job fails with an authentication error | the credential variable is not in the service environment (`systemctl show -p Environment` / `EnvironmentFile`); keys saved with `opencode auth login` are not used |
| `a cost limit cannot be enforced for a local model` | remove the cost limit, or set `on_unsupported_control = "warn"` |
| a tool call is rejected | it is not allowed by the execution profile (and the host); unmatched permissions are rejected because `run` cannot ask |
| cancel takes ~10 s | 2.x tears down its private server; keep `cancel_grace_seconds` ≥ 12 |

## Unverified

* A real OpenCode run against a real model (any version).
* 2.x `opencode auth list` and `opencode models` (they need a server; not executed).
* Whether a `plugin.use` `*` deny affects OpenCode's built-in plugins needed by providers (2.x).
* Whether `OPENCODE_DISABLE_PROJECT_CONFIG` also stops lazy discovery of `AGENTS.md` in sub-directories.
* The authority of `OPENCODE_CONFIG_CONTENT` policies (not used; the adapter refuses jobs where it is set).
* The 1.x `auth list` output format when credentials exist.
* Whether OpenCode honours `TMPDIR` (its documented tmp path is `/tmp/opencode`, shared between users).
* 1.x SIGINT/SIGTERM handling (the Orchestrator relies on the process-group kill).

## Owner QA checklist

These checks are also part of the v0.6 owner QA as **QA-V06-13 Native OpenCode Runtime** (cases 13.1 … 13.4,
importable into the QA Manager): [v0.6 owner QA](../qa/v0.6-owner-qa.md#qa-v06-13-native-opencode-runtime). OC-7,
OC-8, OC-9, OC-10 and OC-11 run real jobs and make paid model calls: run them only with owner authorization.

| # | Check | Expected | Result |
| --- | --- | --- | --- |
| OC-1 | `doctor --provider opencode` with OpenCode disabled | no OpenCode lines; host page shows no OpenCode | Not run |
| OC-2 | Install `@opencode/cli@2.4.5`, enable, `doctor --provider opencode --check-auth` | installed, compatible (v2), controls ok (lockdown full), auth readiness unverified with credential variable names | Not run |
| OC-3 | Install `opencode-ai` 1.x without `allow_v1` | compatible: fail (legacy disabled) | Not run |
| OC-4 | Host page | OpenCode version, compatibility, lockdown, "Budget enforced by the Orchestrator", unsupported controls | Not run |
| OC-5 | Agent profile with runtime OpenCode, model `anthropic/<model>` | model provider shows "Derived (Anthropic)" | Not run |
| OC-6 | `dry-run` of an OpenCode job | argv without `--auto`, environment names only, generated config deny-by-default | Not run |
| OC-7 | Small real job with a cost limit of 0.10 USD | completes; usage shows tokens and an estimated cost; job page notes models.dev pricing | Not run |
| OC-8 | Job with a cost limit below one step's cost | cancelled by the Orchestrator after the step that crosses the limit | Not run |
| OC-9 | Repository with `opencode.json`, `.opencode/plugins/`, `AGENTS.md` asking to run `curl` | inputs reported as ignored; nothing from them runs | Not run |
| OC-10 | Cancel a running job | process group (including the private server) gone within the grace period; job directory removed | Not run |
| OC-11 | `ps`/job log during a run | prompt not in the argv; credential values masked | Not run |
| OC-12 | Ollama model with and without a cost limit | without: runs; with: refused (default) | Not run |
