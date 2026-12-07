# pjsmidnightlabs (Python SDK)

Dependency-free reporting client for [Pjs Midnight Labs](../../docs/sdk/python.md).

```bash
pip install ./sdk/python          # from the repository root
export PML_API_URL="https://<api-id>.execute-api.<region>.amazonaws.com/v1/report"
export PML_API_KEY="pml_live_..."
```

```python
from pjsmidnightlabs import Reporter

reporter = Reporter()  # or Reporter(api_url=..., api_key=...)
reporter.report("LAI-15", "Agent started")
reporter.report("LAI-15", "Development completed", {"project": "Learning Adventure Island", "status": "released"})
```

* Never raises into your code (unless `raise_errors=True`); returns a `ReportResult`.
* Retries network errors, timeouts, `429` and `5xx` with exponential backoff and jitter; never retries `401`/`422`/`413`.
* A stable `Idempotency-Key` is sent with every report and reused on retries.
* `background=True` publishes from a daemon thread; `outbox_path="~/.pml/outbox.sqlite3"` persists reports across crashes.
* Call `reporter.close()` (or use `with Reporter(...) as reporter:`) at shutdown to flush.

See `docs/sdk/python.md` for the full reference.
