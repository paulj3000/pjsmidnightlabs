# Task Manager and integrations troubleshooting

## Tasks, requirements and milestones

| Symptom | Cause and fix |
| --- | --- |
| `404 not_found` for a task, requirement or milestone you can see in another tab | The `project` in the URL is a different project, the id is malformed, or it belongs to another account. Choose the right project in the picker |
| `409 version_conflict` | Someone (or another tab) saved the same item first. Reload and repeat your change; nothing was overwritten |
| `409 invalid_transition` | The move is not an edge of the workflow, or the project policy disabled it (Tasks → Settings → disabled transitions). The task page lists the allowed moves |
| `403 user_action_required` | An agent, GitHub event, synchronization or job tried to verify or complete a task. Only a signed-in user can do that |
| `409 dependencies_incomplete` | A gating prerequisite is not verified/completed. Finish it, remove the edge, or (if the policy allows overrides) override with a reason |
| `409 acceptance_criteria_required` | The policy requires at least one acceptance criterion before ready for QA. Add one |
| `409 acceptance_criteria_unmet` | Verification needs every criterion met with evidence. Record a QA execution, QA run, automated report or note as evidence for each |
| `409 dependency_cycle` | The new prerequisite, parent or milestone dependency would close a circle; `error.details[0].path` shows it |
| `409 subtask_depth_exceeded` | Subtasks may be nested at most 5 levels deep |
| `409 dependency_exists` / `dependency_limit_reached` | The edge already exists / a task has 50 dependencies already |
| `409 dependency_graph_too_large` | The cycle check would have to visit more than 1,000 tasks. Simplify the graph (remove obsolete edges) and retry |
| `409 view_limit_reached` | 50 saved views per project; delete one |
| `400 invalid_filter` / `invalid_sort` | An unknown filter value or sort key in the query string |
| `409 verification_incomplete` (requirement) | The message lists what is missing: no linked task, a linked task not verified/completed, or a linked test case whose latest result is not passed |
| Milestone shows `—` instead of a percentage | There are no tasks, or every task is cancelled. Percentages are never invented; read the explanation |
| A requirement is `failing` in traceability although it is marked verified | The evidence changed after verification (a retest failed, a defect reopened). The explanation says what; move the requirement back to in development if needed |
| A commit or pull request does not appear as *detected* | Detection reads synchronized GitHub data of the project's tracked repositories only, and needs the exact key (`TASK-12`) in the branch, title or commit message. Sync the repository, or link it manually |
| `409 corrective_task_in_progress` | Another request is creating the corrective task for the same defect right now. Retry in a few seconds; you will get the same task |
| `409 task_not_ready_for_retest` | Request a retest once the corrective task is ready for QA |

## Trello

| Symptom | Cause and fix |
| --- | --- |
| `400 invalid_credentials` when connecting | Trello rejected the key or token, or a value has the wrong format. Generate a new token for the same key ([Trello setup](../integrations/trello.md)) |
| Connected, but webhooks are off | No application secret was given (webhook signatures could not be verified), or the deployment has no webhook base URL. Manual and scheduled synchronization still work. Rotate credentials adding the application secret |
| Write permissions cannot be granted | The token was generated with `scope=read`. Generate a `read,write` token and rotate the credentials, then grant permissions |
| `403 external_write_disabled` | Writes are off for this connection, the action is not in the granted permissions, the token cannot write, or the target list is not an allowed move list. Moving to a completion list also needs a verified/completed task and the `export_verified_only` policy |
| Connection status `revoked` | Trello answered 401 (token revoked or expired). Synchronization stopped. Rotate the credentials (Integrations → connection → Credentials) |
| `409 connection_revoked` / `connection_disconnected` | The action needs an active connection. Rotate credentials, or connect again |
| `409 account_mismatch` on rotation | The new token belongs to a different Trello member. Use a token of the same member, or create a new connection |
| `409 already_bound` | The board is already bound to a project on this connection. Unbind it first |
| Sync run `partial` with `rate_limited` | Trello's limits (300 requests / 10 s per key, 100 / 10 s per token) were reached. The job is retried with backoff automatically |
| A card's change did not arrive | Webhook delivery can be delayed or missed. Use **Sync now** on the binding; scheduled reconciliation also repairs it |
| A card moved in Trello but the task status did not change | Status sync is off by default (`status_sync_policy: none`), the list is not mapped, or the mapped move is not allowed by the workflow (the sync run reports `status_not_applied`). Map the list and choose `import_only` |
| A field shows a conflict | The field is `shared` and changed on both sides since the last sync. Resolve it in Integrations → Conflicts |
| Archived cards are missing | Closed (archived) cards are not imported |

## GitHub Issues

| Symptom | Cause and fix |
| --- | --- |
| No issues listed | The project has no tracked repositories, or the repositories were not synchronized yet. Link repositories to the project and sync them in GitHub |
| `404` for a repository | `repo_id` is not one of the project's repositories |
| Import says `existing` | The issue is already linked to a task of this project; nothing was duplicated |
| Import says `import_in_progress` | A concurrent import of the same issue is running; retry |
| Cannot create an issue from a task | GitHub writes are not supported (read-only App). Use the copyable issue draft and the *Open on GitHub* link |
