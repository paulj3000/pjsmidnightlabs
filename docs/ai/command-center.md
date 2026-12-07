# AI Command Center

The AI Command Center (**AI → Command Center**, `/ai`) is a conversational way to ask about your projects, agents and
work. It is **not a command console**: it never executes, approves, merges, deploys or changes anything. A request is
classified, routed to one registered AI analysis, and any action the analysis proposes becomes a recommendation that
waits for review in the [Recommendation Center](recommendations.md).

## How a request is handled

1. You type a question (at most 2,000 characters) and optionally choose a project.
2. The server classifies it with deterministic keyword rules. The request text never selects code, tools or arbitrary
   features: only the intents below exist.
3. Requests to execute something (deploy, run a command, merge, push, disable approvals, budgets or security) are
   refused with an explanation. A request that matches no intent gets a helpful refusal and suggested questions.
4. Otherwise one analysis run of the matching feature is started (`POST /v1/ai/runs` internals: AI must be on for the
   platform and the account, and budgets, concurrency and the simulated/paid provider rules apply). An analysis that
   needs a project asks you to choose one.
5. The exchange is stored in a conversation. When the run finishes, its summary, full output, sources, provider,
   model, tokens and cost (labelled *Estimated* or *Simulated*) appear under the reply, with the proposed actions it
   created.

| Intent | Example | Feature (first registered one wins) |
| --- | --- | --- |
| Multi-agent plan | "Plan the next work for my agents in parallel workstreams." | `coord.multi_agent_plan` |
| Development prompts | "Generate prompts for my available agents." | `coord.prompt_generator` |
| Agent coordination | "Which agents are idle?" | `coord.agent_coordinator` |
| Execution monitoring | "Which jobs are stuck or failing?" | `coord.execution_monitor` |
| Cross-project focus | "Analyze all my projects and identify where I should focus." | `pm.cross_project`, `pm.portfolio` |
| Prioritization | "What should my agents work on next?" | `pm.task_prioritization`, `pm.prioritization`, `engine.project_brief` |
| Risks and dependencies | "What is preventing release?" | `pm.risk_analysis`, `pm.risks`, `engine.project_brief` |
| Development plan | "Generate today's development plan." | `pm.development_plan`, `pm.planning`, `coord.multi_agent_plan` |
| Requirements | "Draft requirements for the login feature." | `pm.requirements_generation`, `pm.requirements` |
| Report | "Compare this week's progress with last week." | `pm.daily_report`, `pm.report`, `engine.project_brief` |
| Project status | "What is the current status of my project?" | `pm.project_status`, `engine.project_brief` |

`pm.*` features belong to the AI Project Manager module; when one is not registered the next candidate is used.

## What the page shows

* **Conversation history**: searchable, per account; delete a conversation with ✕ (audited).
* **Project selector** and the **operating mode** indicator ([operating-modes.md](operating-modes.md)).
* **Suggested questions** for a new conversation and suggested follow-ups after a refusal.
* For each analysis: status while it runs, the result, a *Sources* panel with the evidence references, and
  **Proposed actions (not executed)** linking to each recommendation with its status and what it is (*Draft
  recommendation*, *Awaiting approval*, *Authorized platform change*, …).
* **Export conversation** downloads the conversation as a plain-text file.

Every message, AI output and evidence reference is rendered as plain text. Model selection is done by routing
([routing.md](routing.md)), not per message. Streaming is not used in v0.6: results appear when the run finishes
(runs execute on the AI worker; the page polls every two seconds).

## API

| Route | Purpose |
| --- | --- |
| `POST /v1/ai/command` | `{message, project_id?, conversation_id?, scope?, idempotency_key?}` → `{conversation_id, classification {intent, label, feature, operation}, run, error, reply, executes_actions: false}`; `202` when a run started |
| `GET /v1/ai/conversations` | List; `q` (search), `project_id`, cursor pagination |
| `GET /v1/ai/conversations/{id}` | One conversation with its messages |
| `DELETE /v1/ai/conversations/{id}` | Delete (audited as `ai.conversation.deleted`) |

When AI is off the request is still recorded, and the reply explains that AI is disabled (`ai_disabled`); nothing is
queued.
