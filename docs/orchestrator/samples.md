# Sample configurations and prompt templates

Optional examples modelled on three development projects. **Every value is fake** (`example.invalid` URLs,
`example-org`/`example-studio` repositories, `/home/demo` paths, made-up ids such as `agp_01jexample…`). Nothing here is
built into the application or seeded into any account; copy what you need and replace the values. No model names
are configured anywhere: jobs use each provider's default model unless you list allowed models yourself.

Files are in `docs/orchestrator/samples/`:

| File | What it is | Checked with |
| --- | --- | --- |
| `simulated-demo.config.toml` | PJS Midnight Labs demo host, **simulated provider only**, managed mode, 2 slots | Orchestrator configuration parser |
| `learning-adventure-island.config.toml` | Learning Adventure Island studio host, **hybrid** mode, four repositories (game engine, asset engine, AI engine, adventures), Claude Code and Codex, four registered agent profiles | Orchestrator configuration parser |
| `pjsstocks.config.toml` | PJSStocks host, **managed** mode, backend and frontend repositories, Codex and Claude Code (`acceptEdits` as an explicit owner choice), a fixtures variable on the allowlist | Orchestrator configuration parser |
| `execution-profiles.json` | `POST /v1/execution-profiles` bodies: simulated success/slow, Claude Code edit profile, Codex workspace-write and read-only review | Backend execution-profile validator |
| `agent-profiles.json` | `{project, request}` pairs; each `request` is a `POST /v1/agent-profiles` body for the three projects (game, asset and AI engine developers, QA engineer; backend, frontend and release reviewer; a simulated developer) | Shape only: replace `project_ids` and `execution_profile_id` with your real ids |
| `prompt-templates.json` | `POST /v1/prompt-templates` bodies: adventure feature, QA defect correction, data integration, release preparation, simulated demo | Backend placeholder validator |
| `rules.json` | `POST /v1/rules` bodies: recommend code review on PR, notify on job failure, flag jobs on host offline, recommend corrective task, re-evaluate blocked tasks | Backend rule catalogue validator |
| `job-assignment.simulated.json` | A `JobAssignment` as a host receives it (correct `prompt_hash`) for `pml-orchestrator dry-run` | Orchestrator local assignment checks against `simulated-demo.config.toml` |

## Walkthrough: a simulated end-to-end demo

1. Create a project *PJS Midnight Labs demo* and a requirement and task with acceptance criteria (v0.4).
2. Install the Orchestrator, adapt `simulated-demo.config.toml` (your API URL, a real clone path and remote), and
   register the host.
3. Create the *Simulated success* execution profile and the *Simulated developer* agent profile.
4. Enable remote execution for the account, the project (allowed repository and provider `simulated`) and the host.
5. Create a job from the task with the *Midnight Labs simulated demo* template, review and approve the prompt,
   dispatch it. The host claims it, creates a worktree on `pml/<task-key>`, the simulated agent writes output (and a
   commit with `write_commit = true`) and the job completes. The task's history shows the agent's report; the task is
   **not** completed until you verify it with evidence.
6. Repeat with *Simulated slow* and cancel it, or stop the service while it runs to see *Recovery Required*.

## Cross-system traceability in the examples

* **Learning Adventure Island** — requirement *Adventure progress is saved* → tasks for the game engine (save system)
  and adventures (checkpoint triggers) assigned to the engine and adventure agents → jobs → pull requests found by the
  GitHub integration → QA test cases in a plan → a failed case raises a defect → corrective task assigned to the QA
  engineer profile with the *LAI QA defect correction* template → retest → verification by a person.
* **PJSStocks** — requirement *Daily price import* → backend task with the *data integration* template (fixtures
  only, no live API keys) → frontend task for the chart → automated test results from CI → milestone release readiness
  → release reviewer job in read-only mode with the *release preparation* template.
* **PJS Midnight Labs** — requirements and tasks for the platform itself → simulated remote agents → owner QA plans
  QA-V05-01 … 07 ([owner QA test plans](owner-qa-plans.md)).

## Dry run

```bash
pml-orchestrator --config docs/orchestrator/samples/simulated-demo.config.toml validate
pml-orchestrator --config <your adapted config> dry-run docs/orchestrator/samples/job-assignment.simulated.json
```

The dry run needs the configured repository to exist locally; it prints the argv, environment variable names,
worktree steps and prompt delivery without running anything.
