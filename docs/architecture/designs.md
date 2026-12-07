# Module and status design (v0.2)

How the application is organised into modules, what each page shows, and the rules behind statuses, correlation and
warnings. Architecture: [overview.md](overview.md). Storage: [database.md](database.md).

## Frontend module registry

`frontend/src/modules/registry.tsx` is the single list of application modules. Each module declares an `id`, `label`,
navigation target, icon, `group` and its routes (lazy-loaded pages). `App.tsx` generates the authenticated routes from
it and `layouts/AppLayout.tsx` generates the sidebar, so a new module (QA, deployments, AI recommendations …) is added
by registering it with its own pages. Only implemented modules are registered — there are no placeholder screens.

| Group | Modules (in order) |
| --- | --- |
| `primary` (main navigation) | Dashboard, Projects, Agents, GitHub, Activity, Settings |
| `secondary` (under "Tools") | Messages, API Keys, Integration |

A *Documentation* link follows the Tools group. Every page polls its API every 60 s (`useAutoRefresh`) without
reloading; tabs and list filters are kept in the URL, so they are linkable and survive refresh/back.

## Pages

| Module | Route | Contents |
| --- | --- | --- |
| Dashboard | `/dashboard` | Filters (project, repository, agent); tiles: active projects, repositories, agents online/working/blocked/offline/failed, open PRs, awaiting review, builds passing/failing; *Needs attention* (warnings, sorted by severity); *Latest builds*; *Recent activity*; the v0.1 agent reporting summary below |
| Projects | `/projects` | Search, status filter, archived toggle, sort (recently updated, name, recently created, status); *New project* form |
| Project detail | `/projects/:projectId/<tab>` | Tabs **Overview, Agents, Repositories, Branches, Pull Requests, Issues, Builds, Activity, Settings** (counts on Agents, Repositories, Branches, open PRs, open issues). Settings edits fields, status, thresholds, repository/agent links and archives the project |
| Agents | `/agents` | Search; filters for project, effective status, connectivity, reported status; sort |
| Agent detail | `/agents/:agentId` | Summary (effective status, connectivity, last heartbeat, last report, message count); reported context (assignment, session, host, AI, git, execution, metadata); warnings; latest message; executions; related GitHub activity; GitHub correlation (repository, branch, commit, PR, issue, workflow runs) |
| GitHub | `/github` | *GitHub App not configured* notice, or Connections (connect/disconnect), Tracked repositories (refresh, untrack), Access removed, Available repositories (filter, multi-select, *Track selected*) |
| GitHub callback | `/github/callback` | Completes the connect flow ([ADR-0011](adr/0011-github-app-integration.md)) |
| Repository | `/github/repositories/:repoId/<tab>` | Tabs **Overview, Branches, Commits, Pull requests, Issues, Builds, Releases & tags, Contributors, Workflows** |
| Pull request | `/github/repositories/:repoId/pulls/:number` | PR state, review, mergeability, checks on the head commit |
| Activity | `/activity` | Unified timeline (below) |
| Settings | `/settings` | Account, profile & preferences (recent-report window, heartbeat delayed/offline thresholds), usage limits, password, session, audit log |

### Activity timeline

`components/ActivityTimeline.tsx` is used by the Activity page (filters in the URL), the project Activity tab (fixed
project scope) and the dashboard.

* Filters: date range (`from`/`to`), project, repository, agent, category (agent, GitHub, project, system), severity
  (error, warning, success, info, debug), free text, *Show heartbeats*; *Clear filters*.
* Newest first; cursor pagination with Previous/Next (25 per page by default). The API filters server-side with a
  bounded amount of work per request (`scan_complete` tells whether the range was fully searched).
* Each item shows severity, title, summary, type, links to the agent/repository, actor, *View on GitHub* (https
  URLs only) and relative time; a collapsible *Details* section shows the event's `details` object as data.
* **Heartbeats are hidden by default.** Only the first heartbeat of an agent and reconnects after being offline are
  recorded at all (severity `debug`); *Show heartbeats* (`include_heartbeats=true`) includes them.

### Responsive behaviour

Below the `lg` breakpoint the sidebar becomes an off-canvas menu behind *Toggle navigation* with a backdrop; the user
e-mail is hidden in the header. Tab bars and tables scroll horizontally inside their container, agent lists use cards,
and dashboard panels stack in one column (two columns from `xl`). The Playwright mobile project (Pixel 7) checks that
Projects, GitHub, Activity and Settings are reachable from the menu without horizontal page overflow.

## Status model

### Project status — set by users, never inferred

`planning` → `active_development` → `testing` → `ready_for_release` → `production`, plus `on_hold` and `archived`
(labels: Planning, Active Development, Testing, Ready for Release, Production, On Hold, Archived). Status changes only
through `PATCH /v1/projects/{id}` or *Archive*; agent messages, builds and GitHub events never change it. Every change
is audited and written to the activity timeline. `on_hold` and `archived` count as inactive; archived projects are
hidden from lists unless requested and can be restored by changing the status. Updates accept `expected_version` for
optimistic concurrency.

Project settings (validated ranges; `heartbeat_offline_minutes` must be ≥ `heartbeat_warning_minutes`):

| Setting | Default | Range | Used for |
| --- | --- | --- | --- |
| `heartbeat_warning_minutes` | 5 | 1–1440 | Connectivity on the project page |
| `heartbeat_offline_minutes` | 15 | 1–10080 | Connectivity on the project page |
| `branch_inactive_days` | 7 | 1–365 | `branch_inactive` warning |
| `review_waiting_hours` | 24 | 1–720 | `pr_awaiting_review` escalation |

### Agents — reported status vs. connectivity ([ADR-0012](adr/0012-agent-status-and-connectivity.md))

* **Reported status** — what the agent says. Free text is accepted and normalised (`shared/agent_status.py`) to
  `unknown, online, offline, idle, assigned, working, testing, reviewing, blocked, completed, failed`; synonyms map
  (e.g. `running`/`in_progress` → `working`, `done`/`success` → `completed`, `error` → `failed`, `stuck`/`waiting` →
  `blocked`), anything unrecognised → `unknown`. The original text is kept. Active: assigned, working, testing,
  reviewing. Terminal: completed, failed, offline.
* **Connectivity** — what the platform observes: `last_seen = max(last_heartbeat_at, last_reported_at)`.
  `online` if seen within `heartbeat_warning_minutes`, `late` up to `heartbeat_offline_minutes`, then `offline`;
  `unknown` if never seen. Thresholds come from account preferences (defaults 5 / 15 min) and, on project pages, from
  project settings.
* **Effective status** (shown by default): `offline` when connectivity is offline and the reported status is not
  terminal; otherwise the reported status if known; otherwise `online` when connectivity is online/late; else `unknown`.

## Correlation

`backend/correlation/service.py` links agents to GitHub **only through identifiers the agent reported**
(`git.repository`, `git.branch`, `git.commit_sha`, `git.pull_request`, `git.issue`) and exact matches in synchronised
data. Agent names are never used to guess. Each link has a match type:

| Match | Meaning |
| --- | --- |
| `explicit` | Reported and found in synchronised data |
| `derived` | Found through another explicit identifier (the open PR whose head branch is the reported branch) |
| `not_found` | Reported but not (yet) present in synchronised data |
| `not_connected` | The repository is not a connected, tracked repository with active access |
| `not_reported` | The agent did not report it |

An agent belongs to a project when it is explicitly linked, reported that `project_id` (auto-linked by the processor),
or reported a repository linked to the project.

### Warning codes

Severity order: `error`, `warning`, `info`, `debug` (debug items are not shown in attention lists). Warnings about the
same PR or branch are de-duplicated across agents.

| Code | Severity | Raised when |
| --- | --- | --- |
| `heartbeat_lost` | warning | Connectivity is offline while the reported status is active |
| `agent_blocked` | warning | Reported status is `blocked` (includes the assignment) |
| `agent_failed` | error | Reported status is `failed` |
| `insufficient_information` | info | Active/completed without a repository, or completed without branch or commit |
| `repository_not_connected` | info | Reported repository is not connected/tracked |
| `completed_without_push` | warning | Completed, but the reported commit or branch is not on GitHub, or nothing was pushed to the branch since `execution.started_at` |
| `status_inconsistent` | warning | Completed while its open PR has failing checks, or active while its PR is already merged/closed |
| `pr_checks_failing` | error | Open PR whose head-commit checks are failing |
| `pr_merge_conflicts` | warning | Open PR with merge conflicts |
| `pr_awaiting_review` | info (debug before `review_waiting_hours`) | Non-draft open PR that requires review |
| `pr_changes_requested` | info | Open PR with requested changes |
| `branch_inactive` | info | Branch with an open PR or an active agent has had no commits for `branch_inactive_days` |

## Unknown is unknown

GitHub data that has not been received is shown as unknown, never as a good state:

* Checks: `unknown` when no check runs are recorded for the head commit (or no head SHA) — *Checks unknown*, never
  "passing". A failure anywhere wins; `success` needs every check completed with success/neutral/skipped.
* Mergeability: `unknown` unless GitHub has reported it (GitHub computes it lazily).
* Builds count only completed runs from the last 30 days (latest per workflow and branch); other conclusions are
  counted separately, not as passing.
* Missing values render as "—"; unmatched correlation fields say why (`not_found`, `not_connected`, `not_reported`).
* Agent connectivity is `unknown` until a report or heartbeat arrives.
