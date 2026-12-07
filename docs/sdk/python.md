# Python SDK (`pjsmidnightlabs`)

Stdlib-only (Python ≥ 3.9), version 2.1.0, in `sdk/python`. Install from the repo:

```bash
pip install "git+https://github.com/paulj3000/pjsmidnightlabs.git#subdirectory=sdk/python"
# or, in a checkout: pip install -e sdk/python
```

Configure with environment variables (never hard-code keys):

```bash
export PML_API_URL=https://<api-id>.execute-api.<region>.amazonaws.com/v1/report
export PML_API_KEY=pml_live_xxxx         # from the dashboard, shown once
# export PML_DISABLED=1                  # turn reporting into a no-op
```

```python
from pjsmidnightlabs import Reporter, report

report("Builder Agent", "Started PJS-142", {"project": "PJS", "ticket": "PJS-142"}, status="in_progress")

with Reporter(background=True, outbox_path="pml-outbox.sqlite3") as pml:
    pml.report("QA Agent", "Tests passed", {"passed": 128}, status="success")
    pml.flush()  # wait for the background queue (optional; close() flushes too)
```

`Reporter(api_url=None, api_key=None, *, timeout=5.0, max_retries=3, backoff_base=0.5, backoff_max=30.0,
background=False, outbox_path=None, raise_errors=False, enabled=None, max_queue_size=10000)`

* `report(agent, message, data=None, *, status=None, context=None, idempotency_key=None) -> ReportResult` (`ok`,
  `status_code`, `message_id`, `error`, `queued`, `attempts`, `permanent`, `idempotency_key`). By default it **never
  raises** — reporting must not break your agent. `raise_errors=True` raises `RuntimeError` instead.
* `heartbeat(agent, *, status=None, context=None, message=None) -> ReportResult` — sends `"event": "heartbeat"`
  (see below). `message` is optional.
* Retries 429/5xx/network errors with exponential backoff + full jitter (honours `Retry-After`); never retries
  400/401/403/404/405/413/415/422. Each report gets a stable `Idempotency-Key`, so retries cannot create duplicates.
* `background=True`: reports are queued in memory (`max_queue_size`) and sent by a daemon thread; `report()` returns
  immediately with `queued=True`. If the queue is full the report is dropped and `error="queue full"` is returned.
* `outbox_path`: durable mode. Every report is first appended to a local SQLite outbox, then delivered (inline, or
  by the background thread). Transient failures stay in the outbox with backoff and survive restarts; permanent
  failures (e.g. 422) are moved aside as dead letters. `flush_outbox()` delivers due entries now.
* Local checks before sending (failures are permanent, never retried): `agent` non-empty and ≤ 128 chars, `message`
  required except for heartbeats, `status` non-empty and ≤ 64 chars, `data` a dict, `context` a dict with known keys
  only, body ≤ 32 KiB. Messages longer than 8,192 chars are truncated with `…`.
* Non-JSON values in `data` (datetimes, sets, Decimals, NaN) are converted safely; the key is masked in `repr()`.
* The module-level `report(agent, message, data=None, *, status=None, context=None)` uses a process-wide reporter
  from `PML_API_URL`/`PML_API_KEY` (`context` since 2.1) — use a `Reporter` for heartbeats.

## v0.2 context fields

`context` is a dict whose keys are sent as **top-level** report fields. Allowed keys: `project_id`, `assignment`,
`session_id`, `host`, `ai`, `git`, `execution`, `metadata`. Unknown keys are rejected locally (permanent failure);
keys whose value is `None` are dropped. The SDK does not validate the values themselves — the server does (rules in
[../api/rest-api.md](../api/rest-api.md#reporting)), and a rejected value comes back as a permanent `422`.

```python
from pjsmidnightlabs import Reporter

pml = Reporter(background=True, outbox_path=".pml-outbox.sqlite3")
ctx = {
    "project_id": "prj_01jexampleproject000000000",
    "assignment": "Implement login form validation (PJS-142)",
    "session_id": "run-2026-12-07-001",
    "host": {"hostname": "build-runner-01", "os": "Ubuntu 24.04"},
    "git": {"repository": "demo-org/web", "branch": "feature/login-form"},
    "execution": {"started_at": "2026-12-07T09:00:00Z"},
}
pml.report("Builder Agent", "Started PJS-142", status="working", context=ctx)
pml.report(
    "Builder Agent",
    "Opened PR #42",
    status="reviewing",
    context={**ctx, "git": {**ctx["git"], "commit_sha": "3f2a9c1", "pull_request": 42}},
)
```

The server replaces `host`, `ai`, `git` and `execution` as a whole with the newest report that contains them, so send
the complete object each time (as above), not just the changed key.

## Structured context (SDK 2.1, server v0.5.1)

`ReportContext` describes where and how a piece of work ran. Every field is optional and it is sent as one additive
`context` object; calls that do not use it produce exactly the same bodies as SDK 2.0.

```python
from pjsmidnightlabs import Reporter, ReportContext

pml.report(
    "Builder Agent",
    "Opened PR #42",
    status="reviewing",
    context=ReportContext(
        host_id="hst_…",
        agent_id="agp_…",
        project_id="prj_…",
        task_id="tsk_…",
        job_id="job_…",
        attempt=1,
        session_id="run-2026-12-07-001",
        repository="demo-org/web",
        branch="feature/login-form",
        commit_sha="3f2a9c1",
        pull_request=42,
        provider="claude",
        model="<model name>",
        duration_seconds=81.5,
        resource_usage={"cpu_seconds": 12.3, "max_memory_bytes": 104857600, "process_count": 3},
        provider_costs={"cost_usd": 0.42, "input_tokens": 1200, "output_tokens": 300},
    ),
)
```

| Field | Server rule |
|---|---|
| `host_id`, `project_id`, `task_id`, `job_id` | platform ids (`hst_`, `prj_`, `tsk_`, `job_` + 26 lowercase base32) |
| `agent_id` | `agt_` + 32 hex (reporting agent) or `agp_` + 26 (agent profile) |
| `attempt` | integer 1–1000 |
| `session_id` | 1–128 of `A-Z a-z 0-9 . _ : @ / -` |
| `repository`, `branch`, `commit_sha`, `pull_request` | same rules as the v0.2 `git` object |
| `provider` (lower-cased), `model` | 1–64 / 1–128 safe characters |
| `duration_seconds` | number, 0 – 366 days |
| `resource_usage` | `cpu_seconds`, `max_memory_bytes`, `process_count`, `output_bytes`, `disk_written_bytes` (non-negative, bounded) |
| `provider_costs` | `cost_usd`, `input_tokens`, `output_tokens`, `total_tokens`, `cache_read_tokens`, `cache_write_tokens` |

* Unknown keys are rejected (locally by the SDK, and with `422` by the server).
* Identifiers are **labels**: they are format-checked, stored and shown, but never grant access. A project id of
  another account never links your agent to that project; a project-scoped API key still refuses other projects
  (`403 key_project_mismatch`).
* `provider_costs` are the values your provider reported. The dashboard labels them *provider reported*; they are not
  billing and not exact unless your provider says so.
* `project_id`, `session_id`, the git fields and `provider`/`model` also fill the v0.2 fields when you did not send
  those (an explicit v0.2 value wins; a conflicting `project_id` / `session_id` is a `422`).
* A plain dict works too: v0.2 keys keep their top-level form, the structured-only keys (`host_id`, `job_id`, …) go
  into `context`.
* **Older servers**: a server that predates `context` answers `422 validation_error` naming the unknown field
  `context`. The SDK then resends the report once (same `Idempotency-Key`) without the object, moving `project_id`,
  `session_id`, the git fields and `provider`/`model` to their v0.2 top-level form. Nothing else is lost.

## Heartbeats

```python
pml.heartbeat("Builder Agent")  # {"agent": ..., "event": "heartbeat"}
pml.heartbeat("Builder Agent", status="working", context={"session_id": "run-2026-12-07-001"})
```

A heartbeat updates the agent's connectivity (`last_heartbeat_at`) and, if given, its status and context, but adds no
message to the history and does not flood the activity timeline (only an agent starting or resuming heartbeats after
being offline is recorded, and those events are hidden by default).

Cadence: send one more often than the heartbeat **warning** threshold — account preference
`heartbeat_warning_minutes` (default 5) or the project setting of the same name. An agent becomes `late` after the
warning threshold and `offline` after `heartbeat_offline_minutes` (default 15). Every 1–2 minutes is a reasonable
choice with the defaults. Heartbeats count against the per-minute rate limit and daily quota like any report.

The SDK has no built-in heartbeat timer; run `heartbeat()` from your own loop or thread. With `outbox_path` set,
heartbeats go through the durable outbox too, so heartbeats that could not be delivered are sent later (and then
count as fresh contact when they arrive).

## Compatibility

v0.1 calls (`report(agent, message, data, status=…)`) are unchanged and remain valid against the v0.2 server. The
v0.2 fields are optional; older SDK versions simply do not send them. SDK 2.1 sends byte-identical bodies to 2.0
unless structured context is used, and falls back automatically against servers that predate it.

## Changelog

* **2.1.0** — optional structured context (`ReportContext`, additive `context` object); automatic fallback for older
  servers; module-level `report()` accepts `context`. No breaking changes.
* **2.0.0** — v0.2 context fields, heartbeats, QA reports.

Examples for curl, JavaScript, Node and PowerShell are on the in-app *Integration* page and in
[the integration guide](../orchestrator/integration-guide.md).
