# AI agent coordination

Four AI features help coordinate development agents. All of them are analyses: they read tenant-scoped, redacted
context, return schema-validated output with evidence references, and turn proposed actions into **pending**
recommendations. None of them assigns, dispatches, approves or cancels anything by itself. Run them from the
[Command Center](command-center.md) or `POST /v1/ai/runs`.

Agent profiles keep the **coding-agent runtime** (Claude Code, Codex, OpenCode, …) separate from the **model
provider** (Anthropic, OpenAI, …) since v0.6; the features see both, plus the host's status and the profile's work in
progress.

## Agent coordinator (`coord.agent_coordinator`, spec section 19)

Recommends which configured agent profile suits which open task, from capabilities, role, runtime, model provider,
host availability, current WIP and budget limits, and flags overlapping workstreams (two parallel assignments in the
same repository) and idle agents.

* Output: assignments (task, profile, assignment type, rationale, confidence, parallel group, evidence), overlaps, idle
  agents, missing information, limitations.
* Each assignment becomes an `agent_assignment` recommendation (impact `medium`). Hard constraints are re-checked after
  the model answers: a disabled profile, a profile not allowed on the project or a profile whose host is disabled is never
  recommended (a profile at its WIP limit is reported with `at_wip_limit` so the analysis can account for it).
* Applying assigns the task to the agent linked to the profile (`reporting_agent_id`); a profile without a linked agent
  is refused (`agent_profile_unlinked`). The Orchestrator's scheduler and authorization policies still decide whether a
  job may run.

## Development prompt generator (`coord.prompt_generator`, spec section 20)

Produces complete, versioned development prompts (individual, multi-agent, coordinator, integration, defect
correction, QA, security audit, code review, documentation, release preparation) with project context, objective,
constraints, testing, documentation, git workflow and completion requirements. Every prompt ends with fixed security
constraints (no secrets, assigned repository and branch only, no production deploys, untrusted issue text) and a
version line `coord.prompt_generator v1 / run <run id>`.

**Prompt text is data — it is never executed by the platform.** Credentials are redacted before a prompt is stored.

* With a task and an eligible agent profile: an `execution_job` recommendation (impact `high`, typed confirmation).
  Applying creates a **draft** job through the existing jobs code; a person must still submit it and the Orchestrator's
  approvals, WIP limits, budgets and emergency stop apply.
* Otherwise: an informational `report` recommendation with the copyable prompt for a manually operated agent.

## Multi-agent development planning (`coord.multi_agent_plan`, spec section 21)

Follows the 12-step plan: inspect the project, retrieve authorized information, identify incomplete work, examine QA
failures, review agent capabilities, identify dependencies, separate workstreams, detect integration conflicts,
recommend assignments, generate prompts, produce an integration plan, present for approval.

* The plan of record is the run's validated output (workstreams with tasks, dependencies, conflicts, assignments and
  prompts; the integration plan; a coordinator prompt) plus one informational `report` recommendation summarising it.
* Every workstream assignment is a separate `agent_assignment` recommendation, and every workstream with a task and
  an eligible profile gets a draft-job `execution_job` recommendation. Each is approved or rejected **individually**.

## Execution monitoring (`coord.execution_monitor`, spec section 22)

Summarises running and failed work of a project from its job history, host availability, tasks, agents, GitHub
activity and budget, and detects repeated failures, overdue or silent jobs, blocked dependencies, jobs without GitHub
activity, conflicting changes, failed builds, unexpected branches, missing acceptance evidence, jobs needing recovery
and budget risks. A process exit code is never treated as proof that the work is correct.

| Proposed follow-up | Becomes |
| --- | --- |
| `cancel_job` | A `cancellation` recommendation (impact `high`); applying uses the Orchestrator's own cancel rules |
| `request_tests` | A low-impact `task` recommendation for a draft **testing** task in Backlog (no assignment, no dispatch) |
| `investigate_agent`, `reassign_task`, `review_dependency`, `owner_intervention`, `integration_review` | An informational `report` recommendation |

## Simulated outputs and evaluation

Each feature has a deterministic simulated output (built from the context references only) so that CI, local
development and demos work without a provider; results are labelled *Simulated*. Eval cases live in
`backend/ai_engine/evals/datasets/coordination.json` and run against the simulated provider in CI
([evaluation.md](evaluation.md)).
