# Defect-to-task workflow

v0.4 connects the [QA Manager](../qa-manager/overview.md) to the Task Manager: a failed test becomes a defect, the
defect becomes a corrective development task, and when the fix is ready the defect is retested. Nothing in this flow
closes a defect or verifies a task on its own.

## The full loop

1. **A test fails.** In a manual run, a case finalizes as *failed* (or an automated result fails).
2. **Record a defect.** From the failed execution, choose **Create defect** (v0.3). The defect keeps the failed test
   case, reproduction steps, expected and actual behaviour, environment, commit and evidence.
3. **Create a corrective task.** On the defect page, choose **Create corrective task**
   (`POST /v1/qa/projects/{projectId}/defects/{defectId}/corrective-task`). Optionally choose the priority, the
   developer, the agent, the milestone and extra acceptance criteria.
4. **Develop.** The task moves through the normal [lifecycle](task-manager.md#lifecycle). An agent may be assigned;
   agent reports never verify the task.
5. **Detect the fix.** The task page shows linked and detected commits and pull requests (task key in the branch,
   title or commit message) and automated test results for the task's commits and branches.
6. **Retest recommendation.** When the task is ready for QA (or later) and a linked pull request is merged or the
   automated suites pass, the task page recommends moving the defect to *ready for retest*
   (`GET /v1/projects/{projectId}/tasks/{taskId}/retest`).
7. **Request the retest.** A user chooses **Request retest**
   (`POST /v1/projects/{projectId}/tasks/{taskId}/request-retest`, optional `note`). The linked defects move to
   *ready for retest* through the QA defect workflow's own rules; this is the retest assignment.
8. **Retest and verify.** The tester runs the case again (v0.3 retest from an execution). A passing retest lets the
   tester verify and then close the defect (as the QA verification policy requires), record evidence on the task's
   acceptance criterion "Defect DEF-n retest passes", and verify the task.

Optional external steps (only where the owner authorized them): create a linked Trello card for the defect or the
task, and open a GitHub issue from the copyable [issue draft](../integrations/github-issues.md).

## The corrective task

| Field | Value |
| --- | --- |
| `type` | `defect` |
| `title` | `Fix DEF-n: <defect title>` |
| `description` | Plain text: the defect description, steps to reproduce, expected and actual behaviour, plus environment, affected version and commit, repository, failed test case, QA run and QA evidence ids when known |
| `defect_ids` | `[defectId]` |
| `test_case_ids` | The defect's failed test case, when there is one |
| `acceptance_criteria` | "Defect DEF-n retest passes" (not met; a note references the defect's QA evidence ids), plus any extra criteria you add (up to 20) |
| `priority` | From the request, or mapped from severity: critical → critical, high → high, medium → medium, low and informational → low |
| `severity`, `repository`, `metadata.source_defect` | Copied from the defect when present |
| `assigned_agent_id`, `assigned_developer`, `milestone_id` | From the request (optional) |

The defect gains `corrective_task_id` (an additive attribute) and a history entry, and the task appears on the defect
page.

## Exactly one corrective task per defect

Retries, double clicks, concurrent requests and synchronization events can all ask for a corrective task for the same
defect. Only one is ever created:

* The first request claims `CORR#<defectId>` in the project's work partition with a conditional write. Only one
  request can win the claim.
* The winner creates the task and records its id on the claim and on the defect. If task creation fails the claim is
  released, so the user can try again.
* Every other request returns the existing task with `200` and `created: false`. A request that arrives while the
  winner is still working waits briefly and otherwise answers `409 corrective_task_in_progress`; retry after a
  moment. A claim abandoned by a crashed request is taken over after a short timeout, again conditionally.

## Retest recommendation

`GET …/tasks/{taskId}/retest` returns:

```json
{ "recommend": true,
  "reasons": ["TASK-12 is ready_for_qa.", "1 of 1 linked pull request(s) merged.",
              "2 automated suite(s) passed on the task's latest commits.",
              "Recommended: move the linked defect(s) to ready for retest. Defects are never closed here."],
  "defects": [{ "defect_id": "def_…", "key": "DEF-4", "status": "in_development", "can_move": true }] }
```

`recommend` is true only when the task is ready for QA, QA in progress, verified or completed, **and** a linked pull
request is merged or automated suites passed, **and** no automated suite failed, **and** at least one linked defect can
move to ready for retest. The reasons always explain the answer.

`POST …/request-retest` answers `409 task_not_ready_for_retest` before the task is ready for QA. Its response is the
recommendation plus `moved` and `skipped` (with the reason a defect could not move).

## Guarantees

* Defects are never closed or verified by this workflow, by agents, GitHub events or synchronization.
* Tasks are never verified or completed except by a user with evidence for every acceptance criterion.
* All writes are account- and project-scoped; a defect or task of another account is not found (404).
