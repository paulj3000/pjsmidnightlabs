# Workflow rules and recommendations

A deterministic rules engine (`backend/rules/`) watches platform activity and either **recommends** an action for a
person to apply or, for a few safe actions you opt into, performs it. There is no rule language and no user code:
a rule is one catalogue trigger, optional exact-match conditions and one catalogue action with validated parameters.
Decision record: [ADR-0028](../architecture/adr/0028-rules-engine-recommend-first.md).

Pages: **Orchestrator → Rules** (list, create, edit, activate/deactivate, dry run, execution history) and
**Orchestrator → Recommendations** (pending recommendations to apply or dismiss).

## Catalogue

Triggers (from activity events):

| Trigger | Fires when | Conditions |
| --- | --- | --- |
| `agent.available` | An agent becomes available | `agent_id` |
| `github.pr_opened` | A pull request is opened | `repository`, `branch` |
| `github.checks_passed` | Required checks pass | `repository`, `branch` |
| `qa.execution_failed` | A QA execution fails | — |
| `task.dependency_completed` | A prerequisite task completes | — |
| `host.offline` | A host goes offline | `host_id` |
| `job.failed` | A job fails | `agent_profile_id`, `host_id` |
| `qa.test_passed` | A QA test passes | `case_id` |
| `defect.verified` | A defect is verified | — |
| `task.ready_for_qa` | A task becomes ready for QA | — |

Actions:

| Action | Triggers | Automatic allowed | Effect |
| --- | --- | --- | --- |
| `notify` | all | yes | Stored notification (`severity`, `message`, `notification_type`) |
| `reevaluate_blocked` | dependency completed, QA test passed, defect verified | yes | Re-checks blocked tasks' dependencies |
| `flag_jobs` | host offline | yes | Adds an investigation flag to the host's active jobs (no status change) |
| `recommend_transition` | PR opened, checks passed, ready for QA, job failed | no | Recommends a task status (`to_status`; never `verified`/`completed`) |
| `recommend_corrective_task` | QA execution failed | no | Recommends creating a corrective task for the defect |
| `recommend_external_update` | defect verified, ready for QA, PR opened | no | Recommends updating the linked Trello card / issue |

The spec examples map to the catalogue as follows: *assigned agent available → notify*; *PR opens → recommend Code
Review*; *checks pass → evaluate QA eligibility (recommend transition)*; *QA fails → recommend corrective task*;
*dependency completes → re-evaluate blocked tasks*; *host offline → flag jobs*; *job fails → notify*; *QA test passes →
re-evaluate*; *defect verified → recommend external update*.

`GET /v1/rules/catalogue` returns the catalogue with labels, condition keys and parameter schemas.

## Modes

* `recommend` (default) — a `REC#` recommendation is stored; a person applies or dismisses it. Applying performs the
  action through the owning service (Task Manager, corrective tasks, integrations) **with that person as the actor**,
  so all normal checks (dependencies, evidence, write permissions) apply.
* `automatic` — only for `notify`, `reevaluate_blocked` and `flag_jobs`. Anything that changes a task, creates work or
  writes externally is recommend-only.

No rule can approve, dispatch, cancel or create a job, change execution settings, verify or complete a task, or close
a defect.

## Safety properties

* **Idempotent:** a conditional `RULEKEY#<sha256(rule_id|event_id)>` guard means a redelivered event never runs a rule
  twice.
* **Loop prevention:** events caused by a rule carry `origin: rule` and never trigger rules; anything recorded while a
  rule runs is ignored (depth 1).
* **Fail-safe:** rules run from `record_activity` and can never block or fail the original request.
* **Bounded:** at most 50 rules per account; one bounded query per event; most events match no trigger and cost
  nothing.
* **Scoped:** a rule is account-wide or limited to one `project_id`.
* **Audited:** rule changes are audited; every evaluation is written to the rule's execution history (`RULEEXEC#`,
  90 days) with the outcome (`performed`, `recommended`, `skipped`, `failed`).

## Dry run

`POST /v1/rules/{ruleId}/dry-run {event}` (Rules → rule → **Dry run**) evaluates the rule against a sample event and
returns whether it matches and the planned action, without writing anything.

## Example

```json
{
  "name": "Recommend code review when a PR opens",
  "trigger": "github.pr_opened",
  "conditions": { "repository": "example-org/example-app" },
  "action": "recommend_transition",
  "parameters": { "to_status": "code_review" },
  "mode": "recommend",
  "enabled": true
}
```

## Turning automation off

Deactivate a rule (`enabled: false`) or switch it to `recommend`. Pending recommendations stay until dismissed
(they expire after 90 days).
