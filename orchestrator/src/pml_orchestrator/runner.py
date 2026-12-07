"""Execution of one claimed job: validation → worktree → agent process → completion report.

Coordination rules (contract §A, spec §22):
* the lease is renewed every ``lease_seconds / 3``; ``409 stale_lease`` (or failing to renew before the lease
  expires) stops the agent immediately and nothing more is reported for that attempt — the server owns it;
* ``cancel_requested`` (lease response / heartbeat) and emergency stop cancel gracefully (SIGTERM, then
  SIGKILL after the grace period);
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
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from pml_orchestrator.api import ApiError, DuplicateRequest, OrchestratorClient, StaleLease, utc_now_iso
from pml_orchestrator.config import Config
from pml_orchestrator.executor import Execution, build_env, write_prompt_file
from pml_orchestrator.providers import CommandContext, adapter_for_job
from pml_orchestrator.redact import redact, redact_text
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
    max_duration = limits.get("max_duration_seconds") or config.max_duration_seconds
    max_output = limits.get("max_output_bytes") or config.max_output_bytes
    if (
        not isinstance(max_duration, int | float)
        or not isinstance(max_output, int)
        or max_duration <= 0
        or max_output <= 0
    ):
        raise JobRejected("invalid limits")
    return {
        "max_duration_seconds": min(float(max_duration), float(config.max_duration_seconds)),
        "max_output_bytes": min(int(max_output), int(config.max_output_bytes)),
    }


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


def send_completion(client: OrchestratorClient, state: StateStore, job_id: str, attempt: int) -> str:
    """Send a persisted completion. Returns the new local status (reported/abandoned/reporting)."""
    rec = state.get_job(job_id, attempt)
    if rec is None or rec.completion is None:
        return "missing"
    try:
        client.complete(job_id, rec.completion, request_id=rec.completion_request_id)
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
        self._stop_kind: str | None = None  # "stale" | "lease_lost" | "shutdown"
        self._renew_stop = threading.Event()
        self._last_renewal = time.monotonic()
        self.lease_seconds = float(min(max(int(job.get("lease_seconds") or 300), 3), 3600))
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

    def stop(self, kind: str) -> None:
        """Stop without a user cancellation: ``stale`` / ``lease_lost`` (never reported) or ``shutdown``."""
        if self._stop_kind is None:
            self._stop_kind = kind
        if self._execution:
            self._execution.interrupt()

    def _on_stale(self) -> None:
        log.warning("stale lease: stopping job", extra={"fields": {"job_id": self.job_id}})
        self.stop("stale")

    # ------------------------------------------------------------------ lease

    def _renew(self) -> None:
        try:
            resp = self.client.renew_lease(
                self.job_id, self.job["lease_id"], int(self.job["fence"]), status=self.lease_status, stage=self.stage
            )
        except StaleLease:
            self._on_stale()
            return
        except DuplicateRequest:
            self._last_renewal = time.monotonic()
            return
        except ApiError as exc:
            if time.monotonic() - self._last_renewal > self.lease_seconds * 0.9:
                log.error(
                    "lease could not be renewed in time", extra={"fields": {"job_id": self.job_id, "code": exc.code}}
                )
                self.stop("lease_lost")
            return
        self._last_renewal = time.monotonic()
        if isinstance(resp, dict) and resp.get("cancel_requested"):
            self.cancel("cancellation requested by the website")

    def _renew_loop(self) -> None:
        interval = max(0.5, self.lease_seconds / 3)
        while not self._renew_stop.wait(interval):
            self._renew()

    # ------------------------------------------------------------------ main

    def run(self) -> None:
        renewer = threading.Thread(target=self._renew_loop, name=f"lease-{self.job_id}", daemon=True)
        prompt_path: str | None = None
        try:
            self.events.start()
            try:
                limits = validate_assignment(self.job, self.config)
                refuse_root_execution()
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
                self.state.update_job(self.job_id, self.attempt, worktree=worktree, branch=plan.branch)
                prompt_path = write_prompt_file(os.path.join(self.config.state_dir, "prompts"), self.job["prompt"])
                spec = adapter.build_command(
                    self.job["command_template"],
                    self.job.get("parameters") or {},
                    CommandContext(worktree=worktree, prompt_path=prompt_path),
                )
                env = build_env(self.job.get("env_allowlist"), self.config.env_allowlist)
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
                on_output=lambda stream, text: self.events.add(stream, text, stage="agent"),
                grace_seconds=self.config.cancel_grace_seconds,
                log_path=os.path.join(self.config.log_dir, "jobs", f"{self.job_id}-{self.attempt}.log"),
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
            self.events.add("event", f"agent started ({self.job['provider']})", stage="agent")
            self._renew()
            if self._cancel_reason:
                execution.cancel()
            if self._stop_kind:
                execution.interrupt()
            result = execution.wait()
            self.stage = "finishing"
            self.state.update_job(self.job_id, self.attempt, status="finishing", pid=None)
            if self._stop_kind in ("stale", "lease_lost"):
                self._abandon(f"execution stopped: {self._stop_kind.replace('_', ' ')}")
                return
            parsed = adapter.parse_output(result.stdout_tail)
            summary = parsed.get("summary") or result.reason or ""
            if result.reason and parsed.get("summary"):
                summary = f"{result.reason}. {parsed['summary']}"
            extra: dict[str, Any] = {"branch": plan.branch, "exit_code": result.exit_code}
            usage: dict[str, Any] = {
                "estimated": {"duration_seconds": result.duration_seconds, "output_bytes": result.output_bytes}
            }
            if parsed.get("usage"):
                usage.update(parsed["usage"])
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
            self._finish(result.outcome, summary=summary, side_effects=True, **extra)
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
            if self.on_done:
                self.on_done(self)

    def _stopped_before_execution(self) -> bool:
        if self._stop_kind in ("stale", "lease_lost"):
            self._abandon("lease lost before execution")
            return True
        if self._stop_kind == "shutdown":
            self._finish("interrupted", summary="orchestrator shutting down before execution", side_effects=False)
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
        self.events.close()
        if self._stop_kind in ("stale", "lease_lost"):
            self._abandon("lease lost")
            return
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
        self.final_status = send_completion(self.client, self.state, self.job_id, self.attempt)
        log.info(
            "job finished",
            extra={"fields": {"job_id": self.job_id, "outcome": outcome, "reported": self.final_status}},
        )
