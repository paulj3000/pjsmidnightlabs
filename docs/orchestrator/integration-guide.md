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


def report_status(agent: str, message: str, *, project: str | None = None, status: str | None = None, **extra):
    data = {k: v for k, v in {"project": project, **extra}.items() if v is not None}
    _reporter.report(agent, message, data or None, status=status)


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

## 3. Mapping from the legacy JSON
`agent` → agent name; `said`/`message`/`summary` → `message`; `code`/`state` → `status` (top level, beside `data`);
`project`, `ticket` → `data.project`, `data.ticket`; everything else → `data`. Timestamps are assigned by the server.

## 4. Other languages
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
Browser code must never contain an API key; report from a backend.

## 5. Verify
Run one report, then check *Agents* in the dashboard (appears within seconds). A `401` means wrong/revoked key; `422`
lists the invalid fields; `429` means rate/quota limit (the SDK backs off automatically).
