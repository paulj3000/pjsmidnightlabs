# Kanban board, lists and saved views

The Task Manager has two ways to look at a project's tasks: the **board** (Tasks → Board) and the **list**
(Tasks → List). Both work on the project chosen in the project picker and keep their filters in the URL, so a
filtered view can be bookmarked or shared with someone who has access to the same account.

## Board

* One column per status (every status except archived), in workflow order. Each column shows its card count and,
  when the project settings define one, its WIP limit; a column over its limit is highlighted. Since v0.5.1 the limit is enforced (see [WIP limits](wip-limits.md)).
* Each card shows the task key, title, priority, assignee, the blocked reason when the task is blocked, and
  *Waiting on N prerequisites* when the dependency graph has unfinished prerequisite tasks.
* The board loads up to 100 tasks of the project, sorted by priority. Use filters, or the list, for larger projects.
* Filters: search (title, key, description), priority, agent, developer and milestone.

### Moving cards

* **Mouse or touch**: drag a card to another column.
* **Keyboard and screen readers**: every card has a **Move to** select listing only the statuses the card can move
  to under the workflow and the project policy. Choose a status to move the card; the server still checks
  prerequisites and acceptance criteria.
* Moving to **blocked** opens a small form asking for the reason.
* Every move is a server transition carrying the card's version. Nothing changes on the board until the server
  accepts the move. The result (success, or the reason it was refused) is announced in a live region.
* On a `409 version_conflict` someone else changed the task first: the board reloads and explains what happened, so
  nothing is silently overwritten. On `409 invalid_transition`, `dependencies_incomplete`,
  `acceptance_criteria_required` or `acceptance_criteria_unmet` the card stays where it was and the message says why.
* `verified` and `completed` are user actions: moving a card there requires the same evidence as on the task page.

## List

* Paged (25 per page), with sort by priority, last update, creation, due date, number or status.
* Filters: status (several), type, priority, agent, agent group, developer, subsystem, component, milestone,
  repository, label, requirement, parent task, blocked only, include archived and free text.
* **Preset views**: Backlog, Assigned, Agent assignments, Blocked, Ready for QA and Completed.
* **Saved views**: save the current filters and sort under a name (up to 50 per project). A saved view stores only
  the filters, never task data. Delete a view from the same menu.
* **Bulk actions**: select up to 100 tasks and transition, assign, set priority, set milestone, add or remove labels,
  or archive. Each task is validated separately and the result lists which tasks changed and why the others did not.
* **All projects**: `Tasks → List` with *All projects* shows tasks across the account (status, agent and developer
  filters). Open a task to change it; bulk actions and saved views work per project.

## Other task views

| View | Where |
| --- | --- |
| Project backlog | List → *Backlog* preset |
| Assigned tasks / agent assignments | List → *Assigned* / *Agent assignments* presets; the agent page lists the agent's tasks |
| Blocked tasks | List → *Blocked* preset (blocked status or unmet prerequisites), and the board's blocked markers |
| Ready for QA | List → *Ready for QA* preset |
| Completed tasks | List → *Completed* preset |
| Milestone view | Tasks → Milestones → a milestone ([milestones](milestones.md)) |
| Dependency view | Tasks → Dependencies ([dependencies](dependencies.md)) |

## Responsive layout

On small screens the board columns scroll horizontally (snapping per column), the filters wrap and the list table
scrolls horizontally.
The **Move to** select is available at every size, so moving cards never depends on dragging.

## API

| Use | Route |
| --- | --- |
| Board / list data | `GET /v1/projects/{projectId}/tasks?status=…&sort=priority&limit=100` |
| Move a card | `POST /v1/projects/{projectId}/tasks/{taskId}/transition` `{to, reason?, override?, expected_version}` |
| Allowed moves of one task | `GET /v1/projects/{projectId}/tasks/{taskId}` → `allowed_transitions` |
| Saved views | `GET|POST /v1/projects/{projectId}/task-views`, `DELETE …/task-views/{viewId}` |
| Bulk | `POST /v1/projects/{projectId}/tasks/bulk` |

See [docs/api/rest-api.md](../api/rest-api.md) for the request and response shapes.
