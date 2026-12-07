# Integrating an orchestrator (or any agent runner)

The Orchestrator codebase is **not** in this repository and was not modified. This guide gives the exact changes to
make there.

## 1. Configuration
Create a key in the dashboard (*API Keys → Create*), store it in your secret store / CI secret, and expose it as:

```
PML_API_URL=https://<api-id>.execute-api.<region>.amazonaws.com/v1/report
PML_API_KEY=pml_live_...
```

Never commit the key, put it in logs, or pass it on command lines.

## 2. Replace the S3 writer
If the orchestrator writes `agents/{project}/{agent}/{file}.json` to S3 today, replace that call (keep it temporarily
behind a flag if you want both during cut-over):

```python
# orchestrator/reporting.py  (new module)
from pjsmidnightlabs import Reporter

_reporter = Reporter(background=True, outbox_path=".pml-outbox.sqlite3")


def report_status(
    agent: str,
    message: str,
    *,
    project: str | None = None,
    status: str | None = None,
    context: dict | None = None,  # optional v0.2 fields, see section 3
    **extra,
):
    data = {k: v for k, v in {"project": project, **extra}.items() if v is not None}
    _reporter.report(agent, message, data or None, status=status, context=context)


def heartbeat(agent: str, *, status: str | None = None, context: dict | None = None):
    _reporter.heartbeat(agent, status=status, context=context)


def shutdown():
    _reporter.close()
```

Then, at each lifecycle point:

| Event | Call |
| --- | --- |
| Agent starts a ticket | `report_status("Builder Agent", "Started PJS-142", project="PJS", status="in_progress", ticket="PJS-142")` |
| Progress | `report_status(name, "Implemented API handler", status="in_progress", step=3, total_steps=7)` |
| Success | `report_status(name, "PR opened", status="success", pull_request=url)` |
| Failure | `report_status(name, f"Failed: {exc.__class__.__name__}", status="failed", error=str(exc)[:500])` |
| Blocked / waiting | `report_status(name, "Waiting for review", status="blocked")` |

Register `shutdown()` with `atexit` (or call it at the end of the run) so queued reports are flushed.

## 3. Agent context (v0.2, optional)

The report accepts optional top-level fields that let the dashboard show what an agent is working on and match it to
GitHub. All are optional; omit what you do not know. Full rules: [REST API](../api/rest-api.md#reporting).

| Field | Example | Used for |
| --- | --- | --- |
| `status` | `"working"` | Reported status (normalised: `in_progress` → `working`, `done` → `completed`, …) |
| `event` | `"heartbeat"` | Connectivity only, no message (see section 4) |
| `project_id` | `"prj_01jexampleproject000000000"` | Links the agent to an existing project (copy the id from the dashboard) |
| `assignment` | `"Implement login form (PJS-142)"` | Shown on agent and project pages |
| `session_id` | `"run-2026-12-07-001"` | Groups reports into one execution (`GET /v1/agents/{id}/executions`) |
| `host` | `{"hostname": "build-runner-01", "os": "Ubuntu 24.04"}` | Where the agent runs |
| `ai` | `{"provider": "example-provider", "model": "example-model"}` | Which AI backend the agent uses |
| `git` | `{"repository": "demo-org/web", "branch": "feature/login-form", "commit_sha": "3f2a9c1", "pull_request": 42, "issue": 7}` | GitHub correlation and warnings |
| `execution` | `{"started_at": "2026-12-07T09:00:00Z", "completed_at": "…"}` | Execution timing; "completed without push" checks |
| `metadata` | `{"ticket": "PJS-142", "attempt": 1}` | Flat key/value extras (≤ 50 keys) |

Correlation uses only identifiers you report (never agent names). Report `git.repository` plus `git.branch` (and the
`commit_sha` / `pull_request` once known) so the dashboard can show the matching PR, checks and builds and warn when,
for example, an agent reports `completed` but nothing was pushed. Send `host`, `ai`, `git` and `execution` as
complete objects: each one replaces the previous value as a whole.

If the API key is scoped to a project, the key's project is applied automatically and a different `project_id` is
rejected (`403 key_project_mismatch`).

```python
ctx = {
    "session_id": run_id,
    "assignment": "PJS-142",
    "git": {"repository": "demo-org/web", "branch": "feature/login-form"},
    "execution": {"started_at": started_at_iso},
}
report_status("Builder Agent", "Started PJS-142", status="working", context=ctx)
report_status(
    "Builder Agent",
    "PR opened",
    status="reviewing",
    context={**ctx, "git": {**ctx["git"], "commit_sha": head_sha, "pull_request": pr_number}},
)
report_status(
    "Builder Agent",
    "Done",
    status="completed",
    context={**ctx, "execution": {**ctx["execution"], "completed_at": finished_at_iso}},
)
```

## 4. Heartbeats

A heartbeat (`{"agent": "...", "event": "heartbeat"}`, `message` optional) tells the platform the agent is alive. It
updates connectivity, and optionally status/context, without adding a message to the history. Only an agent starting
or resuming heartbeats after being offline creates a (hidden-by-default) activity event, so heartbeats do not flood
the timeline.

| Setting | Default | Effect |
| --- | --- | --- |
| `heartbeat_warning_minutes` | 5 | No contact for longer → connectivity `late` |
| `heartbeat_offline_minutes` | 15 | No contact for longer → `offline`; an agent that still reports an active status gets a `heartbeat_lost` warning |

Both are account preferences (`PATCH /v1/account`) and can be overridden per project (`settings`). "Contact" is the
latest heartbeat **or** report. Send heartbeats more often than the warning threshold (e.g. every 1–2 minutes with the
defaults) for as long as the agent runs; stop when it exits. Heartbeats count against the rate limit and daily quota.

```python
import threading


def _beat(stop: threading.Event, agent: str, interval: float = 60.0):
    while not stop.wait(interval):
        heartbeat(agent)


stop = threading.Event()
threading.Thread(target=_beat, args=(stop, "Builder Agent"), daemon=True).start()
# ... run the agent ...
stop.set()
```

An agent whose reported status is `completed`, `failed` or `offline` is not shown as offline when heartbeats stop.

## 5. Mapping from the legacy JSON
`agent` → agent name; `said`/`message`/`summary` → `message`; `code`/`state` → `status` (top level, beside `data`);
`project`, `ticket` → `data.project`, `data.ticket`; everything else → `data`. Timestamps are assigned by the server.

## 6. Other languages
```bash
curl -sS -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","message":"Started PJS-142","status":"in_progress","data":{"ticket":"PJS-142"}}'
```
```js
await fetch(process.env.PML_API_URL, { method: "POST",
  headers: { "Content-Type": "application/json", "X-API-Key": process.env.PML_API_KEY },
  body: JSON.stringify({ agent: "Builder Agent", message: "Started PJS-142", data: { status: "in_progress" } }) });
```
```powershell
Invoke-RestMethod -Method Post -Uri $env:PML_API_URL -Headers @{ "X-API-Key" = $env:PML_API_KEY } `
  -ContentType "application/json" -Body (@{ agent = "Builder Agent"; message = "Started PJS-142" } | ConvertTo-Json)
```
With v0.2 context and a heartbeat (raw HTTP):
```bash
curl -sS -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","message":"PR opened","status":"reviewing","session_id":"run-2026-12-07-001",
       "git":{"repository":"demo-org/web","branch":"feature/login-form","pull_request":42}}'
curl -sS -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","event":"heartbeat"}'
```
Browser code must never contain an API key; report from a backend.

## 7. Backward compatibility
v0.1 reports (`agent`, `message`, optional `status` and `data`) are still valid and behave as before; `data.status`
is still honoured when no top-level `status` is sent. The v0.2 fields are additive and optional. The server rejects
unknown top-level fields, so do not send new fields before the server supports them; put custom values in `data` or
`metadata`.

## 8. Verify
Run one report, then check *Agents* in the dashboard (appears within seconds). A `401` means wrong/revoked key; `422`
lists the invalid fields (`error.details`); `403 key_project_mismatch` means a project-scoped key was used with another
`project_id`; `429` means rate/quota limit (the SDK backs off automatically).
