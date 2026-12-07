# AI context interfaces (v0.6 preparation)

Status: **interfaces only**. v0.5.1 ships a read-only context service (`backend/context/service.py`); there is no AI
subsystem, no model call and no new route. This document defines how a future AI subsystem (planning assistance,
release summaries, recommendations) must obtain project context and what it may never do.

## The context service

Every function takes `(account_id, project_id, …)`, is read-only and returns a bounded **snapshot**:

| Function | Kind | Source modules | Notes |
|---|---|---|---|
| `project_info` | `project` | `projects.service` | name, status, counts of linked repositories/agents |
| `requirements` | `requirements` | `work.requirements` | open first; description clipped; counts of criteria/tests |
| `tasks(status=)` | `tasks` | `work.tasks` | task summaries; assigned developer omitted |
| `dependencies` | `dependencies` | `work.dependencies` | edges with `gating` flag |
| `milestones` | `milestones` | `work.milestones` | active first, nearest target date first |
| `agents` | `agents` | `projects.service`, `dashboard.queries` | linked reporting agents, observed connectivity only |
| `host_availability` | `host_availability` | `hosts.hosts`, `execution.settings` | status, free slots, provider names; no hostnames/OS/errors |
| `execution_history` | `execution_history` | `execution.jobs` | status/timing/attempt; no prompts, parameters, logs, results |
| `github_activity` | `github_activity` | `activity.service` | event type/title/repository; no actors, URLs, details |
| `qa_results` | `qa_results` | `qa.overview` | coverage, recent runs, latest automated reports |
| `defects(open_only=)` | `defects` | `qa.defects` | most severe first; no reproduction steps or evidence |
| `release_readiness` | `release_readiness` | requirements + tasks + defects | `ready` / `not_ready` / `unknown` with reasons |
| `budget_info` | `budget` | `execution.budgets` (optional) | limits only; `available: false` when the module is absent |
| `workflow_recommendations` | `workflow_recommendations` | `rules.store` | pending recommendations of the project |

Snapshot shape:

```json
{
  "kind": "tasks",
  "project_id": "prj_…",
  "available": true,
  "items": [ … ],
  "count": 25, "total": 140, "limit": 25, "truncated": true,
  "provenance": {"sources": ["work.tasks"], "generated_at": "2026-12-07T10:00:00Z", "data_as_of": "2026-12-07T09:58:12Z"},
  "redactions": ["secrets masked in free text", "free text clipped to 500 characters", "assigned developer omitted"],
  "explanation": "Open tasks before closed ones."
}
```

Single-object snapshots use `data` instead of (or beside) `items`. `provenance` and `explanation` exist so that every
statement an AI makes can be traced to a named source and a point in time; `truncated` tells it when it has not seen
everything (and `release_readiness` refuses to say `ready` on truncated data).

### Guarantees

* **Tenant scoping**: `account_id` must be the *authenticated* account (never a value from a prompt, a model output or
  a request body). The project must belong to it; otherwise every function raises `404 not_found` — identical for
  unknown and foreign projects, so ids cannot be probed. Loaded items are re-checked against the account.
* **Bounds**: `limit` is clamped to `1..MAX_LIMIT[kind]` (default 25); free text is clipped to 500 characters,
  titles to 200.
* **Redaction**: only whitelisted fields leave the module. Free text passes through the platform secret masking
  (`execution.redaction.redact_text`) and e-mail addresses are replaced by `[email]`. Prompts, logs, job results,
  credentials, hostnames, OS details, people's identities and provider output are never included.
* **Read-only**: no function writes, dispatches, approves, applies or notifies (a test asserts no table writes).

## Rules for a future AI subsystem

1. **Least privilege.** The AI subsystem receives snapshots, not database or API access. It calls only the functions
   it needs for the feature, with the smallest `limit`, and never receives raw items. New context needs a new,
   reviewed snapshot function with the same guarantees — not a wider existing one.
2. **The caller supplies the tenant.** `account_id` comes from the signed-in user's session; `project_id` from a
   validated route. Model output is never used as an id for another call without the same validation.
3. **Recommendations require user authorization.** An AI result is at most a *recommendation* stored through the
   existing recommendation path (`rules.store.create_recommendation` semantics: `status: pending`, expiry, audit).
   Only a signed-in user applying it (`POST /v1/recommendations/{id}/apply` and its permission checks) changes
   anything. There is no auto-apply mode for AI recommendations.
4. **AI providers never inherit execution permissions.** The AI subsystem has no host credential, no API key with
   write scope, and cannot call job dispatch, approval, emergency-stop, settings, enrollment, integration writes or
   any `/v1/orchestrator/*` route. A recommendation to start a job becomes a pending job proposal that still goes
   through the normal submit → approve → dispatch path with the user's own permissions and the account's execution
   gates (remote execution off by default, approval, emergency stop).
5. **Explainability.** Every AI statement shown to a user must cite the snapshot `kind`, its `provenance.sources` and
   `data_as_of`, and must say when a snapshot was `truncated` or `available: false`.
6. **Honesty about costs.** Budget snapshots contain limits, not spend. Estimated costs are never presented as exact;
   only provider-reported costs are hard-enforceable.
7. **No secret egress.** Snapshots are already redacted; the AI subsystem must not add other sources (logs, prompts,
   evidence files) to a model request without a reviewed redaction step of its own. Secrets are never sent to a
   model provider.
8. **Audit.** Each AI request records the account, the user, the snapshot kinds used and the resulting
   recommendation ids in the audit log (not the snapshot contents).

## Not in scope for v0.5.1

No routes expose these snapshots (they are Python interfaces only), no model is called, and no data leaves the
platform. AI Project Manager / QA Manager features remain excluded.
