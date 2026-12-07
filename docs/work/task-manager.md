# Task Manager

The Task Manager (v0.4) is a native task tracker inside Pjs Midnight Labs. It works on its own, without Trello,
GitHub Issues or any other external tool, and connects development work to requirements, milestones, GitHub activity
and the QA Manager. Everything is per project and isolated per account.

## What it does

| Area | What you get | Guide |
| --- | --- | --- |
| Tasks | `TASK-<n>` tasks with type, priority, severity, assignments, acceptance criteria, links, labels, estimates, due dates and history | This page |
| Board and lists | Kanban board with accessible drag and drop and a keyboard alternative, filtered lists, saved views | [Kanban board](kanban.md) |
| Requirements | `REQ-<n>` requirements with immutable versions, a status workflow and traceability to tests and QA | [Requirements](requirements.md) |
| Milestones | `MS-<n>` milestones with explainable progress and QA release readiness | [Milestones](milestones.md) |
| Dependencies | Prerequisites, blocking and related edges, subtasks, cross-project edges, cycle detection | [Dependencies](dependencies.md) |
| Defect-to-task | Corrective tasks from QA defects, retest recommendations | [Defect-to-task](defect-to-task.md) |
| Integrations | Trello boards and GitHub issues linked to tasks | [Integrations overview](../integrations/overview.md) |

Related: [security](security.md), [troubleshooting](troubleshooting.md), [costs](costs.md),
[owner QA checklist](owner-qa-checklist.md) and the [owner QA test plans](owner-qa-plans.md).

## Where to find it

* **Tasks** in the main navigation opens the task dashboard: open, ready for development, assigned, in development,
  blocked, code review, ready for QA, QA failed and verified counts, synchronization failures, requirement coverage
  and active milestones. Every count links to the matching filtered list.
* Pages under Tasks: **List**, **Board**, **New task**, **Dependencies**, **Milestones** and **Settings** (the
  project workflow policy). Each page works on the project chosen in the project picker (`?project=` in the URL).
* **Requirements** in the main navigation lists requirements and opens the traceability matrix.
* A task page shows the task, its acceptance criteria, transitions allowed right now (with the reason when one is
  not), dependencies, subtasks, linked and detected GitHub activity, QA links, comments and history.

## Task fields

| Field | Notes |
| --- | --- |
| `key`, `number` | `TASK-<n>`, from an atomic per-project counter; never reused |
| `title`, `description` | Plain text (title ≤ 200 characters). Rendered as text, never as HTML |
| `acceptance_criteria` | Up to 50 `{id, text, met, evidence}` entries. Evidence is a QA execution, a QA run, an automated report or a note, with who recorded it and when |
| `type` | feature, bug, defect, enhancement, refactoring, technical_debt, documentation, infrastructure, security, testing, research, integration, release, maintenance |
| `priority` | critical, high, medium, low, backlog |
| `severity` | Optional: critical, high, medium, low, informational |
| `subsystem`, `component` | Free text; the project settings can list suggested values |
| `assigned_developer`, `assigned_agent_id`, `assigned_agent_group` | A person, an agent of the account, and/or an agent capability group |
| `repository`, `target_branch` | `owner/name` and a branch name |
| `pull_requests`, `commits`, `issues` | Linked GitHub items (`{repository, number}` / `{repository, sha}`) |
| `requirement_ids`, `defect_ids`, `test_case_ids`, `test_plan_ids` | Links to requirements and QA entities of the same project |
| `parent_task_id` | Makes the task a subtask (up to 5 levels deep) |
| `labels` | Up to 20 labels |
| `estimate_hours`, `actual_duration_seconds` | Estimate set by a user; actual duration is measured from the first move to in_development until completed |
| `milestone_id`, `due_date` | Milestone of the same project; `YYYY-MM-DD` |
| `external_refs` | Trello cards and GitHub issues linked to the task, with their synchronization status |
| `metadata` | Optional key/value pairs |
| `version` | Optimistic concurrency: send `expected_version` with every edit |

## Lifecycle

Backlog → Planning → Ready for Development → Assigned → In Development → Code Review / Integration → Ready for QA →
QA In Progress → QA Failed or Verified → Completed. Blocked, Cancelled and Archived are reachable from the places
listed below. The default workflow is:

| From | Allowed next statuses |
| --- | --- |
| backlog | planning, ready_for_development, cancelled, archived |
| planning | backlog, ready_for_development, blocked, cancelled |
| ready_for_development | planning, assigned, in_development, blocked, cancelled |
| assigned | ready_for_development, in_development, blocked, cancelled |
| in_development | assigned, blocked, code_review, integration, ready_for_qa, cancelled |
| blocked | planning, ready_for_development, assigned, in_development, code_review, integration, cancelled |
| code_review | in_development, integration, ready_for_qa, blocked, cancelled |
| integration | in_development, code_review, ready_for_qa, blocked, cancelled |
| ready_for_qa | qa_in_progress, in_development, blocked, cancelled |
| qa_in_progress | qa_failed, verified, ready_for_qa, blocked |
| qa_failed | in_development, assigned, ready_for_development, cancelled |
| verified | completed, qa_failed, in_development |
| completed | in_development, ready_for_development, archived (reopen when a new defect is found) |
| cancelled | backlog, archived |
| archived | backlog (restore) |

New tasks start in backlog, planning or ready_for_development.

### Rules enforced on every transition

* **Only valid edges.** A move that is not an edge of the workflow, or that the project policy disabled, is
  `409 invalid_transition`.
* **Development is not verification.** `verified` and `completed` can only be entered by a signed-in user. An agent
  report, an opened or merged pull request, a passing GitHub Actions workflow or a synchronization never verifies or
  completes a task (`403 user_action_required` for non-user actors).
* **Verification needs evidence.** `verified` requires every acceptance criterion to be met with evidence
  (`409 acceptance_criteria_unmet`).
* **QA needs criteria.** With the default policy, `ready_for_qa` needs at least one acceptance criterion
  (`409 acceptance_criteria_required`).
* **Completion follows verification.** With the default policy `completed` is reachable only from `verified`. A
  project may relax this so `completed` is also allowed from `ready_for_qa`.
* **Prerequisites first.** Entering assigned, in_development, code_review, integration or ready_for_qa while a
  gating prerequisite is not verified/completed is `409 dependencies_incomplete`. A user may override only when the
  project policy allows overrides, and must give a reason; overrides are written to the audit log. See
  [dependencies](dependencies.md).
* **Blocked needs a reason.** The reason is stored in `blocked_reason` and cleared when the task leaves blocked.
* **History is complete.** Every transition writes an immutable history entry `{from, to, reason, override, actor}`;
  every edit writes the changed fields with old and new values.

## Workflow policy (project settings)

**Tasks → Settings** edits the project's policy (`GET|PUT /v1/projects/{projectId}/work/settings`):

| Setting | Default | Effect |
| --- | --- | --- |
| `require_verification_before_completion` | true | When false, `completed` is also allowed from `ready_for_qa` |
| `allow_dependency_override` | false | When true, a user may override unmet prerequisites with a reason (audited) |
| `disabled_transitions` | none | `[from, to]` pairs removed from the default workflow |
| `require_acceptance_criteria_for_qa` | true | `ready_for_qa` needs at least one criterion |
| `wip_limits` | none | Per-status limits shown on the board |
| `subsystems`, `components` | none | Suggested values in forms and filters |

A policy can only remove edges or relax the completion rule. It can never add edges, and it can never allow a
non-user actor to verify or complete a task. Policy changes are audited.

## Working with tasks

* **Create**: Tasks → New task, or `POST /v1/projects/{projectId}/tasks`.
* **Edit**: field edits and link list changes with `PATCH …/tasks/{taskId}` and `expected_version`. A
  `409 version_conflict` means someone else changed the task; reload and repeat the edit.
* **Duplicate**: copies the content (title with " (copy)", description, acceptance criteria texts, type, priority,
  severity, subsystem, component, repository, branch, requirements, parent, labels, estimate, milestone, due date,
  metadata) into a new task. History, comments, assignments, GitHub and QA links and external references are not
  copied, and criteria start unmet.
* **Archive**: the archived status, from backlog, cancelled or completed; restore by moving back to backlog.
* **Comments**: plain-text comments, oldest first, immutable.
* **Bulk operations**: up to 100 tasks per request (`transition`, `assign`, `set_priority`, `set_milestone`,
  `add_labels`, `remove_labels`, `archive`). Every task goes through the same rules as a single edit and the result
  is reported per task.
* **Search, sort and filter**: status, type, priority, agent, agent group, developer, subsystem, component,
  milestone, repository, label, requirement, parent task, blocked, archived and free text (title, key or
  description). Sort by priority, last update (default), creation, due date, number or status.
* **Across projects**: `GET /v1/tasks` lists tasks of the whole account by agent, developer, status or project; the
  agent page shows the tasks assigned to that agent.

## GitHub association

The task page shows:

* **Linked** pull requests, commits and issues (the task's own lists) with their synchronized state: open, merged,
  closed, checks.
* **Detected** items: pull requests (title or head branch), commits (message or branch) and branches of the
  project's tracked repositories that mention the task key, for example `TASK-12` (case-insensitive; `TASK-123`
  does not match `TASK-12`). Detected items are only shown; link them with one click (a PATCH of the link lists).
* **Issue draft**: a plain-text issue title and body plus a GitHub *new issue* link, so you can open the issue
  yourself. Midnight Labs never writes to GitHub; see [GitHub Issues](../integrations/github-issues.md).

Detection only reads the GitHub data the platform already synchronized. It never calls GitHub and never merges.

## Storage in one paragraph

All work data of a project lives in one DynamoDB partition, `ACCT#<account_id>#WORK#<project_id>`, in the existing
`pml-platform` table: workflow settings, counters, tasks, task history and comments, dependency edges, corrective-task
claims, requirements with immutable versions and history, milestones and saved views. No table, key schema or index
was added. See [ADR-0019](../architecture/adr/0019-task-manager-single-table.md) and the key layout in
`docs/architecture/database.md`.
