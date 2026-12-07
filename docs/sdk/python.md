# Python SDK (`pjsmidnightlabs`)

Stdlib-only (Python ≥ 3.9), in `sdk/python`. Install from the repo:

```bash
pip install "git+https://github.com/paulj3000/pjsmidnightlabs.git#subdirectory=sdk/python"
# or, in a checkout: pip install -e sdk/python
```

Configure with environment variables (never hard-code keys):

```bash
export PML_API_URL=https://<api-id>.execute-api.<region>.amazonaws.com/v1/report
export PML_API_KEY=pml_live_...          # from the dashboard, shown once
# export PML_DISABLED=1                  # turn reporting into a no-op
```

```python
from pjsmidnightlabs import Reporter, report

report("Builder Agent", "Started PJS-142", {"status": "in_progress", "project": "PJS", "ticket": "PJS-142"})

with Reporter(background=True, outbox_path="pml-outbox.sqlite3") as pml:
    pml.report("QA Agent", "Tests passed", {"status": "success", "passed": 128})
    pml.flush()  # wait for the background queue (optional; close() flushes too)
```

`Reporter(api_url=None, api_key=None, *, timeout=5.0, max_retries=3, backoff_base=0.5, backoff_max=8.0,
background=False, outbox_path=None, raise_errors=False, enabled=None, max_queue_size=1000)`

* `report(agent, message, data=None, *, idempotency_key=None) -> ReportResult` (`ok`, `status_code`, `message_id`,
  `error`, `queued`, `attempts`, `permanent`, `idempotency_key`). By default it **never raises** — reporting must not break your agent. `raise_errors=True` raises
  `ReportError` instead.
* Retries 429/5xx/network errors with exponential backoff + jitter (honours `Retry-After`); never retries 4xx
  validation/auth errors. Each report gets a stable `Idempotency-Key`, so retries cannot create duplicates.
* `background=True`: reports are queued in memory (`max_queue_size`) and sent by a daemon thread; `report()` returns
  immediately with `queued=True`. If the queue is full the report is dropped and `error="queue full"` is returned.
* `outbox_path`: durable mode. Every report is first appended to a local SQLite outbox, then delivered (inline, or
  by the background thread). Transient failures stay in the outbox with backoff and survive restarts; permanent
  failures (e.g. 422) are moved aside as dead letters. `flush_outbox()` delivers due entries now.
* Non-JSON values in `data` (datetimes, sets, Decimals, NaN) are converted safely; the key is masked in `repr()`.

Examples for curl, JavaScript, Node and PowerShell are on the in-app *Integration* page and in
[the integration guide](../orchestrator/integration-guide.md).
