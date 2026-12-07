# ADR-0012: Reported agent status is separate from observed connectivity

* Status: Accepted (v0.2)

## Context
v0.1 stored whatever free-text `status` an agent sent (`latest_status`) and judged freshness only by the last report.
An agent that reported `working` and then crashed kept showing `working` forever, and there was no way to tell
"alive but quiet" from "gone" without sending fake messages into the history.

## Decision
* Keep two independent signals (`backend/shared/agent_status.py`):
  * **Reported status** — what the agent says, normalised to `unknown, online, offline, idle, assigned, working,
    testing, reviewing, blocked, completed, failed` via a synonym table (unrecognised → `unknown`); the original text
    is preserved.
  * **Connectivity** — what the platform observes from `max(last_heartbeat_at, last_reported_at)`: `online` within
    `heartbeat_warning_minutes` (default 5), `late` up to `heartbeat_offline_minutes` (default 15), then `offline`;
    `unknown` if never seen. Thresholds are account preferences, overridable per project.
* **Effective status** combines them for display: offline wins over a non-terminal reported status; otherwise the
  reported status; otherwise `online` when connectivity is online/late. Connectivity and effective status are computed
  at read time, so changing a threshold applies immediately.
* **Heartbeats:** `POST /v1/report` accepts `"event": "heartbeat"` (message optional). A heartbeat updates
  `last_heartbeat_at` (ordered by its own `heartbeat_message_id`) and optional status/context, but adds no message to
  the history. It writes an activity event only for an agent's first heartbeat or when it comes back from offline.
* **Git and execution context:** optional `project_id`, `assignment`, `session_id`, `host`, `ai`, `git`,
  `execution` and `metadata` fields; grouped objects are replaced as a unit and ordered by `context_message_id`, so an
  older or partial report never mixes a new branch with a stale PR number. These fields drive correlation
  ([designs](../designs.md#correlation)).
* **Backward compatibility:** every new field is optional; v0.1 clients that send only `agent`/`message`/`data`
  (and `status`) behave exactly as before. Agents stored before v0.2 have no `agent_status`; it is derived from
  `latest_status` when read. The original agent and message attributes and ADR-0008 guarantees are unchanged.

## Consequences
+ A silent agent is shown as offline/late without lying about what it last said; dashboards can warn
  (`heartbeat_lost`) when an agent claiming active work stops sending heartbeats.
+ Heartbeats are cheap for history and the timeline (no message rows, few activity events).
− Each heartbeat is still a full report request (API Gateway, ingestion, SQS, processor) and counts toward the rate
  limit and daily quota; the interval should be chosen accordingly (see [cost estimate](../../deployment/cost-estimate.md)).
− Free-text statuses that do not match a synonym show as `unknown` until the agent adopts the canonical values.
