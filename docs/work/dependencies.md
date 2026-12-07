# Task dependencies

The dependency engine (v0.4) records which tasks must finish before others can start, keeps parent/child structure
consistent, and refuses anything that would create a circle. See
[ADR-0023](../architecture/adr/0023-dependency-engine.md) for the design.

## Relationship types

| Type | Meaning | Gates the task? |
| --- | --- | --- |
| `prerequisite` | "A needs B": A cannot start until B is done | Yes |
| `blocks` | "B blocks A": the same gating effect, recorded from the blocker's point of view | Yes |
| `related` | Informational link | No |
| Parent / child | `parent_task_id` on the subtask (up to 5 levels deep) | No (structure only) |

**Done** means `verified` or `completed`. A cancelled or archived prerequisite is *not* done, so remove the edge if
the prerequisite is no longer needed.

## What gating means

A task with an unsatisfied gating prerequisite cannot enter **assigned, in_development, code_review, integration or
ready_for_qa** (`409 dependencies_incomplete`, with the unsatisfied prerequisites in the response). Such a task is
therefore never eligible for assignment or dispatch to an agent while its prerequisites are incomplete.

* The task page shows **Blocked by** (unsatisfied gating prerequisites) and every move's availability with its
  reason in *allowed transitions*.
* The board marks such cards *Waiting on N prerequisites*.
* The list's *Blocked* filter includes them.

### Overrides

Overrides exist only when the project policy enables them (`allow_dependency_override`, off by default; Tasks →
Settings). Then a user may send `override: true` with a `reason` on the transition. Agents, GitHub events and
synchronization can never override. Every override is written to the audit log and to the task history with the
reason and the unsatisfied prerequisites.

## Cycles and limits

* A new gating edge that would close a cycle is rejected with `409 dependency_cycle`; `error.details[0].path` lists
  the cycle (for example `TASK-3 -> TASK-7 -> TASK-3`). The search follows gating edges across projects and is
  bounded (1,000 nodes).
* A task cannot depend on itself (`422`), and the same edge cannot be added twice (`409 dependency_exists`).
* At most 50 dependencies per task (`409 dependency_limit_reached`).
* Setting `parent_task_id` that would make a task its own ancestor is `409 dependency_cycle`; a hierarchy deeper
  than 5 levels is `409 subtask_depth_exceeded`.
* Milestones have their own `depends_on` list with the same cycle check.

## Cross-project dependencies

A prerequisite may live in another project **of the same account** (`project_id` in the request). The other project
is checked like any project id: a project of another account is simply not found (404). The edge is stored twice,
once in each project's partition, so each side reads its own data:

* `DEP#<task>#<prerequisite>` in the dependent task's project (read when checking whether the task may start);
* `RDEP#<prerequisite>#<task>` in the prerequisite's project (read to list dependents).

Both items are written in one transaction and removed in one transaction.

## Dependency view

**Tasks → Dependencies** shows the project's dependency graph as a dependency tree and an edge list (`GET /v1/projects/{projectId}/dependency-graph`):

* nodes are task summaries; nodes from other projects are flagged `cross_project`;
* edges go `from` the prerequisite `to` the dependent, with `type` and `satisfied`;
* `truncated` is true when the graph hit its bounds (at most 200 nodes from other projects).

Both are plain lists (no drawing), so the view works with keyboards and screen readers. Unsatisfied edges are
marked.

## API summary

| Method | Path | Body / result |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/dependencies` | `{prerequisites, dependents}` with `satisfied` and `cross_project` |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/dependencies` | `{task_id, project_id?, type?}` (type defaults to `prerequisite`) → 201 |
| DELETE | `/v1/projects/{projectId}/tasks/{taskId}/dependencies/{prerequisiteTaskId}` | `{deleted: true}` |
| GET | `/v1/projects/{projectId}/dependency-graph` | `{nodes, edges, truncated}` |
