"""The Pjs Midnight Labs ``Reporter``.

Design goals:

* ``report(agent, message, data)`` is the whole interface.
* Reporting failures never interrupt agent execution.
* Transient failures (network, timeouts, 429, 5xx) are retried with
  exponential backoff and full jitter; permanent failures (400/401/403/
  413/415/422) are not retried.
* Every report gets a stable ``Idempotency-Key`` that is reused across all
  retries (and outbox replays), so retries never create duplicates.
* Optional background publishing and a persistent SQLite outbox.
* Standard library only; the API key is never logged or shown in ``repr``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import queue
import random
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .context import (
    STRUCTURED_CONTEXT_FIELDS,
    ReportContext,
    check_structured_context,
    downgrade_payload,
    is_unknown_context_rejection,
)
from .outbox import Outbox

logger = logging.getLogger("pjsmidnightlabs")

PERMANENT_STATUSES = {400, 401, 403, 404, 405, 413, 415, 422}
MAX_AGENT_LENGTH = 128
MAX_MESSAGE_LENGTH = 8192
MAX_STATUS_LENGTH = 64
CONTEXT_FIELDS = frozenset({"project_id", "assignment", "session_id", "host", "ai", "git", "execution", "metadata"})
MAX_BODY_BYTES = 32 * 1024
USER_AGENT = "pjsmidnightlabs-python/2.1.0"


@dataclass
class ReportResult:
    """Outcome of a report. ``ok`` is True once the server accepted (202) the report."""

    ok: bool
    message_id: str | None = None
    status_code: int | None = None
    error: str | None = None
    queued: bool = False
    attempts: int = 0
    permanent: bool = False
    idempotency_key: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.ok or self.queued


class _PermanentFailure(Exception):
    pass


def _sanitize(value: Any, depth: int = 0) -> Any:
    if depth > 32:
        return str(value)
    if isinstance(value, dict):
        return {str(k): _sanitize(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_sanitize(v, depth + 1) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _derive_qa_url(api_url: str) -> str:
    if not api_url:
        return ""
    base = api_url.rstrip("/")
    if base.endswith("/v1/report"):
        return base[: -len("/v1/report")] + "/v1/qa/reports"
    return base + "/v1/qa/reports"


def _mask(key: str | None) -> str:
    if not key:
        return "<none>"
    parts = key.split("_")
    return f"pml_live_{parts[2]}_…" if len(parts) >= 4 else "<redacted>"


class Reporter:
    """Report agent activity to Pjs Midnight Labs.

    Args:
        api_url: Full reporting endpoint (``.../v1/report``). Defaults to ``$PML_API_URL``.
        api_key: Ingestion API key. Defaults to ``$PML_API_KEY``.
        timeout: Per-request timeout in seconds.
        max_retries: Retries after the first attempt for transient failures.
        backoff_base / backoff_max: Exponential backoff parameters (seconds, full jitter).
        background: Publish from a background thread; ``report()`` returns immediately.
        outbox_path: Path of an optional SQLite outbox (e.g. ``~/.pml/outbox.sqlite3``).
        raise_errors: Raise ``RuntimeError`` on failure instead of returning a failed result.
        enabled: Set False (or ``PML_DISABLED=1``) to turn reporting into a no-op.
        qa_api_url: QA report endpoint (``.../v1/qa/reports``). Defaults to ``$PML_QA_API_URL`` or is
            derived from ``api_url`` (``.../v1/report`` → ``.../v1/qa/reports``).
    """

    def __init__(
        self,
        api_url: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = 5.0,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        backoff_max: float = 30.0,
        background: bool = False,
        outbox_path: str | None = None,
        raise_errors: bool = False,
        enabled: bool | None = None,
        max_queue_size: int = 10_000,
        qa_api_url: str | None = None,
    ) -> None:
        self.api_url = (api_url or os.environ.get("PML_API_URL") or "").strip()
        self.qa_api_url = (qa_api_url or os.environ.get("PML_QA_API_URL") or "").strip() or _derive_qa_url(self.api_url)
        self._api_key = (api_key or os.environ.get("PML_API_KEY") or "").strip()
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff_base = max(0.0, backoff_base)
        self.backoff_max = max(self.backoff_base, backoff_max)
        self.raise_errors = raise_errors
        if enabled is None:
            enabled = os.environ.get("PML_DISABLED", "").lower() not in {"1", "true", "yes"}
        self.enabled = enabled
        self._config_error = self._validate_config() if enabled else None
        if self._config_error:
            logger.warning("Pjs Midnight Labs reporting disabled: %s", self._config_error)

        self.outbox = Outbox(outbox_path) if outbox_path and self.enabled else None
        self.background = background
        self._queue: queue.Queue[tuple[dict[str, Any], str] | None] = queue.Queue(maxsize=max_queue_size)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        if background and self.enabled and not self._config_error:
            self._worker = threading.Thread(target=self._run, name="pml-reporter", daemon=True)
            self._worker.start()

    # ------------------------------------------------------------------ public API

    def report(
        self,
        agent: str,
        message: str,
        data: dict[str, Any] | None = None,
        *,
        status: str | None = None,
        context: dict[str, Any] | ReportContext | None = None,
        idempotency_key: str | None = None,
    ) -> ReportResult:
        """Send a report. Never raises unless ``raise_errors=True``.

        ``status`` (e.g. ``"working"``) is sent as a top-level field beside ``data``. ``context`` is optional:

        * a ``ReportContext`` (SDK 2.1) is sent as the structured ``context`` object (host/job/task ids,
          attempt, repository, provider, duration, resource usage, provider-reported costs);
        * a dict may carry the v0.2 fields (``project_id``, ``assignment``, ``session_id``, ``host``, ``ai``,
          ``git``, ``execution``, ``metadata``), sent as top-level fields exactly as before, and/or the
          structured-only keys of ``ReportContext`` (``host_id``, ``job_id``, ...), sent in ``context``.
        """
        try:
            return self._report(agent, message, data, idempotency_key, status=status, context=context)
        except Exception as exc:  # pragma: no cover - last-resort safety net
            logger.warning("Pjs Midnight Labs report failed unexpectedly: %s", type(exc).__name__)
            if self.raise_errors:
                raise
            return ReportResult(ok=False, error="unexpected error")

    def heartbeat(
        self,
        agent: str,
        *,
        status: str | None = None,
        context: dict[str, Any] | ReportContext | None = None,
        message: str | None = None,
    ) -> ReportResult:
        """Send a heartbeat: proves the agent is alive without adding a message to its history.

        Send one more often than the account's heartbeat warning threshold (default 5 minutes).
        """
        try:
            return self._report(agent, message, None, None, status=status, context=context, event="heartbeat")
        except Exception as exc:  # pragma: no cover - last-resort safety net
            logger.warning("Pjs Midnight Labs heartbeat failed unexpectedly: %s", type(exc).__name__)
            if self.raise_errors:
                raise
            return ReportResult(ok=False, error="unexpected error")

    def flush(self, timeout: float = 30.0) -> bool:
        """Wait until queued (and due outbox) reports have been attempted. Returns True when drained."""
        deadline = time.monotonic() + timeout
        if self.outbox:
            if self._worker:
                self._wake.set()
                while time.monotonic() < deadline and self.outbox.due(1):
                    time.sleep(0.02)
            else:
                self.flush_outbox()
            return not self.outbox.due(1)
        while self._worker and self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.02)
        return self._queue.unfinished_tasks == 0

    def flush_outbox(self, limit: int = 500) -> int:
        """Attempt to deliver due outbox entries now. Returns the number delivered."""
        if not self.outbox or self._config_error:
            return 0
        delivered = 0
        for item in self.outbox.due(limit):
            result = self._send_with_retries(item.body, item.idempotency_key, retries=0, url=item.endpoint)
            if result.ok:
                self.outbox.done(item.id)
                delivered += 1
            elif result.permanent:
                self.outbox.dead_letter(item, result.error or "permanent failure")
            else:
                self.outbox.retry_later(item.id, self._backoff(item.attempts + 1), result.error or "transient")
        return delivered

    def close(self, timeout: float = 10.0) -> None:
        """Flush pending reports and stop the background worker."""
        if self._worker:
            self.flush(timeout)
            self._stop.set()
            self._wake.set()
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(None)
            self._worker.join(timeout=2)
            self._worker = None
        elif self.outbox:
            self.flush_outbox()
        if self.outbox:
            self.outbox.close()
            self.outbox = None

    def __enter__(self) -> Reporter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Reporter(api_url={self.api_url!r}, api_key={_mask(self._api_key)!r}, background={self.background})"

    # ------------------------------------------------------------------ QA reports (automated test results)

    def qa_report(self, suite: str, results: Any = None, **kwargs: Any) -> ReportResult:
        """Send an automated test report (JSON). See ``pjsmidnightlabs.qa.qa_report`` for all arguments."""
        from . import qa

        return qa.qa_report(self, suite, results, **kwargs)

    def qa_report_junit(self, path_or_xml: Any, suite: str, **kwargs: Any) -> ReportResult:
        """Send a JUnit XML report (a file path or the XML text); large files use the upload flow."""
        from . import qa

        return qa.qa_report_junit(self, path_or_xml, suite, **kwargs)

    def report_suite_failure(self, suite: str, message: str, **kwargs: Any) -> ReportResult:
        """Report that a whole suite could not run (one ``error`` result)."""
        from . import qa

        return qa.report_suite_failure(self, suite, message, **kwargs)

    def qa_session(self, suite: str, **kwargs: Any) -> Any:
        """Start a ``QASession`` that accumulates results and sends them as one report."""
        from . import qa

        return qa.QASession(self, suite, **kwargs)

    # ------------------------------------------------------------------ internals

    def _validate_config(self) -> str | None:
        if not self.api_url:
            return "PML_API_URL / api_url is not set"
        if not self._api_key:
            return "PML_API_KEY / api_key is not set"
        parts = urlsplit(self.api_url)
        local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if parts.scheme != "https" and not (parts.scheme == "http" and local):
            return "api_url must use https://"
        return None

    def _fail(self, result: ReportResult) -> ReportResult:
        if self.raise_errors:
            raise RuntimeError(f"Pjs Midnight Labs report failed: {result.error}")
        return result

    def _build_body(
        self,
        agent: Any,
        message: Any,
        data: Any,
        status: Any = None,
        context: Any = None,
        event: str = "message",
    ) -> str:
        if not isinstance(agent, str) or not agent.strip():
            raise _PermanentFailure("agent must be a non-empty string")
        if len(agent.strip()) > MAX_AGENT_LENGTH:
            raise _PermanentFailure(f"agent must be at most {MAX_AGENT_LENGTH} characters")
        if not isinstance(message, str) or not message.strip():
            message = str(message) if message is not None and str(message).strip() else None
            if message is None and event != "heartbeat":
                raise _PermanentFailure("message must be a non-empty string")
        if message is not None and len(message) > MAX_MESSAGE_LENGTH:
            message = message[: MAX_MESSAGE_LENGTH - 1] + "…"
        payload: dict[str, Any] = {"agent": agent.strip()}
        if message is not None:
            payload["message"] = message
        if event != "message":
            payload["event"] = event
        structured: dict[str, Any] = {}
        if isinstance(context, ReportContext):
            structured = context.to_dict()
        elif context is not None:
            if not isinstance(context, dict):
                raise _PermanentFailure("context must be a dict or ReportContext")
            unknown = sorted(set(context) - CONTEXT_FIELDS - STRUCTURED_CONTEXT_FIELDS, key=str)
            if unknown:
                raise _PermanentFailure(f"unknown context fields: {', '.join(map(str, unknown))}")
            # v0.2 keys keep their top-level wire form (byte-compatible with SDK 2.0); the rest is structured.
            payload.update({k: v for k, v in context.items() if v is not None and k in CONTEXT_FIELDS})
            structured = {k: v for k, v in context.items() if v is not None and k not in CONTEXT_FIELDS}
        if structured:
            problem = check_structured_context(structured)
            if problem:
                raise _PermanentFailure(problem)
        if status is not None:
            if not isinstance(status, str) or not status.strip():
                raise _PermanentFailure("status must be a non-empty string")
            if len(status.strip()) > MAX_STATUS_LENGTH:
                raise _PermanentFailure(f"status must be at most {MAX_STATUS_LENGTH} characters")
            payload["status"] = status.strip()
        if data is not None:
            if not isinstance(data, dict):
                raise _PermanentFailure("data must be a dict")
            payload["data"] = data
        if structured:
            payload["context"] = structured
        try:
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            # Be forgiving: stringify values JSON cannot represent (datetimes, sets, NaN, ...).
            body = json.dumps(_sanitize(payload), ensure_ascii=False, allow_nan=False)
        if len(body.encode("utf-8")) > MAX_BODY_BYTES:
            raise _PermanentFailure(f"report exceeds {MAX_BODY_BYTES} bytes")
        return body

    def _report(
        self,
        agent: str,
        message: str,
        data: dict[str, Any] | None,
        key: str | None,
        *,
        status: str | None = None,
        context: dict[str, Any] | None = None,
        event: str = "message",
    ) -> ReportResult:
        if not self.enabled:
            return ReportResult(ok=False, error="reporting disabled")
        if self._config_error:
            return self._fail(ReportResult(ok=False, error=self._config_error, permanent=True))
        try:
            body = self._build_body(agent, message, data, status, context, event)
        except _PermanentFailure as exc:
            logger.warning("Pjs Midnight Labs report rejected locally: %s", exc)
            return self._fail(ReportResult(ok=False, error=str(exc), permanent=True))
        return self._deliver(body, key or str(uuid.uuid4()))

    def _deliver(self, body: str, key: str, url: str | None = None) -> ReportResult:
        """Send a built body now, or hand it to the outbox / background worker (same rules for every endpoint)."""
        if self.outbox:
            if not self.outbox.add(body, key, url):
                return self._fail(ReportResult(ok=False, error="outbox full", idempotency_key=key))
            if self._worker:
                self._wake.set()
                return ReportResult(ok=False, queued=True, idempotency_key=key)
            self.flush_outbox()
            return ReportResult(ok=False, queued=True, idempotency_key=key)

        if self._worker:
            try:
                self._queue.put_nowait(({"body": body, "url": url}, key))
            except queue.Full:
                logger.warning("Pjs Midnight Labs report dropped: background queue full")
                return self._fail(ReportResult(ok=False, error="queue full", idempotency_key=key))
            return ReportResult(ok=False, queued=True, idempotency_key=key)

        result = self._send_with_retries(body, key, self.max_retries, url=url)
        return result if result.ok else self._fail(result)

    def _backoff(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after is not None:
            return min(self.backoff_max, max(0.0, retry_after))
        cap = min(self.backoff_max, self.backoff_base * (2 ** max(0, attempt - 1)))
        return random.uniform(0, cap)  # noqa: S311 - jitter, not cryptography

    def _send_once(self, body: str, key: str, url: str | None = None) -> tuple[ReportResult, float | None]:
        request = urllib.request.Request(  # noqa: S310 - URL scheme validated in _validate_config
            url or self.api_url,
            data=body.encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-API-Key": self._api_key,
                "Idempotency-Key": key,
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:  # noqa: S310
                payload = json.loads(resp.read(65536) or b"{}")
                result = ReportResult(
                    ok=True,
                    message_id=payload.get("message_id"),
                    status_code=resp.status,
                    idempotency_key=key,
                )
                if url and url != self.api_url and isinstance(payload, dict):
                    # QA endpoints: report_id / upload details are returned in ``extra``.
                    result.extra = payload
                    result.message_id = payload.get("report_id") or payload.get("message_id")
                return result, None
        except urllib.error.HTTPError as exc:
            code = exc.code
            details: Any = None
            try:
                payload = json.loads(exc.read(65536) or b"{}")
                error = (payload.get("error") or {}).get("code") or f"http_{code}"
                details = (payload.get("error") or {}).get("details")
            except (ValueError, AttributeError):
                error = f"http_{code}"
            retry_after = None
            if exc.headers and exc.headers.get("Retry-After"):
                try:
                    retry_after = float(exc.headers["Retry-After"])
                except ValueError:
                    retry_after = None
            permanent = code in PERMANENT_STATUSES
            failed = ReportResult(ok=False, status_code=code, error=error, permanent=permanent, idempotency_key=key)
            if details is not None:
                failed.extra = {"error_details": details}
            return failed, retry_after
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return ReportResult(ok=False, error=f"network error: {type(exc).__name__}", idempotency_key=key), None

    def _send_with_retries(self, body: str, key: str, retries: int, url: str | None = None) -> ReportResult:
        attempt = 0
        while True:
            attempt += 1
            result, retry_after = self._send_once(body, key, url)
            downgraded = self._downgrade_for_old_server(body, url, result)
            if downgraded is not None:
                # An older server does not know the structured ``context`` object: resend once without it.
                logger.info("Pjs Midnight Labs server does not accept structured context; resending without it")
                body = downgraded
                result, retry_after = self._send_once(body, key, url)
            result.attempts = attempt
            if result.ok or result.permanent or attempt > retries or self._stop.is_set():
                if not result.ok:
                    logger.warning(
                        "Pjs Midnight Labs report failed (%s) after %d attempt(s)%s",
                        result.error,
                        attempt,
                        " — not retrying" if result.permanent else "",
                    )
                return result
            time.sleep(self._backoff(attempt, retry_after))

    def _downgrade_for_old_server(self, body: str, url: str | None, result: ReportResult) -> str | None:
        if result.ok or (url and url != self.api_url) or '"context"' not in body:
            return None
        if not is_unknown_context_rejection(result.status_code, result.error, result.extra.get("error_details")):
            return None
        try:
            payload = json.loads(body)
        except ValueError:
            return None
        if not isinstance(payload, dict) or "context" not in payload:
            return None
        return json.dumps(downgrade_payload(payload), ensure_ascii=False, allow_nan=False)

    def _run(self) -> None:
        while not self._stop.is_set():
            if self.outbox:
                self.flush_outbox()
                self._wake.wait(timeout=1.0)
                self._wake.clear()
                continue
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if item is None:
                    return
                payload, key = item
                self._send_with_retries(payload["body"], key, self.max_retries, url=payload.get("url"))
            except Exception:  # pragma: no cover - worker must never die
                logger.warning("Pjs Midnight Labs background publish failed unexpectedly")
            finally:
                self._queue.task_done()


_default: Reporter | None = None
_default_lock = threading.Lock()


def get_default_reporter() -> Reporter:
    """A process-wide reporter configured from ``PML_API_URL`` / ``PML_API_KEY``."""
    global _default
    with _default_lock:
        if _default is None:
            _default = Reporter()
        return _default


def report(
    agent: str,
    message: str,
    data: dict[str, Any] | None = None,
    *,
    status: str | None = None,
    context: dict[str, Any] | ReportContext | None = None,
) -> ReportResult:
    """Module-level convenience: ``pjsmidnightlabs.report("LAI-15", "Agent started", status="running")``."""
    if context is None:
        return get_default_reporter().report(agent, message, data, status=status)
    return get_default_reporter().report(agent, message, data, status=status, context=context)
