# v0.4 API contract — Task Manager, Requirements, Milestones, Integrations

This is the shared contract every v0.4 workstream implements against. Storage keys are in
`backend/work/keys.py` and `backend/integrations/keys.py`; enums and the default workflow are in
`backend/work/common.py` and `backend/integrations/common.py`; TypeScript types are in
`frontend/src/types/work.ts` and `frontend/src/types/integrations.ts`.

Conventions (same as v0.3 QA):

* Envelope `{ success, data, pagination? }`; errors `{ success:false, error:{ code, message, details? } }`.
* Every route is Cognito-authenticated and takes the account **only** from the verified token.
  `{projectId}` is checked with `require_project` (other accounts' projects are 404).
  Malformed ids are 404, never 400 (no existence oracle).
* Writes to versioned entities accept `expected_version`; a mismatch is `409 version_conflict`.
* Lists: `limit` (default 25, max 100) and an opaque `cursor`. Offset cursors from
  `shared.pagination.decode_offset_cursor` are bounded by `MAX_ITEMS_LOADED`.
* Text fields are stored as plain text; the frontend renders them as text (no HTML, no markdown execution).
* Every create/update/transition writes an activity event (`record_activity`) and every
  override, write-permission change, credential change and conflict resolution writes an audit record (`record_audit`).
* Request bodies use `ctx.json_body()` (16 KB default; bulk/import endpoints may raise to 64 KB).

## 1. Work settings (TaskWorkflow) — `work/settings.py`

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/work/settings` | defaults when never saved |
| PUT | `/v1/projects/{projectId}/work/settings` | `expected_version` |

```json
{ "project_id": "...", "version": 1,
  "require_verification_before_completion": true,
  "allow_dependency_override": false,
  "disabled_transitions": [["in_development", "ready_for_qa"]],
  "require_acceptance_criteria_for_qa": true,
  "wip_limits": { "in_development": 5 },
  "subsystems": ["api", "frontend"], "components": ["auth"],
  "updated_at": "...", "updated_by": "..." }
```

Policy may only *remove* default transitions (`disabled_transitions`) or relax completion; it cannot add edges.
`verified` and `completed` may only be entered by an authenticated user request, never by an agent report,
GitHub event or synchronization. With `require_verification_before_completion` (default) `completed`
is reachable only from `verified`; when false, `completed` is also allowed from `ready_for_qa`.

## 2. Tasks — `work/tasks.py`

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/tasks` | filters below, `sort`, `limit`, `cursor` |
| POST | `/v1/projects/{projectId}/tasks` | 201 |
| GET | `/v1/projects/{projectId}/tasks/{taskId}` | `TaskDetail` |
| PATCH | `/v1/projects/{projectId}/tasks/{taskId}` | field edits + association lists, `expected_version` |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/transition` | `{to, reason?, override?, expected_version?}` |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/duplicate` | 201, copies content, not history/links/external refs |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/history` | newest first, paged |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/comments` | oldest first, paged |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/comments` | 201 `{body, attachments?}` |
| POST | `/v1/projects/{projectId}/tasks/bulk` | `{task_ids (≤100), action, ...}` → per-task results |
| GET | `/v1/tasks` | account-wide: `assigned_agent_id`, `assigned_developer`, `status`, `project_id`; bounded |

List filters: `status` (csv), `type`, `priority`, `assigned_agent_id`, `assigned_agent_group`, `assigned_developer`,
`subsystem`, `component`, `milestone_id`, `repository`, `label`, `requirement_id`, `parent_task_id`,
`blocked=true`, `include_archived=true`, `q` (title/number/description substring). `sort`: `priority`, `-updated_at`
(default), `created_at`, `due_date`, `number`, `status`.

Task (stored and returned):

```json
{ "task_id": "tsk_…", "project_id": "…", "number": 12, "key": "TASK-12",
  "title": "…", "description": "…", "acceptance_criteria": [{"id": "ac1", "text": "…", "met": false, "evidence": null}],
  "type": "feature", "subsystem": null, "component": null, "priority": "medium", "severity": null,
  "status": "backlog", "status_changed_at": "…",
  "assigned_developer": null, "assigned_agent_id": null, "assigned_agent_group": null,
  "repository": "owner/repo", "target_branch": "feature/x",
  "pull_requests": [{"repository": "owner/repo", "number": 4}], "commits": [{"repository": "owner/repo", "sha": "abc1234"}],
  "issues": [{"repository": "owner/repo", "number": 9}],
  "requirement_ids": [], "defect_ids": [], "test_case_ids": [], "test_plan_ids": [],
  "parent_task_id": null, "labels": [], "estimate_hours": null, "actual_duration_seconds": null,
  "milestone_id": null, "due_date": null, "external_refs": [], "metadata": {},
  "blocked_reason": null, "created_at": "…", "created_by": "…", "updated_at": "…", "updated_by": "…", "version": 1 }
```

`acceptance_criteria` entries: `{id, text, met, evidence}` where `evidence` is null or
`{kind: "qa_execution"|"qa_run"|"automated_report"|"note", ref?, note?, by, at}`. Up to 50 criteria.
`TaskDetail` adds: `subtasks` (summaries), `dependencies` (`{prerequisites, dependents}` with `satisfied`),
`blocked_by` (unsatisfied gating prerequisites), `allowed_transitions` (after policy and dependency checks,
each `{to, allowed, reason?}`), `requirements` (summaries), `milestone` (summary).

Transitions:

* Must be an edge of `TRANSITIONS` not disabled by policy → otherwise `409 invalid_transition`.
* Entering a `WORK_STATUSES` status or `ready_for_qa` with unsatisfied gating prerequisites → `409 dependencies_incomplete`
  unless `override: true` **and** policy `allow_dependency_override`; overrides need `reason` and are audited.
* `ready_for_qa` with `require_acceptance_criteria_for_qa` requires at least one criterion.
* `verified` requires every acceptance criterion `met` with evidence (`409 acceptance_criteria_unmet`).
* `blocked` requires `reason` (stored in `blocked_reason`; cleared when leaving blocked).
* Every transition writes `TASKHIST` `{type:"transition", from, to, reason, override, actor}`; edits write
  `{type:"update", changes:{field:{from,to}}}`.

Exported Python functions (used by other modules, keep signatures):

```python
tasks.get_task(account_id, project_id, task_id, *, consistent=False) -> dict  # raw item, 404 if missing
tasks.create_task(account_id, project_id, payload: dict, actor: str, *, source: str = "user") -> dict
tasks.transition_task(account_id, project_id, task_id, to: str, actor: str, *, actor_type="user",
                      reason=None, override=False, expected_version=None) -> dict
tasks.update_links(account_id, project_id, task_id, actor: str, *, add: dict[str, list], source: str) -> dict
tasks.load_tasks(account_id, project_id) -> list[dict]   # bounded, account-checked
tasks.summary(task: dict) -> dict                         # TaskSummary
```

`actor_type` is `"user" | "agent" | "github" | "sync" | "system"`; non-user actors can never reach `verified`/`completed`.

## 3. Dependencies — `work/dependencies.py`

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/dependencies` | `{prerequisites, dependents}` |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/dependencies` | `{task_id, project_id?, type}` 201 |
| DELETE | `/v1/projects/{projectId}/tasks/{taskId}/dependencies/{prerequisiteTaskId}` | |
| GET | `/v1/projects/{projectId}/dependency-graph` | `{nodes, edges}`; edge `from` = prerequisite, `to` = dependent; cross-project nodes flagged |

Cross-project dependencies are allowed only between projects of the same account. A new gating edge that
closes a cycle (DFS over gating edges, bounded) → `409 dependency_cycle` with the cycle path. Parent/child
cycles and depth > `MAX_SUBTASK_DEPTH` are rejected the same way (`parent_task_id` in PATCH).
`dependencies.unsatisfied(account_id, project_id, task_id) -> list[dict]` is exported for tasks/jobs.

## 4. Saved views — `work/views.py`

`GET|POST /v1/projects/{projectId}/task-views`, `DELETE /v1/projects/{projectId}/task-views/{viewId}`.
A view is `{view_id, name, filters: {…same keys as list filters…}, sort, layout: "list"|"board"}`; max 50 per project.

## 5. Requirements — `work/requirements.py`

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/requirements` | `status`, `type`, `priority`, `q` |
| POST | `/v1/projects/{projectId}/requirements` | 201, number `REQ-<n>`, version 1 snapshot |
| GET | `/v1/projects/{projectId}/requirements/{requirementId}` | detail + linked tasks/test cases/defects |
| PATCH | `/v1/projects/{projectId}/requirements/{requirementId}` | content change → new `REQV` snapshot |
| POST | `/v1/projects/{projectId}/requirements/{requirementId}/transition` | `{to, reason?}` per `REQUIREMENT_TRANSITIONS` |
| GET | `/v1/projects/{projectId}/requirements/{requirementId}/versions` | |
| GET | `/v1/projects/{projectId}/requirements/{requirementId}/versions/{version}` | |
| GET | `/v1/projects/{projectId}/requirements/{requirementId}/traceability` | chain below |
| GET | `/v1/projects/{projectId}/traceability` | matrix: requirement → tasks → PRs → tests → QA → verified |

Requirement: `{requirement_id, number, key:"REQ-3", project_id, title, description, business_justification,
acceptance_criteria:[{id,text}], type, priority (TASK_PRIORITIES minus backlog), status, version,
test_case_ids, defect_ids, repositories, created_*, updated_*}`. Linked tasks are tasks whose `requirement_ids`
contain it (bounded read).

`verified` requires: at least one linked task, every linked non-cancelled task `verified`/`completed`, and
(when test cases are linked) the latest QA result of each linked test case `passed`. Code alone never verifies.
Traceability returns per requirement `{tasks:[{task, pull_requests:[{…state, merged}], automated:{passed,failed},
manual:{passed,failed,not_run}, verified}], test_cases, defects:{open, closed}, verdict, explanation:[…]}`.

## 6. Milestones — `work/milestones.py`

`GET|POST /v1/projects/{projectId}/milestones`, `GET|PATCH /v1/projects/{projectId}/milestones/{milestoneId}`.
Milestone: `{milestone_id, key:"MS-2", name, description, target_date, status, requirement_ids, test_plan_ids,
depends_on (milestone ids), completion_criteria:[{id,text,met}], release_candidate_id (QA RC link), version}`.
Tasks join via `task.milestone_id`; defects via linked tasks' `defect_ids`.

`MilestoneProgress` (detail and list): counts by status group (`open`, `in_development`, `blocked`,
`ready_for_qa`, `verified`, `completed`, `cancelled`), `development_percent` and `verification_percent`
(`percentage()`: `null` when there are no tasks — never a fabricated 0/100), `outstanding_defects`,
`qa_progress` (linked plans' `PlanProgress`), `pull_requests` (from tasks), `readiness` (latest QA assessment
status of `release_candidate_id`, if any) and `explanation: string[]` describing exactly how each number was computed
and what is unknown.

## 7. Overview, task dashboard — `work/overview.py`

`GET /v1/projects/{projectId}/work/overview` and `GET /v1/work/overview` (all projects, bounded):
`{open, ready_for_development, assigned, in_development, blocked, code_review, ready_for_qa, qa_failed, verified,
sync_failures, requirements:{total, verified, with_tasks, coverage_percent}, milestones:[{milestone summary + progress}],
links: {…filtered view query strings…}}`.

## 8. Defect-to-task — `work/corrective.py`

| Method | Path | Notes |
| --- | --- | --- |
| POST | `/v1/qa/projects/{projectId}/defects/{defectId}/corrective-task` | 201 new / 200 existing (`created:false`) |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/retest` | recommendation |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/request-retest` | moves linked defect(s) to `ready_for_retest` |

Corrective task: type `defect`, title `Fix DEF-n: …`, description with reproduction steps/expected/actual from the
defect, `defect_ids:[defectId]`, `test_case_ids` from the defect, evidence ids attached as acceptance-criterion
evidence references, default acceptance criterion "Defect DEF-n retest passes", optional `assigned_agent_id`,
`priority` mapped from severity. Dedupe: conditional put of `CORR#<defectId>` (one corrective task per defect,
across retries, sync events and concurrent requests). The defect gains `corrective_task_id` (additive attribute).
Retest recommendation: when the task is `ready_for_qa` or later and linked PRs are merged / automated results pass,
recommend `ready_for_retest`; never closes or verifies the defect.

## 9. Task GitHub association — `work/task_github.py`

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/github` | linked + detected PRs/commits/issues with synced state |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/github-issue-draft` | `{title, body, labels, new_issue_url}` (read-only fallback) |

Detection is read-only, from the synchronized GitHub store of the project's repositories: a PR/commit/branch whose
title, branch name or message contains the task key (`TASK-12`) is "detected"; detected items are shown, not linked,
until a user links them (PATCH lists).

## 10. Integrations — `integrations/*`

| Method | Path | Module |
| --- | --- | --- |
| GET | `/v1/integrations` | connections |
| POST | `/v1/integrations/trello` | connections: `{name, api_key, token, app_secret?}` → verify, discover, store secret; 201 |
| GET | `/v1/integrations/{connectionId}` | connections |
| PATCH | `/v1/integrations/{connectionId}` | connections: `name`, `write_enabled`, `write_permissions`, `auto_sync`; audited |
| POST | `/v1/integrations/{connectionId}/credentials` | connections: rotate (verify first) |
| POST | `/v1/integrations/{connectionId}/disconnect` | connections: delete our webhooks + schedule secret deletion |
| GET | `/v1/integrations/{connectionId}/containers` | connections: boards (Trello) |
| GET | `/v1/integrations/{connectionId}/containers/{containerId}` | lists, labels, members, custom fields |
| GET | `/v1/integrations/{connectionId}/bindings` | connections |
| POST | `/v1/integrations/{connectionId}/bindings` | connections: `{container_id, project_id, mappings…}` 201 |
| GET/PATCH/DELETE | `/v1/integrations/{connectionId}/bindings/{bindingId}` | connections (DELETE unbinds; never deletes external data) |
| POST | `/v1/integrations/{connectionId}/bindings/{bindingId}/sync` | connections: enqueue manual sync, 202 |
| GET | `/v1/integrations/{connectionId}/sync-runs` | connections |
| GET | `/v1/integrations/conflicts` | conflicts: `project_id`, `status` |
| POST | `/v1/integrations/conflicts/{conflictId}/resolve` | conflicts: `{resolution}` |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/external-actions` | external_actions |
| POST | `/v1/qa/projects/{projectId}/defects/{defectId}/external-actions` | external_actions |
| GET | `/v1/projects/{projectId}/github-issues` | github_issues: synced issues of the project's repos + link state |
| POST | `/v1/projects/{projectId}/tasks/import/github-issues` | github_issues: `{repo_id, numbers[]}` → tasks (deduped) |
| HEAD/POST | `/v1/integrations/trello/webhooks/{connectionId}` | **public**, `integrations/webhook.py`, own Lambda |

Connection: `{connection_id, provider, name, status, external_account:{id, username}, capabilities:[…],
write_enabled:false, write_permissions:[], auto_sync:false, token_expires_at?, webhooks_enabled, last_sync_at,
last_error, created_at, created_by, version}` — never any credential.

Binding: `{binding_id, connection_id, container_id, container_name, project_id, list_status_map:{listId:status},
label_priority_map:{labelId:priority}, label_type_map:{labelId:type}, field_ownership:{field:owner},
status_sync_policy:"none", allowed_move_lists:[listId], completion_lists:[listId], import_comments:true,
import_members:true, webhook_id?, last_sync:{…}, version}`.

External actions body: `{connection_id, action, …}` with `action` ∈ `create_card` (`binding_id`, `list_id?`),
`update_card`, `move_card` (`list_id` must be in `allowed_move_lists`; a `completion_lists` target also requires
the task `verified`/`completed` *and* `status_sync_policy = export_verified_only`), `comment` (`body`),
`link_pull_request` (`repository`, `number`), `qa_comment` (`execution_id` or `note`). Every action requires
`write_enabled` **and** the action's capability in `write_permissions` **and** the discovered capability, else
`403 external_write_disabled`. No delete/archive/close action exists.

Sync semantics (`integrations/sync.py`, processor `integrations/processor.py`, queue `integration-sync`):
initial import, incremental (`since` = last provider change marker), webhook-driven, manual and scheduled
reconciliation. Each `XRES` keeps `{task_id, base:{field:value-hash}, external_marker, sync_version, provenance:{op,
by, at, event_id}}`. Import applies only `external`-owned fields; export pushes only `midnight_labs`-owned fields;
a `shared` field changed on both sides since `base` creates a `CONFLICT`. Loop prevention: our own writes record
the resulting hash and are ignored when echoed back. Duplicate webhook events are dropped via `WHEVT` (TTL);
out-of-order events are resolved by re-reading the item from the provider. 429 → retry with backoff via queue
visibility; 401 → connection `revoked`, sync stops, user notified.

## v0.5.1 additions — WIP limits and task branches

Additive only; existing requests and responses are unchanged. Details: `docs/work/wip-limits.md` and
`docs/work/branches.md`.

* Work settings: `allow_wip_override` (bool, default false), `project_wip_limit` (int 1–10000 or null),
  `capability_groups` (`[{name, capability?, agent_ids?, wip_limit?}]`, ≤20). Stage `wip_limits` are now enforced.
* Limits are enforced on transition, assignment (`PATCH`), creation and job dispatch: `409 wip_limit_reached`
  with `details.violations`. Overrides (only with `allow_wip_override`, users only, reason required):
  transition `override` + `reason`; `PATCH` `wip_override` + `override_reason`; dispatch `wip_override` +
  `wip_override_reason`. Audited as `work.task_wip_override` / `execution.job_wip_override`.
* `allowed_transitions` entries add `wip_limited`, `wip`; dispatch preview adds `wip`, candidates `wip_limited`.
* Tasks: `branches` (`[{repository, base_branch?, branch, worktree_id?, job_ids, source, added_at}]`, ≤20;
  `[]` for old tasks), editable via `PATCH`.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/projects/{projectId}/work/wip` | limits with current counts |
| POST | `/v1/projects/{projectId}/work/wip/reconcile` | rebuild count items |
| GET | `/v1/wip` | account-wide limits with counts |
| GET | `/v1/wip/settings` | host / agent / agent-profile limits |
| PUT | `/v1/wip/settings` | `expected_version` |
| GET | `/v1/projects/{projectId}/tasks/{taskId}/branches` | branches, jobs, commits, PRs, warnings |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/branches` | add/merge a branch |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/branches/remove` | remove a branch |
| POST | `/v1/projects/{projectId}/tasks/{taskId}/branches/sync-github` | import detected GitHub branches |
| GET | `/v1/projects/{projectId}/branches` | project branch map with warnings |
