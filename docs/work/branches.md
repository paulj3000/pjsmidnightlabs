# Task branches

Since v0.5.1 a task can be associated with one or more Git branches. A branch association links the task to
its **target repository**, **base branch** and **development branch**, the **worktree** an execution job used,
the **execution jobs** that ran on it, and the **commits** and **pull requests** those jobs reported.

## The `branches` field

Tasks have an additive `branches` list (at most 20 entries, unique by repository and branch, case-insensitive
repository). Tasks created before v0.5.1 read as `[]`.

```json
{
  "repository": "acme/app",
  "base_branch": "main",
  "branch": "pml/task-12",
  "worktree_id": "wt_app_pml-task-12",
  "job_ids": ["job_01…"],
  "source": "user | job | github",
  "added_at": "2026-12-07T10:00:00.000Z"
}
```

* Repository: `owner/name`. Branch and base branch: valid Git branch names. Worktree id: 1–128 of
  `A-Z a-z 0-9 . _ -`. Job ids: at most 20, each a job of the same project and account.
* `source` and `added_at` are set by the server; a client cannot claim another source.

## Where associations come from

* **Users** — the task page *Branches* panel (add, remove), or `PATCH` the task's `branches` list.
* **Execution jobs** — when a job is created for the task with a target branch, the branch (with the job's
  base branch and id) is added; when the job completes, the reported branch and worktree id are merged in.
  This never changes the task's status.
* **GitHub** — *Import branches detected on GitHub* adds the branches (and pull request head branches) that
  the task's GitHub link detection found because they mention the task key. Nothing is imported without that
  user action.

## Warnings

Warnings are computed on every read, are advisory and never block anything:

| Code | When |
| --- | --- |
| `branch_multiple_agents` | more than one agent works on the same development branch (assigned v0.4 agents of the tasks on it, and agent profiles of active jobs targeting it; a profile that reports as a v0.4 agent counts as that agent) |
| `worktree_multiple_active_jobs` | more than one active job targets the same worktree (the reported worktree id, or the repository and target branch when no worktree is known yet) |
| `development_task_without_branch` | a task in progress has no associated branch |
| `job_uncommitted_changes` | a completed job's worktree report says it is dirty or has uncommitted files (the Orchestrator never discards them) |
| `branch_conflicts_with_execution` | an approved job of the task targets a repository other than the task's, or a branch that is not one of the task's branches |

## Where branches are shown

* **Task Manager** — task detail → *Branches*: every branch with base branch, worktree, jobs (linked to the
  Orchestrator), the jobs' commits and pull requests, and the task's warnings.
* **GitHub view of a project** — Project → *Branches*: a *Tasks* column maps each GitHub branch to its tasks,
  and the *Task branches* table lists every associated branch with its tasks, jobs and warnings.
* **Project overview** — a *Task branches* summary with counts per warning type, next to the WIP limits.
* **Orchestrator** — job detail → *Task branch*: which task branch the job works on, and the warnings that
  concern the job.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/branches` | the task's branches with jobs, commits, pull requests and warnings |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/branches` | add or merge one branch `{repository, branch, base_branch?, worktree_id?, job_ids?, expected_version?}` |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/branches/remove` | remove `{repository, branch, expected_version?}` (404 when not associated) |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/branches/sync-github` | import branches detected on GitHub (`source: github`) |
| GET | `/v1/projects/{projectId}/branches` | branch → tasks and jobs for the whole project, with every warning |

Every route is scoped to the caller's account; a project or task of another account answers 404. Branch
edits use the task's optimistic concurrency (`409 version_conflict` on a stale `expected_version`) and are
recorded in the task history as `link` entries.
