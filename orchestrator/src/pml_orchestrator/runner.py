"""Execution of one claimed job: validation → worktree → agent process → completion report.

Coordination rules (contract §A, spec §22):
* the lease is renewed every ``lease_seconds / 3``; ``409 stale_lease`` (or failing to renew before the lease
  expires) stops the agent immediately and nothing more is reported for that attempt — the server owns it;
* ``cancel_requested`` / ``cancel: true`` (lease response), ``cancel_job_ids`` (heartbeat) and emergency stop
  cancel gracefully (SIGTERM, then SIGKILL after the grace period) and report ``cancelled``;
* disconnected-host safety: a watchdog thread per running job stops the agent's whole process tree once it ran
  ``max_offline_seconds`` without a successful lease renewal (assignment ``limits.max_offline_seconds``, which
  the local ``[watchdog]`` configuration can only lower), when the lease could not be renewed before it expires,
  or when the host credential is rejected (revoked / host disabled). Such a job is marked locally and reported
  ``interrupted`` with ``side_effects_possible`` (→ ``recovery_required``) as soon as the website answers
  again; it is never retried automatically;
* local limits: maximum duration and job expiry (timer), provider-reported ``max_tokens`` / ``max_cost_usd``
  (one usage path: every stdout line goes to the provider adapter's ``parse_event``; the cumulative
  provider-reported usage it returns feeds :meth:`JobRunner.report_usage`, which enforces the limits locally and
  is reported as ``usage`` on every lease renewal), required resource limits and minimum free disk space
  (refused before start, stopped while running). Providers with a native spending cap also receive
  ``limits.max_cost_usd`` through ``CommandContext.max_cost_usd``;
* events carry a monotonic ``seq`` per attempt (persisted), are batched (≤200 per request) and retried;
* the completion is persisted locally *before* it is sent and retried until the server acknowledges it
  (``complete`` is idempotent per job attempt).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pml_orchestrator.api import ApiError, DuplicateRequest, OrchestratorClient, StaleLease, utc_now_iso
from pml_orchestrator.config import DEFAULT_MAX_OFFLINE_SECONDS, MAX_OFFLINE_SECONDS_LIMIT, Config
from pml_orchestrator.executor import Execution, build_env, write_prompt_file
from pml_orchestrator.providers import CommandContext, adapter_for_job
from pml_orchestrator.redact import redact, redact_text
from pml_orchestrator.resources import Enforcement, detect_enforcement, disk_free_mb
from pml_orchestrator.safety import (
    COMMAND_TEMPLATES,
    ENV_NAME_RE,
    JOB_ID_RE,
    MAX_EVENT_MESSAGE,
    MAX_EVENTS_PER_REQUEST,
    SafetyError,
    refuse_root_execution,
)
from pml_orchestrator.state import StateStore, process_start_time
from pml_orchestrator.worktree import GitError, WorktreeManager, worktree_id

log = logging.getLogger("pml_orchestrator.runner")
_HASH_RE = re.compile(r"^(?:sha256:)?([0-9a-f]{64})$")


class JobRejected(Exception):
    """Local validation refused the job before anything was executed."""


def check_prompt_hash(prompt: str, prompt_hash: Any) -> None:
    m = _HASH_RE.match(prompt_hash or "") if isinstance(prompt_hash, str) else None
    if not m:
        raise JobRejected("prompt_hash is missing or not a sha256 digest")
    if hashlib.sha256(prompt.encode("utf-8")).hexdigest() != m.group(1):
        raise JobRejected("prompt does not match its approved prompt_hash")


def validate_assignment(job: dict[str, Any], config: Config) -> dict[str, Any]:
    """Local checks applied to every assignment, whatever the server decided. Returns effective limits."""
    if not isinstance(job.get("job_id"), str) or not JOB_ID_RE.match(job["job_id"]):
        raise JobRejected("invalid job id")
    provider, template = job.get("provider"), job.get("command_template")
    if provider not in COMMAND_TEMPLATES or template not in COMMAND_TEMPLATES[provider]:
        raise JobRejected("unknown provider or command template")
    if not isinstance(job.get("prompt"), str) or not job["prompt"].strip():
        raise JobRejected("job has no prompt")
    check_prompt_hash(job["prompt"], job.get("prompt_hash"))
    if config.operation_mode == "monitoring":
        raise JobRejected("this host is in monitoring mode and does not execute jobs")
    if not config.execution_enabled:
        raise JobRejected("execution is disabled in the local configuration")
    agent_id = job.get("agent_profile_id")
    agent = config.agents.get(agent_id or "")
    if config.operation_mode == "hybrid" and (agent is None or not agent.enabled):
        raise JobRejected("hybrid mode: agent profile is not registered for execution on this host")
    if agent is not None and not agent.enabled:
        raise JobRejected("agent profile is disabled in the local configuration")
    env_allow = job.get("env_allowlist") or []
    if not isinstance(env_allow, list) or not all(isinstance(n, str) and ENV_NAME_RE.match(n) for n in env_allow):
        raise JobRejected("invalid env_allowlist")
    limits = job.get("limits") or {}
    if not isinstance(limits, dict):
        raise JobRejected("invalid limits")
    max_duration = limits.get("max_duration_seconds") or config.max_duration_seconds
    max_output = limits.get("max_output_bytes") or config.max_output_bytes
    if (
        not isinstance(max_duration, int | float)
        or not isinstance(max_output, int)
        or max_duration <= 0
        or max_output <= 0
    ):
        raise JobRejected("invalid limits")
    max_offline = limits.get("max_offline_seconds")
    if max_offline is None:
        max_offline = DEFAULT_MAX_OFFLINE_SECONDS
    if not _positive(max_offline):
        raise JobRejected("invalid limits")
    max_tokens, max_cost = limits.get("max_tokens"), limits.get("max_cost_usd")
    if (max_tokens is not None and not _positive(max_tokens)) or (max_cost is not None and not _positive(max_cost)):
        raise JobRejected("invalid limits")
    effective_duration = min(float(max_duration), float(config.max_duration_seconds))
    expires = _expiry(job.get("expires_at", limits.get("expires_at")))
    if expires is not None:
        remaining = (expires - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise JobRejected("the job expired before it could start")
        effective_duration = min(effective_duration, remaining)
    return {
        "max_duration_seconds": effective_duration,
        "max_output_bytes": min(int(max_output), int(config.max_output_bytes)),
        # The website's bound applies; the local configuration can only make it stricter.
        "max_offline_seconds": min(
            float(max_offline), float(MAX_OFFLINE_SECONDS_LIMIT), float(config.watchdog.max_offline_seconds)
        ),
        "max_tokens": int(max_tokens) if max_tokens is not None else None,
        "max_cost_usd": float(max_cost) if max_cost is not None else None,
    }


def _command_context(
    worktree: str,
    prompt_path: str,
    max_cost_usd: float | None,
    *,
    job_dir: str | None = None,
    max_tokens: int | None = None,
    base_env: dict[str, str] | None = None,
) -> CommandContext:
    """``CommandContext`` with the job's cost cap (used by providers that have a native budget flag), its private
    job directory and the generic environment (for adapters that build their own, such as OpenCode)."""
    return CommandContext(
        worktree=worktree,
        prompt_path=prompt_path,
        max_cost_usd=max_cost_usd,
        job_dir=job_dir,
        max_tokens=max_tokens,
        base_env=base_env,
    )


COST_KINDS = ("provider_reported", "estimated", "subscription", "unknown")


def _cost_kind(usage: dict[str, Any], limits: Any, adapter_kind: str | None = None) -> str | None:
    """Completion ``usage.cost_kind``: the assignment's ``limits.cost_enforcement`` when the website sent one, else
    the adapter's own kind (OpenCode: ``estimated``), else ``provider_reported`` when the provider reported a cost.
    The website decides how it settles either way."""
    kind = limits.get("cost_enforcement") if isinstance(limits, dict) else None
    if kind in COST_KINDS:
        return str(kind)
    if adapter_kind in COST_KINDS:
        return str(adapter_kind)
    reported = usage.get("provider_reported")
    cost = reported.get("cost_usd") if isinstance(reported, dict) else None
    if not isinstance(cost, bool) and isinstance(cost, int | float) and cost >= 0:
        return "provider_reported"
    return None


def _positive(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int | float) and value > 0


def _expiry(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise JobRejected("invalid expires_at")
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise JobRejected("invalid expires_at") from None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


# ---------------------------------------------------------------- events


# The server caps an events request body at 2 MiB (orchestrator_api.handler.BODY_LIMITS); 200 events of up to
# 8000 characters can exceed that once JSON-escaped, so a batch is also bounded by its encoded size.
MAX_EVENTS_REQUEST_BYTES = 1024 * 1024


def _byte_bounded(events: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    total = 0
    for event in events:
        size = len(json.dumps(event, separators=(",", ":"), default=str)) + 1
        if out and total + size > limit:
            break
        out.append(event)
        total += size
    return out


class EventBatcher:
    def __init__(
        self,
        client: OrchestratorClient,
        state: StateStore,
        job: dict[str, Any],
        *,
        on_stale: Callable[[], None],
        flush_interval: float = 1.0,
        batch_size: int = MAX_EVENTS_PER_REQUEST,
        max_buffer: int = 5000,
    ) -> None:
        self.client = client
        self.state = state
        self.job = job
        self.on_stale = on_stale
        self.flush_interval = flush_interval
        self.batch_size = min(batch_size, MAX_EVENTS_PER_REQUEST)
        self.max_buffer = max_buffer
        self._buf: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._dropped = 0
        self._seq_next = 0
        self._seq_end = 0
        self._stop = threading.Event()
        self._stale = False
        self._thread = threading.Thread(target=self._loop, name="pml-events", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _next_seq(self) -> int:
        if self._seq_next >= self._seq_end:
            self._seq_next = self.state.reserve_seq(self.job["job_id"], int(self.job["attempt"]), 500)
            self._seq_end = self._seq_next + 500
        seq = self._seq_next
        self._seq_next += 1
        return seq

    def add(
        self,
        stream: str,
        message: str,
        *,
        level: str = "info",
        stage: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        if self._stale:
            return
        event: dict[str, Any] = {
            "at": utc_now_iso(),
            "stream": stream,
            "level": level,
            "message": redact_text(message)[:MAX_EVENT_MESSAGE],
        }
        if stage:
            event["stage"] = stage
        if data:
            event["data"] = redact(data)
        with self._lock:
            event["seq"] = self._next_seq()
            self._buf.append(event)
            if len(self._buf) > self.max_buffer:
                overflow = len(self._buf) - self.max_buffer
                del self._buf[:overflow]
                self._dropped += overflow

    def _loop(self) -> None:
        while not self._stop.wait(self.flush_interval):
            self.flush()

    def flush(self, attempts: int = 1) -> bool:
        """Send all buffered events (≤200 per request). Returns True when the buffer is empty afterwards.

        ``attempts`` bounds the number of failed (retryable) requests tolerated in this call; a failed batch stays
        buffered for the next flush.
        """
        failures = 0
        with self._send_lock:
            while not self._stale:
                with self._lock:
                    if self._dropped:
                        dropped, self._dropped = self._dropped, 0
                        self._buf.insert(
                            0,
                            {
                                "seq": self._next_seq(),
                                "at": utc_now_iso(),
                                "stream": "event",
                                "level": "warning",
                                "message": f"{dropped} output event(s) dropped locally (network backlog)",
                            },
                        )
                    batch = _byte_bounded(self._buf[: self.batch_size], MAX_EVENTS_REQUEST_BYTES)
                if not batch:
                    return True
                try:
                    self.client.send_events(
                        self.job["job_id"],
                        self.job["lease_id"],
                        int(self.job["fence"]),
                        int(self.job["attempt"]),
                        batch,
                    )
                except StaleLease:
                    self._stale = True
                    self.on_stale()
                    return False
                except ApiError as exc:
                    if exc.retryable:
                        failures += 1
                        if failures >= max(1, attempts):
                            return False
                        continue
                    log.warning("events rejected; dropping batch", extra={"fields": {"code": exc.code}})
                with self._lock:
                    del self._buf[: len(batch)]
            return False

    def close(self, attempts: int = 3) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)
        if not self._stale and not self.flush(attempts):
            with self._lock:
                remaining = len(self._buf)
            if remaining:
                log.warning("could not deliver all events", extra={"fields": {"remaining": remaining}})


# ---------------------------------------------------------------- completion


def send_completion(
    client: OrchestratorClient, state: StateStore, job_id: str, attempt: int, *, max_retries: int | None = None
) -> str:
    """Send a persisted completion. Returns the new local status (reported/abandoned/reporting)."""
    rec = state.get_job(job_id, attempt)
    if rec is None or rec.completion is None:
        return "missing"
    try:
        kwargs = {} if max_retries is None else {"max_retries": max_retries}
        client.complete(job_id, rec.completion, request_id=rec.completion_request_id, **kwargs)
    except (StaleLease, DuplicateRequest) as exc:
        if isinstance(exc, DuplicateRequest):
            state.update_job(job_id, attempt, status="reported")
            return "reported"
        state.update_job(job_id, attempt, status="abandoned", note="completion rejected: stale lease")
        return "abandoned"
    except ApiError as exc:
        if exc.retryable:
            state.update_job(job_id, attempt, note=f"completion pending: {exc.code}")
            return "reporting"
        state.update_job(job_id, attempt, status="abandoned", note=f"completion rejected: {exc.code}")
        log.error("completion rejected", extra={"fields": {"job_id": job_id, "code": exc.code}})
        return "abandoned"
    state.update_job(job_id, attempt, status="reported", note=None)
    return "reported"


def persist_completion(state: StateStore, job: dict[str, Any] | Any, body: dict[str, Any]) -> None:
    job_id = job["job_id"] if isinstance(job, dict) else job.job_id
    attempt = int(job["attempt"] if isinstance(job, dict) else job.attempt)
    state.update_job(
        job_id,
        attempt,
        status="reporting",
        outcome=body["outcome"],
        side_effects_possible=body.get("side_effects_possible", False),
        completion_json=json.dumps(body),
        completion_request_id=str(uuid.uuid4()),
        finished_at=time.time(),
    )


# ---------------------------------------------------------------- runner


# Local stops that are not a user cancellation. ``stale`` is never reported (the server says the attempt is not
# ours any more); every other kind is reported ``interrupted`` with side_effects_possible once possible.
STOP_SUMMARIES = {
    "lease_lost": "stopped locally: the lease could not be renewed before it would expire",
    "offline": "stopped locally: no successful contact with the website for too long",
    "revoked": "stopped locally: the website rejected this host's credential (revoked or host disabled)",
    "disk": "stopped locally: free disk space fell below the configured minimum",
    "shutdown": "orchestrator shut down during execution",
}
DISCONNECTED_STOPS = ("lease_lost", "offline", "revoked")
USAGE_KEYS = ("cost_usd", "input_tokens", "output_tokens", "total_tokens")


class JobRunner(threading.Thread):
    def __init__(
        self,
        job: dict[str, Any],
        *,
        config: Config,
        client: OrchestratorClient,
        state: StateStore,
        worktrees: WorktreeManager,
        on_done: Callable[[JobRunner], None] | None = None,
        event_flush_interval: float = 1.0,
        enforcement: Enforcement | None = None,
    ) -> None:
        super().__init__(name=f"job-{job.get('job_id', '?')}", daemon=True)
        self.job = job
        self.config = config
        self.client = client
        self.state = state
        self.worktrees = worktrees
        self.on_done = on_done
        self.job_id: str = job["job_id"]
        self.attempt = int(job["attempt"])
        self.stage = "claimed"
        self.lease_status = "starting"
        self.final_status: str | None = None
        self.result_outcome: str | None = None
        self._execution: Execution | None = None
        self._cancel_reason: str | None = None
        self._stop_kind: str | None = None  # "stale" | one of STOP_SUMMARIES
        self._stop_detail: str | None = None
        self._renew_stop = threading.Event()
        self._last_renewal = time.monotonic()
        self.lease_seconds = float(min(max(int(job.get("lease_seconds") or 300), 3), 3600))
        self.enforcement = enforcement
        self.limits: dict[str, Any] = {}
        self.offline = False  # no successful renewal for longer than watchdog.connectivity_timeout_seconds
        self._usage: dict[str, float] = {}
        self._usage_lock = threading.Lock()
        self._worktree: str | None = None
        self.events = EventBatcher(client, state, job, on_stale=self._on_stale, flush_interval=event_flush_interval)

    # ------------------------------------------------------------------ external control

    @property
    def agent_profile_id(self) -> str | None:
        return self.job.get("agent_profile_id")

    def running_info(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "attempt": self.attempt,
            "lease_id": self.job["lease_id"],
            "fence": int(self.job["fence"]),
            "stage": self.stage,
        }

    def cancel(self, reason: str = "cancellation requested") -> None:
        if self._cancel_reason is None:
            self._cancel_reason = reason
            log.info("job cancellation requested", extra={"fields": {"job_id": self.job_id, "reason": reason}})
        if self._execution:
            self._execution.cancel()

    def stop(self, kind: str, detail: str | None = None) -> None:
        """Stop without a user cancellation: ``stale`` (never reported) or a local stop from STOP_SUMMARIES
        (reported ``interrupted``)."""
        if self._stop_kind is None:
            self._stop_kind = kind
            self._stop_detail = detail
            log.warning("stopping job", extra={"fields": {"job_id": self.job_id, "kind": kind}})
        if self._execution:
            self._execution.interrupt()

    # ------------------------------------------------------------------ usage (provider hook)

    def report_usage(self, usage: dict[str, Any]) -> None:
        """Usage callback for providers that report consumption while the agent runs (thread-safe).

        ``usage`` is ``{"provider_reported": {"cost_usd"?, "input_tokens"?, "output_tokens"?, "total_tokens"?}}``
        (a bare dict of those keys is accepted too) with cumulative values for this run. Values only grow. When the
        assignment's ``limits.max_tokens`` / ``limits.max_cost_usd`` is reached the job is cancelled locally
        (``cancelled``, side effects possible). Without such reports those limits cannot be enforced on the host.
        """
        if not isinstance(usage, dict):
            return
        reported = usage.get("provider_reported", usage)
        if not isinstance(reported, dict):
            return
        with self._usage_lock:
            for key in USAGE_KEYS:
                value = reported.get(key)
                if _positive(value) or value == 0:
                    self._usage[key] = max(float(value), self._usage.get(key, 0.0))
            tokens = self._usage.get("total_tokens") or (
                self._usage.get("input_tokens", 0.0) + self._usage.get("output_tokens", 0.0)
            )
            cost = self._usage.get("cost_usd")
        max_tokens, max_cost = self.limits.get("max_tokens"), self.limits.get("max_cost_usd")
        if max_tokens and tokens >= max_tokens:
            self.cancel(f"token limit reached locally: {int(tokens)} of {max_tokens} tokens (provider-reported)")
        elif max_cost and cost is not None and cost >= max_cost:
            self.cancel(f"cost limit reached locally: {cost:.4f} of {max_cost:.4f} USD (provider-reported)")

    def usage_report(self) -> dict[str, Any] | None:
        """``usage`` for lease renewals (additive contract field). Only sent once the provider reported usage
        (the server knows the elapsed time itself), so hosts without usage reports send the v0.5 body."""
        execution = self._execution
        with self._usage_lock:
            if execution is None or not execution._started or not self._usage:
                return None
            reported = {k: (round(v, 6) if k == "cost_usd" else int(v)) for k, v in self._usage.items()}
        return {
            "provider_reported": reported,
            "elapsed_seconds": round(time.monotonic() - execution._started, 1),
        }

    def _on_output(self, adapter: Any, stream: str, text: str) -> None:
        """Forward output; feed stdout lines to the provider adapter's ``parse_event``.

        This is the only usage path: ``adapter.parse_event(line) -> {kind, usage?, ...}`` returns the cumulative
        provider-reported usage (``usage.provider_reported`` shape), which goes to :meth:`report_usage` (local
        limits) and from there into the next lease renewal's ``usage``. The adapter's ``usage_callback`` is not
        used by the runner, so a change is never counted twice."""
        self.events.add(stream, text, stage="agent")
        if stream != "stdout":
            return
        try:
            event = adapter.parse_event(text)
        except Exception:  # a parser bug must never stop output handling
            return
        usage = event.get("usage") if isinstance(event, dict) else None
        if isinstance(usage, dict) and usage:
            self.report_usage(usage)

    # ------------------------------------------------------------------ watchdog

    @property
    def max_offline_seconds(self) -> float:
        return float(self.limits.get("max_offline_seconds") or self.config.watchdog.max_offline_seconds)

    def watchdog_check(self, now: float | None = None) -> str | None:
        """One watchdog pass over the running agent. Returns the stop kind it triggered, if any."""
        execution = self._execution
        if execution is None or self._stop_kind or self.final_status:
            return None
        now = time.monotonic() if now is None else now
        execution.track_tree()
        silent = now - self._last_renewal
        if silent >= self.config.watchdog.connectivity_timeout_seconds and not self.offline:
            self.offline = True
            log.warning(
                "no contact with the website", extra={"fields": {"job_id": self.job_id, "seconds": int(silent)}}
            )
            self.events.add(
                "event",
                f"no contact with the website for {int(silent)} s; the job is stopped after "
                f"{int(self.max_offline_seconds)} s without contact",
                level="warning",
            )
        if silent >= self.max_offline_seconds:
            self.stop(
                "offline",
                f"stopped locally: no successful contact with the website for {int(silent)} s "
                f"(max_offline_seconds {int(self.max_offline_seconds)})",
            )
            return "offline"
        minimum = self.config.resources.min_free_disk_mb
        if minimum > 0:
            try:
                free = disk_free_mb(self._worktree or self.config.state_dir)
            except OSError:
                free = None
            if free is not None and free < minimum:
                self.stop("disk", f"stopped locally: free disk space {free} MB is below the minimum of {minimum} MB")
                return "disk"
        return None

    def _watchdog_loop(self) -> None:
        interval = float(self.config.watchdog.check_interval_seconds)
        while not self._renew_stop.wait(interval):
            try:
                self.watchdog_check()
            except Exception:
                log.exception("watchdog check failed", extra={"fields": {"job_id": self.job_id}})

    def _check_resources(self) -> None:
        """Refuse to start when a required limit cannot be enforced or the disk is (nearly) full."""
        enforcement = self.enforcement
        missing = enforcement.unenforceable_required() if enforcement else []
        if missing:
            raise JobRejected("required resource limits cannot be enforced on this host: " + ", ".join(missing))
        minimum = self.config.resources.min_free_disk_mb
        if minimum > 0:
            repo = self.config.repositories.get(self.job.get("working_directory_ref") or "")
            try:
                free = disk_free_mb(repo.worktree_root if repo else self.config.state_dir)
            except OSError:
                raise JobRejected("free disk space could not be determined") from None
            if free < minimum:
                raise JobRejected(f"free disk space {free} MB is below the configured minimum of {minimum} MB")

    def _on_stale(self) -> None:
        log.warning("stale lease: stopping job", extra={"fields": {"job_id": self.job_id}})
        self.stop("stale")

    # ------------------------------------------------------------------ lease

    def _contact_ok(self) -> None:
        self._last_renewal = time.monotonic()
        if self.offline:
            self.offline = False
            log.info("contact with the website restored", extra={"fields": {"job_id": self.job_id}})
            self.events.add("event", "contact with the website restored")

    def _renew(self) -> None:
        try:
            resp = self.client.renew_lease(
                self.job_id,
                self.job["lease_id"],
                int(self.job["fence"]),
                status=self.lease_status,
                stage=self.stage,
                usage=self.usage_report(),
            )
        except StaleLease:
            self._on_stale()
            return
        except DuplicateRequest:
            self._contact_ok()
            return
        except ApiError as exc:
            if exc.status in (401, 403):
                # Credential revoked or host disabled: this host may no longer act for the job.
                self.stop("revoked")
                return
            if time.monotonic() - self._last_renewal > self.lease_seconds * 0.9:
                log.error(
                    "lease could not be renewed in time", extra={"fields": {"job_id": self.job_id, "code": exc.code}}
                )
                self.stop("lease_lost")
            return
        self._contact_ok()
        if not isinstance(resp, dict):
            return
        if resp.get("cancel"):
            reason = str(resp.get("cancel_reason") or "cancelled")[:64]
            self.cancel(f"cancelled by the website ({redact_text(reason)})")
        elif resp.get("cancel_requested"):
            self.cancel("cancellation requested by the website")

    def renew_interval(self) -> float:
        # Renew often enough that a healthy connection never comes near the offline bound.
        return max(0.5, min(self.lease_seconds, self.max_offline_seconds) / 3)

    def _renew_loop(self) -> None:
        interval = self.renew_interval()
        while not self._renew_stop.wait(interval):
            self._renew()

    # ------------------------------------------------------------------ main

    def run(self) -> None:
        renewer = threading.Thread(target=self._renew_loop, name=f"lease-{self.job_id}", daemon=True)
        watchdog = threading.Thread(target=self._watchdog_loop, name=f"watchdog-{self.job_id}", daemon=True)
        prompt_path: str | None = None
        job_dir = os.path.join(self.config.state_dir, "jobs", f"{self.job_id}-{self.attempt}")
        try:
            self.events.start()
            try:
                limits = validate_assignment(self.job, self.config)
                self.limits = limits
                refuse_root_execution()
                if self.enforcement is None:
                    self.enforcement = detect_enforcement(self.config)
                self._check_resources()
            except (JobRejected, SafetyError) as exc:
                self._finish("failed", summary=f"refused by the host: {exc}", side_effects=False)
                return
            self.stage = "starting"
            self.state.update_job(self.job_id, self.attempt, status="preparing")
            self._renew()
            renewer.start()
            if self._stopped_before_execution():
                return
            try:
                adapter = adapter_for_job(self.config, self.job["provider"], self.agent_profile_id)
                self.stage = "worktree"
                plan = self.worktrees.plan(self.job)
                self.events.add("event", "creating worktree", stage="worktree", data={"branch": plan.branch})
                worktree = self.worktrees.create(plan, self.job_id)
                self._worktree = worktree
                self.state.update_job(self.job_id, self.attempt, worktree=worktree, branch=plan.branch)
                prompt_path = write_prompt_file(os.path.join(self.config.state_dir, "prompts"), self.job["prompt"])
                base_env = build_env(self.job.get("env_allowlist"), self.config.env_allowlist)
                spec = adapter.build_command(
                    self.job["command_template"],
                    self.job.get("parameters") or {},
                    _command_context(
                        worktree,
                        prompt_path,
                        limits.get("max_cost_usd"),
                        job_dir=job_dir,
                        max_tokens=limits.get("max_tokens"),
                        base_env=base_env,
                    ),
                )
                env = spec.env if spec.env is not None else base_env
                for notice in spec.notices:
                    level = "warning" if notice.startswith("WARNING") else "info"
                    self.events.add("event", notice, level=level, stage="agent")
            except (SafetyError, GitError, OSError) as exc:
                self._finish("failed", summary=f"preparation failed: {redact_text(str(exc))[:500]}", side_effects=False)
                return
            if self._stopped_before_execution():
                return
            execution = Execution(
                spec,
                cwd=worktree,
                env=env,
                prompt_path=prompt_path,
                max_duration_seconds=limits["max_duration_seconds"],
                max_output_bytes=limits["max_output_bytes"],
                on_output=lambda stream, text: self._on_output(adapter, stream, text),
                grace_seconds=self.config.cancel_grace_seconds,
                log_path=os.path.join(self.config.log_dir, "jobs", f"{self.job_id}-{self.attempt}.log"),
                max_log_bytes=self.config.resources.max_log_bytes,
                enforcement=self.enforcement,
                scope_unit=f"pml-job-{self.job_id}-{self.attempt}",
            )
            # From here on the agent may change things: record that before starting it.
            self.state.update_job(
                self.job_id, self.attempt, status="running", side_effects_possible=True, started_at=time.time()
            )
            self.stage = "agent"
            self.lease_status = "running"
            self._execution = execution
            pid = execution.start()
            self.state.update_job(self.job_id, self.attempt, pid=pid, pid_start=process_start_time(pid))
            watchdog.start()
            isolation = self.enforcement.isolation if self.enforcement else "none"
            self.events.add(
                "event",
                f"agent started ({self.job['provider']}); isolation: {isolation}; "
                f"stops after {int(self.max_offline_seconds)} s without contact",
                stage="agent",
            )
            self._renew()
            if self._cancel_reason:
                execution.cancel()
            if self._stop_kind:
                execution.interrupt()
            result = execution.wait()
            self.stage = "finishing"
            self.state.update_job(self.job_id, self.attempt, status="finishing", pid=None)
            if self._stop_kind == "stale":
                self._abandon("execution stopped: stale lease")
                return
            parsed = adapter.parse_output(result.stdout_tail)
            reason = result.reason
            outcome = result.outcome
            if outcome == "completed" and adapter.error_event_fails_run and parsed.get("provider_error"):
                # Exit 0 but the agent reported an error event (OpenCode's success contract: exit 0 and no error).
                outcome, reason = "failed", "the agent reported an error"
            if result.outcome == "interrupted" and self._stop_kind in STOP_SUMMARIES:
                reason = self._stop_detail or STOP_SUMMARIES[self._stop_kind]
            elif result.outcome == "cancelled" and self._cancel_reason:
                reason = self._cancel_reason
            summary = parsed.get("summary") or reason or ""
            if reason and parsed.get("summary"):
                summary = f"{reason}. {parsed['summary']}"
            extra: dict[str, Any] = {"branch": plan.branch, "exit_code": result.exit_code}
            usage: dict[str, Any] = {
                "estimated": {"duration_seconds": result.duration_seconds, "output_bytes": result.output_bytes}
            }
            if parsed.get("usage"):
                usage.update(parsed["usage"])
            elif (report := self.usage_report()) is not None:
                usage["provider_reported"] = report["provider_reported"]
            if (kind := _cost_kind(usage, self.job.get("limits"), adapter.reported_cost_kind)) is not None:
                usage["cost_kind"] = kind
            extra["usage"] = usage
            with contextlib.suppress(GitError, OSError):
                st = self.worktrees.status(worktree)
                extra["worktree"] = {
                    "worktree_id": worktree_id(plan.repository_ref, worktree),
                    "repository_ref": plan.repository_ref,
                    "branch": st["branch"],
                    "head_sha": st["head_sha"],
                    "dirty": st["dirty"],
                    "uncommitted_files": st["uncommitted_files"],
                }
                extra["commits"] = self.worktrees.commits_since(worktree, plan.start_point)
            if result.truncated:
                self.events.add("event", "output was truncated at the local size limit", level="warning")
            self._finish(outcome, summary=summary, side_effects=True, **extra)
        except Exception as exc:
            log.exception("job runner failed", extra={"fields": {"job_id": self.job_id}})
            ran = self._execution is not None
            self._finish(
                "interrupted" if ran else "failed",
                summary=f"orchestrator error: {type(exc).__name__}",
                side_effects=ran,
            )
        finally:
            self._renew_stop.set()
            if prompt_path:
                with contextlib.suppress(OSError):
                    os.unlink(prompt_path)
            # Per-job agent state (OpenCode HOME, sessions, snapshots, credentials copies) never outlives the job.
            shutil.rmtree(job_dir, ignore_errors=True)
            if self.on_done:
                self.on_done(self)

    def _stopped_before_execution(self) -> bool:
        if self._stop_kind == "stale":
            self._abandon("lease lost before execution")
            return True
        if self._stop_kind == "shutdown":
            self._finish("interrupted", summary="orchestrator shutting down before execution", side_effects=False)
            return True
        if self._stop_kind:
            summary = (self._stop_detail or STOP_SUMMARIES.get(self._stop_kind, "stopped locally")) + (
                " (before the agent started)"
            )
            self._finish("interrupted", summary=summary, side_effects=False)
            return True
        if self._cancel_reason:
            self._finish("cancelled", summary=self._cancel_reason, side_effects=False)
            return True
        return False

    def _abandon(self, note: str) -> None:
        self.events.close(attempts=1)
        self.state.update_job(self.job_id, self.attempt, status="abandoned", note=note, finished_at=time.time())
        self.final_status = "abandoned"

    def _finish(self, outcome: str, *, summary: str, side_effects: bool, **extra: Any) -> None:
        if outcome == "interrupted" and self._stop_kind == "shutdown":
            summary = summary or "orchestrator shut down during execution"
        self.result_outcome = outcome
        self.events.add(
            "event",
            f"job finished: {outcome}",
            level="info" if outcome == "completed" else "warning",
            stage="finishing",
        )
        disconnected = self._stop_kind in DISCONNECTED_STOPS
        if self._stop_kind == "stale":
            self.events.close(attempts=1)
            self._abandon("lease lost")
            return
        if not disconnected:
            self.events.close()
        body: dict[str, Any] = {
            "lease_id": self.job["lease_id"],
            "fence": int(self.job["fence"]),
            "attempt": self.attempt,
            "outcome": outcome,
            "summary": redact_text(summary)[:4000],
            "side_effects_possible": bool(side_effects),
        }
        for key, value in extra.items():
            if value is not None:
                body[key] = redact(value)
        persist_completion(self.state, self.job, body)
        if disconnected:
            # Recorded locally first; the website may be unreachable for a while. One attempt now, then the
            # service retries each poll cycle (reconciliation after reconnect). Never retried as a job.
            self.state.update_job(self.job_id, self.attempt, note=f"stopped locally: {self._stop_kind}")
            self.events.close(attempts=1)
            self.final_status = send_completion(self.client, self.state, self.job_id, self.attempt, max_retries=0)
        else:
            self.final_status = send_completion(self.client, self.state, self.job_id, self.attempt)
        log.info(
            "job finished",
            extra={"fields": {"job_id": self.job_id, "outcome": outcome, "reported": self.final_status}},
        )
