"""HTTPS client for the host-facing Orchestrator API (contract §A). Standard library only.

* ``Authorization: Bearer <host credential>`` (enrollment token for ``register`` only);
* every mutating request carries ``X-PML-Request-Id`` (UUID4, reused across retries of the same logical
  request so the server's duplicate protection works) and ``X-PML-Timestamp`` (fresh per attempt);
* exponential backoff with full jitter on network errors, 5xx and 429 (``Retry-After`` honoured);
* no retry on other 4xx. ``409 stale_lease`` raises :class:`StaleLease`; ``409 duplicate_request`` raises
  :class:`DuplicateRequest` (the earlier attempt reached the server).

Headers and credentials are never logged.
"""

from __future__ import annotations

import json
import logging
import random
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib import error, request
from urllib.parse import quote, urlparse

from pml_orchestrator import __version__
from pml_orchestrator.config import LOOPBACK_HOSTS
from pml_orchestrator.redact import redact_text

log = logging.getLogger("pml_orchestrator.api")
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable


class NetworkError(ApiError):
    def __init__(self, message: str) -> None:
        super().__init__(0, "network_error", message, retryable=True)


class StaleLease(ApiError):
    """The lease/fence is no longer ours: stop executing this job immediately."""


class DuplicateRequest(ApiError):
    """The server already processed this request id (an earlier attempt got through)."""


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class OrchestratorClient:
    def __init__(
        self,
        api_url: str,
        credential: str | None,
        *,
        timeout: float = 15.0,
        max_retries: int = 4,
        backoff_base: float = 1.0,
        backoff_max: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        use_env_proxy: bool = True,
    ) -> None:
        parsed = urlparse(api_url)
        if not (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS)):
            raise ValueError("api_url must use https")
        self.api_url = api_url.rstrip("/")
        self._credential = credential
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self._sleep = sleep
        self._rng = rng
        handlers: list[Any] = [] if use_env_proxy else [request.ProxyHandler({})]
        self._opener = request.build_opener(*handlers)
        self.lease_usage_supported = True  # cleared when the server rejects the additive lease ``usage`` field

    def __repr__(self) -> str:
        return f"OrchestratorClient({self.api_url!r})"

    def set_credential(self, credential: str) -> None:
        self._credential = credential

    # ------------------------------------------------------------------ transport

    def backoff(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after is not None:
            return min(self.backoff_max, max(0.0, retry_after))
        cap = min(self.backoff_max, self.backoff_base * (2**attempt))
        return self._rng() * cap  # full jitter

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        token: str | None = None,
        max_retries: int | None = None,
        request_id: str | None = None,
    ) -> Any:
        """Send one logical request (with retries). Returns the envelope's ``data``."""
        auth = token or self._credential
        if not auth:
            raise ApiError(0, "not_registered", "no host credential; run 'pml-orchestrator register'")
        url = self.api_url + path
        mutating = method != "GET"
        rid = request_id or str(uuid.uuid4())
        payload = None if body is None else json.dumps(body, separators=(",", ":"), default=str).encode()
        retries = self.max_retries if max_retries is None else max_retries
        attempt = 0
        while True:
            headers = {
                "Authorization": f"Bearer {auth}",
                "Accept": "application/json",
                "User-Agent": f"pml-orchestrator/{__version__}",
            }
            if payload is not None:
                headers["Content-Type"] = "application/json"
            if mutating:
                headers["X-PML-Request-Id"] = rid
                headers["X-PML-Timestamp"] = utc_now_iso()
            req = request.Request(url, data=payload, method=method, headers=headers)  # noqa: S310 - https/loopback only
            try:
                with self._opener.open(req, timeout=self.timeout) as resp:
                    raw = resp.read(MAX_RESPONSE_BYTES + 1)
                    return self._decode_success(raw)
            except error.HTTPError as exc:
                failure = self._http_error(exc)
                if attempt > 0 and failure.code == "duplicate_request":
                    raise DuplicateRequest(409, "duplicate_request", failure.message) from None
                if not failure.retryable or attempt >= retries:
                    raise failure from None
                delay = self.backoff(attempt, _retry_after(exc))
            except (error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                failure = NetworkError(redact_text(f"{type(reason).__name__}: {reason}")[:300])
                if attempt >= retries:
                    raise failure from None
                delay = self.backoff(attempt)
            log.warning(
                "api request failed; retrying",
                extra={
                    "fields": {
                        "path": _route(path),
                        "status": failure.status,
                        "code": failure.code,
                        "delay": round(delay, 2),
                    }
                },
            )
            self._sleep(delay)
            attempt += 1

    @staticmethod
    def _decode_success(raw: bytes) -> Any:
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ApiError(0, "response_too_large", "response exceeded the size limit")
        if not raw:
            return {}
        try:
            body = json.loads(raw)
        except ValueError:
            raise ApiError(0, "invalid_response", "response was not JSON") from None
        if isinstance(body, dict) and "success" in body and "data" in body:
            return body["data"]
        return body

    @staticmethod
    def _http_error(exc: error.HTTPError) -> ApiError:
        status = exc.code
        code, message = "http_error", f"HTTP {status}"
        try:
            body = json.loads(exc.read(64 * 1024) or b"{}")
            err = body.get("error") if isinstance(body, dict) else None
            if isinstance(err, dict):
                code = str(err.get("code") or code)[:64]
                message = redact_text(str(err.get("message") or message))[:500]
        except (ValueError, OSError):
            pass
        retryable = status >= 500 or status == 429
        if status == 409 and code == "stale_lease":
            return StaleLease(status, code, message)
        return ApiError(status, code, message, retryable=retryable)

    def reachable(self) -> tuple[bool, str]:
        """Unauthenticated connectivity probe (any HTTP answer means the API is reachable)."""
        url = self.api_url + "/v1/orchestrator/config"
        req = request.Request(url, method="GET", headers={"User-Agent": "pml-orchestrator"})  # noqa: S310
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return True, f"HTTP {resp.status}"
        except error.HTTPError as exc:
            return True, f"HTTP {exc.code}"
        except (error.URLError, TimeoutError, OSError) as exc:
            return False, redact_text(str(getattr(exc, "reason", exc)))[:200]

    # ------------------------------------------------------------------ contract §A

    def register(self, enrollment_token: str, facts: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/v1/orchestrator/register", facts, token=enrollment_token, max_retries=2)

    def get_config(self) -> dict[str, Any]:
        return self.request("GET", "/v1/orchestrator/config")

    def heartbeat(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/v1/orchestrator/heartbeat", payload, max_retries=1)

    def claim(self, max_jobs: int = 1) -> list[dict[str, Any]]:
        # A claim is not idempotent server-side; a retried claim keeps its request id so a lost response can
        # only surface as duplicate_request (the claimed job then expires back to the queue pre-execution).
        try:
            data = self.request("POST", "/v1/orchestrator/jobs/claim", {"max_jobs": max_jobs}, max_retries=1)
        except DuplicateRequest:
            return []
        jobs = data.get("jobs") if isinstance(data, dict) else None
        return [j for j in jobs if isinstance(j, dict)] if isinstance(jobs, list) else []

    def renew_lease(
        self,
        job_id: str,
        lease_id: str,
        fence: int,
        status: str | None = None,
        stage: str | None = None,
        usage: dict[str, Any] | None = None,
        *,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"lease_id": lease_id, "fence": fence}
        if status:
            body["status"] = status
        if stage:
            body["stage"] = stage
        path = f"/v1/orchestrator/jobs/{quote(job_id, safe='')}/lease"
        if usage and self.lease_usage_supported:
            try:
                return self.request("POST", path, {**body, "usage": usage}, max_retries=max_retries)
            except ApiError as exc:
                # A server without the additive ``usage`` field answers 422: renew without it from now on.
                if exc.status != 422:
                    raise
                self.lease_usage_supported = False
        return self.request("POST", path, body, max_retries=max_retries)

    def send_events(
        self, job_id: str, lease_id: str, fence: int, attempt: int, events: list[dict[str, Any]]
    ) -> dict[str, Any]:
        body = {"lease_id": lease_id, "fence": fence, "attempt": attempt, "events": events}
        try:
            return self.request("POST", f"/v1/orchestrator/jobs/{quote(job_id, safe='')}/events", body, max_retries=3)
        except DuplicateRequest:
            return {"accepted": 0, "duplicates": len(events)}

    def complete(
        self, job_id: str, body: dict[str, Any], *, request_id: str | None = None, max_retries: int = 6
    ) -> dict[str, Any]:
        # Idempotent per job attempt on the server, so retries are always safe.
        return self.request(
            "POST",
            f"/v1/orchestrator/jobs/{quote(job_id, safe='')}/complete",
            body,
            max_retries=max_retries,
            request_id=request_id,
        )

    def report_worktrees(self, worktrees: list[dict[str, Any]]) -> dict[str, Any]:
        return self.request("POST", "/v1/orchestrator/worktrees", {"worktrees": worktrees}, max_retries=1)

    def rotate_credentials(self) -> dict[str, Any]:
        return self.request("POST", "/v1/orchestrator/credentials/rotate", {}, max_retries=2)

    def unregister(self) -> dict[str, Any]:
        return self.request("POST", "/v1/orchestrator/unregister", {}, max_retries=2)


def _retry_after(exc: error.HTTPError) -> float | None:
    value = exc.headers.get("Retry-After") if exc.headers else None
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _route(path: str) -> str:
    """Path without ids, for logs."""
    return "/".join("{id}" if part.startswith("job_") else part for part in path.split("/"))
