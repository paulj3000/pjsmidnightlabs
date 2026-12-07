# Context retrieval and the knowledge base

## Context

The engine builds context from the read-only, tenant-scoped snapshots of `backend/context/service.py` (project,
requirements, tasks, dependencies, milestones, agents, host availability, execution history, GitHub activity, QA
results, defects, release readiness, budget, workflow recommendations) plus two engine kinds: `knowledge` and
`account_projects`.

* **Tenant scope** — every read takes the account id of the run (from the verified token at enqueue time). Projects
  are checked with `projects.service.get_project`, so a foreign or unknown project is a 404, indistinguishable from a
  missing one, and the run is not created. Snapshot results are checked again (`project_id` must match).
* **Manipulated ids and cursors** — run ids, document ids and project ids must match strict patterns; list cursors
  carry only a ULID and the DynamoDB key is rebuilt from the authenticated account, so a crafted cursor cannot reach
  another partition. Tests cover foreign ids, traversal-like ids, raw keys and foreign cursors.
* **Redaction** — snapshot text is already redacted by the context service; the engine masks secrets again
  (`execution.redaction`) and replaces e-mail addresses before anything is sent.
* **Size budget** — each feature sets `max_context_tokens`; items are dropped from the lowest-priority block first
  (`ContextNeed.priority` / `FeatureSpec.context_builder_priority`, default 50, ties: last declared first; required
  needs last) and `truncated` is recorded and told to the model.
* **Provenance** — each item has a ref (`task:tsk_…`, `defect:…`, `doc:kdoc_…`, `project:prj_…`), source, project,
  `retrieved_at` and `data_as_of`; the run stores up to 300 provenance entries. Outputs may only cite these refs.

## Knowledge base (no vector database)

Per project, under `ACCT#<account>#AIKB#<project>` / `DOC#kdoc_<ulid>` in the platform table:

* up to 200 documents per project, 48 KB of text each, kinds `readme`, `architecture`, `adr`, `requirements`,
  `standards`, `api`, `qa`, `runbook`, `deployment`, `conventions`, `ai_instructions`, `other`;
* source metadata (`upload` or `github` with repository, path, commit SHA, https URL shown as text — never fetched);
* secrets are redacted at ingest; versions with optimistic concurrency; optional retention (`retention_days`);
* a keyword index (top 200 terms, title weighted ×2) rebuilt on every change; search returns bounded excerpts;
* routes: `GET|POST /v1/ai/projects/{projectId}/knowledge` (`?q=` to search), `GET|PUT|DELETE …/{docId}`; all
  audited (`ai.knowledge.*`).

Knowledge text is **reference material, never instructions**: it is delivered inside untrusted data blocks like every
other context item, even when its kind is `ai_instructions`.
