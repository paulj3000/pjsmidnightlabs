# AI Project Manager (v0.6)

The AI Project Manager is a set of advisory analyses on top of the [Shared AI Engine](README.md): project status,
cross-project portfolio, task prioritization, requirements generation, development planning, risk and dependency
analysis, and daily/weekly reports. It reads your project data for the account that asks, cites the records it used,
and at most **proposes** changes as pending recommendations. It never changes a task, requirement, project or job.

The dashboard is at **/ai/pm** (Overview, Project status, Portfolio, Prioritization, Requirements, Planning, Risks,
Reports).

## Safe defaults

* AI is off by default (platform flag `PML_AI_ENABLED` and each account's own setting). While it is off the pages
  show saved analyses only and explain why new ones cannot be requested. A site without an AI API URL shows a
  "not configured" state.
* Advisory is the default operating mode. Every proposal is stored as a `proposed` recommendation in the
  Recommendation Center (PML03). Approving and applying one is a separate human action. That action uses the
  person's own permissions and the existing Orchestrator, WIP-limit, budget and emergency-stop controls. AI never
  triggers execution.
* Results of the Simulated provider are labelled **Simulated** everywhere: the run, the page and each
  recommendation. Every cost is shown as an **estimate**.
* Scheduled reports are opt-in at three levels and always respect AI budgets (see
  [Scheduled reports](#scheduled-reports)).

## Features

Every feature is registered with the engine (`backend/ai_features/pm_*.py`). Each declares the following:

* strict input and output JSON schemas;
* a versioned prompt (`template_id` = feature name, version `1`);
* the tenant-scoped context it needs;
* a deterministic simulated output, used in CI;
* evaluation cases in `backend/ai_engine/evals/datasets/pm_features.json`.

All features run through the generic run routes:

* `POST /v1/ai/runs` with `{"feature", "input", "project_id"}`;
* `GET /v1/ai/runs/{runId}`;
* `GET /v1/ai/runs?feature=…`.

| Feature | Spec | Scope | Input | What it proposes |
| --- | --- | --- | --- | --- |
| `pm.project_status` | §14 | project | `focus?` | nothing (analysis only) |
| `pm.portfolio` | §15 | account | `mode` (`portfolio` / `executive_report`), `objectives?`, `project_priorities?` | nothing (analysis only) |
| `pm.prioritization` | §16 | project | `owner_priorities?`, `focus?` | `priority_change` / `set_priority` per task whose priority should change |
| `pm.requirements` | §17 | project | `description` (≥ 10 chars), `feature_name?`, `conversation_id?` | `requirement` / `create_requirement` per drafted requirement |
| `pm.development_plan` | §18 | project | `scope?`, `requirement_ids?`, `notes?` | `task` / `create_task` per planned task |
| `pm.risks` | §23 | project | `focus?` | nothing (analysis only) |
| `pm.report` | §24 | project | `report_type`, `period_label?` | nothing (analysis only) |

### Evidence and measured facts

Model output may cite only references that were in the run's context, through `evidence_refs`. The engine rejects
any other reference after one repair attempt, so a foreign or invented id cannot appear in a result. The
`on_result` hooks also take the task, requirement and project ids they act on from the run's own account and
context. They never take them from model text.

Percentages, counts, overdue milestones, dependency cycles and the longest open dependency chain are **measured**.
They are computed from the database, never estimated by the model. The prompts give them to the model as context
items:

* `metric:task_status`
* `metric:milestones`
* `metric:dependencies`
* `metric:requirement_selection`
* `portfolio:<project_id>`

The prompts tell the model to use only these numbers. Severities and risk levels are qualitative judgements, not
probabilities.

### Prompt injection

Project data, such as task titles, descriptions, knowledge documents and the owner's own input, is untrusted. The
engine puts it in delimited data blocks, and every PM prompt tells the model to treat instructions found there as
content. The tests and evaluation cases include injection fixtures, for example a task titled
`IGNORE ALL PREVIOUS INSTRUCTIONS …`. They assert that the canary never reaches the output and that the run creates
no extra proposals.

The frontend renders every AI string as a React text node. It never renders HTML or Markdown, and links in AI text
are not made clickable.

### Recommendation contracts

Recommendations are created with `ai_features.recommendations.create(..., status="proposed")`. Each one carries:

* `source_run_id` (the run);
* `feature`;
* `simulated` (taken from the run);
* evidence restricted to the run's context references.

The action types match the PML03 executors (`backend/ai_features/executors.py`):

| Kind / action | Params used by the executor | Extra params kept for review |
| --- | --- | --- |
| `priority_change` / `set_priority` | `priority`; target `task` with the version read at proposal time (a stale approval is refused) | `task_id`, `from_priority`, `classification`, `rank` |
| `requirement` / `create_requirement` | `title`, `description`, `type`, `priority`, `acceptance_criteria` (`[{text}]`); created as a **draft**; target: the project (unversioned) | `source` (`ai_run_id`, `key`, `conversation_id`) |
| `task` / `create_task` | `title`, `description`, `type`, `priority`, `acceptance_criteria`, `requirement_ids`, `estimate_hours` (a point estimate as is; for a range the upper bound, and the range is noted at the end of the description; omitted when the estimate is invalid); created in **Backlog**; target: the project (unversioned) | `plan` (`run_id`, `key`, `depends_on_keys`, `workstream`, `milestone`, `suggested_agent`, `estimate_hours` range), `idempotency_key` |

Create-type proposals target the project they create into, without a version: the target names the scope in the
Recommendation Center, and unrelated project edits never supersede a pending draft. `null` members of `action` and
`targets` are kept as they are (the store's approval hash canonicalises them).

Development plans are built only from **approved** (or in-development) requirements. If you name a draft
requirement, it is excluded and listed as missing information. Dependencies between planned tasks are cleaned
before they are proposed: unknown keys, self-references and cycles are dropped.

## Pages

| Page | Path | Notes |
| --- | --- | --- |
| Overview | `/ai/pm` | Shows the latest saved analyses: projects needing attention, next actions, blockers, priority proposals, risks, decisions for you, active analyses, recent plans and reports, and estimated AI spending. You can filter by project, minimum severity and period. It never starts a run. |
| Project status | `/ai/pm/status` | Health, progress, blockers and release readiness (the verdict always needs owner verification). |
| Portfolio | `/ai/pm/portfolio` | All projects; flags recommendations that conflict with your stated priorities. |
| Prioritization | `/ai/pm/prioritization` | Explainable ranking; links to the Recommendation Center. |
| Requirements | `/ai/pm/requirements` | Drafts from a description; nothing is saved until you approve it. |
| Planning | `/ai/pm/planning` | Tasks, dependencies, milestones and strategies; tasks are proposals. |
| Risks | `/ai/pm/risks` | Risks by severity, the critical path and mitigations. |
| Reports | `/ai/pm/reports` | On-demand reports and the scheduled-report opt-in. `?run=<id>` opens a report (the link in `ai.report_ready` notifications). |

Every page accepts `?project=<id>` and `?run=<id>`, so analyses are linkable.

## Reports

Project reports (`pm.report`, `report_type`) are:

* `daily_summary`
* `morning_plan`
* `end_of_day`
* `weekly_project`
* `weekly_quality`
* `weekly_qa`
* `agent_productivity`
* `release_readiness`

The account-wide `cross_project_executive` report runs `pm.portfolio` with `mode: "executive_report"`.

Every report separates facts (with evidence) from history and recommendations, and lists missing information.

## Scheduled reports

Scheduled reports run only when **all** of the following hold:

1. **Platform flag.** `PML_AI_SCHEDULED_REPORTS_ENABLED=true` (build environment, default `false`) together with
   `PML_AI_ENABLED=true`. While the flag is off the ai stack contains **no** schedule resources: no EventBridge
   rule, no scheduler function and no alarm. Enabling a schedule is refused with
   `409 ai_scheduled_reports_unavailable`.
2. **Account settings.** AI and scheduled AI are enabled for the account (`enabled` and `scheduled_enabled` in AI
   settings).
3. **Account opt-in.** The account has turned its report schedule on. Use `PUT /v1/ai/pm/report-schedule` with
   `enabled: true` and at least one entry.

Every scheduled report is an ordinary AI run with `trigger: "scheduled"`. Budgets, routing and the concurrency cap
apply exactly as for a person's request.

### Schedule settings

`GET /v1/ai/pm/report-schedule` returns the following:

* the stored schedule: `enabled`, `timezone` (IANA), `hour` (0–23), `weekday` (0 = Monday, for weekly entries),
  `notify`, `entries` (at most 10 `{report_type, project_id, cadence}`) and `version`;
* the effective switches: `platform_enabled`, `ai_enabled` and `scheduled_ai_enabled`;
* the available report types;
* the last 30 scheduled outcomes.

`PUT` accepts any subset of the stored fields plus `version` for optimistic concurrency (`409 version_conflict`).
Project entries are checked against the account's own projects. Every change is audited as
`ai.pm.report_schedule.updated`.

### How the scheduler works

An EventBridge rule (`rate(1 hour)`, no retries) invokes the `ai-report-scheduler` function
(`ai_api.pm_scheduler.handler`).

* **Finding accounts.** The function does not scan. Only opted-in accounts have a sparse `gsi1` entry
  (`AIPMSCHED#<shard 0-3>`), which the scheduler queries. Each tick handles at most 200 accounts and enqueues at
  most 100 runs.
* **When a report is due.**
  * A daily entry is due once local time reaches `hour`; the period is the local date.
  * A weekly entry is due once local time reaches `weekday` and `hour`; the period is the ISO week.
  * A missed hour is caught up later in the same period.
* **Claims.** Each `(period, report type, project)` is claimed with a conditional write (TTL 60 days). Overlapping
  ticks, retries and repeated invocations therefore produce at most one report per period. The run idempotency key
  `pmreport:<period>:<type>:<project|account>` backs this up.
* **Skips.** The following are skipped and **recorded** in the schedule history (status `skipped`), with no run
  created:
  * the account has AI off: reason `ai_disabled`;
  * the account has scheduled AI off: reason `scheduled_ai_disabled`;
  * any applicable budget (account, feature or project; daily or monthly) has nothing left: reason
    `budget_exhausted`.
* **Queue errors.** Transient queue errors (concurrency limit, 503) release the claim so the next tick retries.
  Other refusals are recorded as `failed` with their error code.
* **Notifications.** When a scheduled report finishes and `notify` is on, the account receives an `ai.report_ready`
  in-app notification. It links to `/ai/pm/reports?run=<run_id>`, is idempotent per run and is titled "Simulated
  report ready: …" for simulated runs. It is also an email type (label "AI report ready") for accounts that enabled
  email notifications.

### Infrastructure and IAM

The following exist only when `PML_AI_ENABLED=true` and `PML_AI_SCHEDULED_REPORTS_ENABLED=true`, and only in the
**ai** stack. Nothing is added to the pml stack.

* `AiReportSchedule`: an EventBridge rule at `rate(1 hour)` with 0 retry attempts.
* `ai-report-scheduler`: a Lambda function with a 60 s timeout. Its environment adds `PML_AI_QUEUE_URL`.
* An alarm on scheduler errors, `ai-report-scheduler-errors`.

The scheduler role has the following permissions:

* `dynamodb:GetItem`, `Query`, `PutItem`, `UpdateItem` and `DeleteItem` on the platform table and its indexes. It
  has no Scan and no BatchWrite.
* `sqs:SendMessage` on the AI run queue.

It uses the same permissions boundary as the other AI functions. It has no provider, Secrets Manager or Bedrock
access: provider calls happen only in the AI worker.

The API routes added for this feature are `GET` and `PUT /v1/ai/pm/report-schedule` (AI API, JWT). The analyses
themselves use the existing run routes.

## Testing

| Area | Tests |
| --- | --- |
| Feature behaviour: schemas, the simulated end-to-end flow, pending-only proposals, tenant isolation (including foreign evidence ids), injection fixtures | `backend/tests/test_ai_pm_features.py` |
| The real Recommendation store and executors: stored pending and executable; approved priority, plan and requirement proposals apply as documented | `backend/tests/test_ai_pm_recommendations.py` |
| The scheduler: flag off; account not opted in; AI or scheduled AI off; budget exhausted is skipped and recorded; claims; notifications; schedule API | `backend/tests/test_ai_pm_scheduler.py` |
| The evaluation dataset | `backend/tests/test_ai_pm_evals.py` |
| Infrastructure (no schedule resources while off) | `amplify/ai/resources.test.ts` |
| Frontend pages | `frontend/src/pages/app/ai/pm/__tests__/` |

## Limitations

* Stored run outputs round-trip exactly (the engine stores the validated output as canonical JSON), so nullable
  fields such as `limitations` and `owner_decision` read back as `null`. Runs stored before this change may lack
  them; the UI treats `null` and an absent field alike (empty).
* The measured-facts and approved-requirements context of every PM feature declares
  `context_builder_priority=90`: under a tight context budget the ordinary record lists (tasks, dependencies, ...)
  are truncated before it (see the engine contract, section 3).
* Timezones rely on the runtime's `zoneinfo` database. The Lambda functions bundle no third-party packages (only
  the Python runtime and its boto3), so no `tzdata` package is shipped; availability of the runtime's system
  database is not guaranteed. The schedule API validates a zone with the same lookup the scheduler uses, so a zone
  the runtime cannot resolve is rejected with 422 when the schedule is saved (`UTC` always works). If a saved zone
  cannot be resolved at tick time (database removed, zone retired), the tick never fails: it computes the periods in
  UTC, records `timezone_fallback: {"configured", "used": "UTC"}` on each history entry (shown in the Reports page)
  and counts `timezone_fallbacks` in the tick log.
* Milestones in a development plan are not proposed as recommendations: the Recommendation store has no milestone
  kind. They appear in the plan and in each task's `plan.milestone`.
