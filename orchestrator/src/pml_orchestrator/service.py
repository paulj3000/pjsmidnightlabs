"""Orchestrator main loop: heartbeat, claim, supervise runners, report completions, recover after restarts."""

from __future__ import annotations

import collections
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from pml_orchestrator.api import ApiError, OrchestratorClient, utc_now_iso
from pml_orchestrator.config import Config
from pml_orchestrator.migration import MonitoringForwarder, detect_conflicts
from pml_orchestrator.providers import provider_statuses
from pml_orchestrator.redact import redact_text
from pml_orchestrator.resources import Enforcement, ResourceSampler, detect_enforcement, disk_free_mb, host_facts
from pml_orchestrator.runner import JobRunner, persist_completion, send_completion
from pml_orchestrator.safety import effective_uid
from pml_orchestrator.state import ACTIVE_STATUSES, PRE_EXECUTION, JobRecord, StateStore, process_alive
from pml_orchestrator.worktree import WorktreeManager

log = logging.getLogger("pml_orchestrator.service")
# Server limits of the heartbeat / worktree report (backend/hosts/facts.py, backend/hosts/worktrees.py).
MAX_CONFLICTS = 20
MAX_CONFLICT_DESCRIPTION = 300
MAX_WORKTREES_PER_REPORT = 200


def local_execution_state(config: Config, enforcement: Enforcement | None = None) -> tuple[bool, str]:
    """Whether this host may execute jobs according to its *local* configuration (reported in heartbeats)."""
    if config.operation_mode == "monitoring":
        return False, "monitoring mode"
    if not config.execution_enabled:
        return False, "execution disabled in the local configuration"
    if effective_uid() == 0:
        return False, "running as root: execution refused"
    if config.operation_mode == "hybrid" and not any(a.enabled for a in config.agents.values()):
        return False, "hybrid mode without locally registered agents"
    missing = enforcement.unenforceable_required() if enforcement is not None else []
    if missing:
        return False, "required resource limits cannot be enforced: " + ", ".join(missing)
    return True, "enabled"


V051_FACTS = ("resource_enforcement", "isolation")


def strip_v051_facts(payload: dict[str, Any]) -> dict[str, Any]:
    """Register/heartbeat payload in the v0.5.0 shape: without ``resource_enforcement``/``isolation`` and without
    ``providers[].capabilities`` (for servers that answer 422 to the additive v0.5.1 fields)."""
    out = {k: v for k, v in payload.items() if k not in V051_FACTS}
    if isinstance(out.get("providers"), list):
        out["providers"] = [
            {k: v for k, v in p.items() if k != "capabilities"} if isinstance(p, dict) else p for p in out["providers"]
        ]
    return out


def uncertain_jobs(state: StateStore) -> list[tuple[JobRecord, bool]]:
    """Local jobs whose fate is unknown after a restart, with whether their process is still alive."""
    return [(r, process_alive(r.pid, r.pid_start)) for r in state.list_jobs((*ACTIVE_STATUSES, "orphaned"), 500)]


def recover_interrupted(state: StateStore, client: OrchestratorClient | None) -> list[dict[str, Any]]:
    """Report jobs interrupted by a restart. Never restarts anything and never kills a surviving process."""
    report = []
    for rec, alive in uncertain_jobs(state):
        if alive:
            state.update_job(
                rec.job_id, rec.attempt, status="orphaned", note="agent process still running after restart"
            )
            report.append({"job_id": rec.job_id, "attempt": rec.attempt, "action": "orphaned (left running)"})
            continue
        side_effects = rec.side_effects_possible or rec.status not in PRE_EXECUTION
        body = {
            "lease_id": rec.lease_id,
            "fence": rec.fence,
            "attempt": rec.attempt,
            "outcome": "interrupted",
            "summary": "the Orchestrator restarted while this job was "
            + ("running; side effects are possible" if side_effects else "being prepared"),
            "side_effects_possible": side_effects,
        }
        if rec.branch:
            body["branch"] = rec.branch
        persist_completion(state, rec, body)
        status = send_completion(client, state, rec.job_id, rec.attempt) if client else "reporting"
        report.append({"job_id": rec.job_id, "attempt": rec.attempt, "action": f"interrupted ({status})"})
    return report


class Orchestrator:
    def __init__(
        self,
        config: Config,
        client: OrchestratorClient,
        state: StateStore,
        *,
        worktrees: WorktreeManager | None = None,
        conflict_detector: Callable[[set[int]], list[dict[str, str]]] = detect_conflicts,
        provider_status_fn: Callable[[Config], list[Any]] = provider_statuses,
        forwarder: MonitoringForwarder | None = None,
        sampler: ResourceSampler | None = None,
        clock: Callable[[], float] = time.monotonic,
        event_flush_interval: float = 1.0,
        enforcement: Enforcement | None = None,
    ) -> None:
        self.config = config
        self.client = client
        self.state = state
        self.worktrees = worktrees or WorktreeManager(config, state)
        self.conflict_detector = conflict_detector
        self.provider_status_fn = provider_status_fn
        self.forwarder = forwarder if forwarder is not None else MonitoringForwarder(config)
        self.sampler = sampler or ResourceSampler(config.state_dir)
        self.clock = clock
        self.event_flush_interval = event_flush_interval
        self.heartbeat_interval = float(config.heartbeat_interval_seconds)
        self.runners: dict[tuple[str, int], JobRunner] = {}
        self.emergency_stop = False
        self.config_version: Any = None
        self.server_config: dict[str, Any] | None = None  # last HostConfig from GET /v1/orchestrator/config
        self.errors: collections.deque[dict[str, str]] = collections.deque(maxlen=10)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._worktrees_dirty = True
        self._provider_cache: tuple[float, list[Any]] | None = None
        self.claims_attempted = 0
        self.enforcement = enforcement if enforcement is not None else detect_enforcement(config)
        self.last_contact: float | None = None  # monotonic time of the last successful heartbeat
        self.credential_rejected = False
        self.legacy_facts = False  # server rejected v0.5.1 facts (capabilities / resource enforcement)
        for line in self.enforcement.describe():
            log.info("resource limit", extra={"fields": {"limit": line, "isolation": self.enforcement.isolation}})

    # ------------------------------------------------------------------ helpers

    def record_error(self, message: str) -> None:
        self.errors.append({"at": utc_now_iso(), "message": redact_text(message)[:500]})

    def active_runners(self) -> list[JobRunner]:
        with self._lock:
            return [r for r in self.runners.values() if r.is_alive()]

    def providers(self) -> list[Any]:
        now = self.clock()
        if self._provider_cache is None or now - self._provider_cache[0] > 600:
            self._provider_cache = (now, self.provider_status_fn(self.config))
        return self._provider_cache[1]

    def can_claim(self) -> tuple[bool, str]:
        ok, reason = local_execution_state(self.config, self.enforcement)
        if not ok:
            return False, reason
        if self.emergency_stop:
            return False, "emergency stop is active"
        if self.credential_rejected:
            return False, "the website rejected this host's credential"
        if self.state.pending_completions(1):
            # Results of jobs stopped while disconnected are reported first (reconciliation), never re-run.
            return False, "unreported job results are pending"
        minimum = self.config.resources.min_free_disk_mb
        if minimum > 0:
            try:
                free = disk_free_mb(self.config.state_dir)
            except OSError:
                free = 0
            if free < minimum:
                return False, f"free disk space below {minimum} MB"
        if self.server_config is not None and self.server_config.get("execution_allowed") is False:
            reasons = self.server_config.get("blocked_reasons")
            detail = ", ".join(str(r) for r in reasons[:5]) if isinstance(reasons, list) and reasons else "blocked"
            return False, f"execution not allowed by the website ({detail})"
        if self._stop.is_set():
            return False, "shutting down"
        if len(self.active_runners()) >= self.config.max_concurrent:
            return False, "no free slot"
        return True, "ok"

    # ------------------------------------------------------------------ heartbeat

    def heartbeat_payload(self) -> dict[str, Any]:
        enabled, _ = local_execution_state(self.config, self.enforcement)
        runners = self.active_runners()
        busy = {r.agent_profile_id for r in runners}
        own_pids = {r._execution.pid for r in runners if r._execution and r._execution.pid}
        conflicts = self.conflict_detector(own_pids)
        if self.config.operation_mode == "monitoring" and conflicts:
            try:
                self.forwarder.forward(conflicts)
            except Exception as exc:
                self.record_error(f"monitoring forward failed: {type(exc).__name__}")
        payload = host_facts(
            disk_path=self.config.state_dir, hostname=self.config.hostname, display_name=self.config.display_name
        )
        payload.update(self.sampler.sample())
        payload.update(
            {
                "providers": [s.to_fact() for s in self.providers() if getattr(s, "reportable", True)],
                "operation_mode": self.config.operation_mode,
                "local_execution_enabled": enabled,
                "max_concurrent": self.config.max_concurrent,
                "running_jobs": [r.running_info() for r in runners],
                "agents": [
                    {
                        "agent_profile_id": a.agent_profile_id,
                        "state": "unavailable" if not a.enabled else ("busy" if a.agent_profile_id in busy else "idle"),
                    }
                    for a in self.config.agents.values()
                ],
                "conflicts": [
                    {"kind": c["kind"], "description": str(c.get("description", ""))[:MAX_CONFLICT_DESCRIPTION]}
                    for c in conflicts[:MAX_CONFLICTS]
                ],
                "errors": list(self.errors),
            }
        )
        if self.config.tags:
            payload["tags"] = self.config.tags
        payload.update(self.enforcement.facts())
        return payload

    def heartbeat(self) -> dict[str, Any] | None:
        payload = self.heartbeat_payload()
        if self.legacy_facts:
            payload = strip_v051_facts(payload)
        try:
            try:
                resp = self.client.heartbeat(payload)
            except ApiError as exc:
                if exc.status != 422 or exc.code != "validation_error" or self.legacy_facts:
                    raise
                # An older (v0.5.0) server rejects the additive v0.5.1 facts: resend once without them, and keep
                # sending the v0.5.0 shape if that is accepted.
                resp = self.client.heartbeat(strip_v051_facts(payload))
                self.legacy_facts = True
                log.warning("server does not accept v0.5.1 host facts; reporting the v0.5.0 shape")
        except ApiError as exc:
            log.warning("heartbeat failed", extra={"fields": {"code": exc.code, "status": exc.status}})
            self.record_error(f"heartbeat failed: {exc.code}")
            if exc.status in (401, 403):
                self.credential_rejected_mid_run(exc.code)
            return None
        reconnected = self.last_contact is not None and self.clock() - self.last_contact > self.heartbeat_interval * 2
        self.last_contact = self.clock()
        self.credential_rejected = False
        self.errors.clear()
        if reconnected:
            log.info("contact with the website restored: reporting results recorded while disconnected")
            self.flush_pending_completions()
        self.apply_heartbeat_response(resp if isinstance(resp, dict) else {})
        return resp

    def credential_rejected_mid_run(self, code: str) -> None:
        """Credential revoked / host disabled: stop every managed job (they are reported ``interrupted`` if the
        website accepts the report later) and stop claiming. Never touches processes we did not start."""
        if not self.credential_rejected:
            log.error("host credential rejected: stopping managed jobs", extra={"fields": {"code": code}})
        self.credential_rejected = True
        for runner in self.active_runners():
            runner.stop("revoked")

    def apply_heartbeat_response(self, resp: dict[str, Any]) -> None:
        stop = bool(resp.get("emergency_stop"))
        if stop and not self.emergency_stop:
            log.warning("emergency stop received: cancelling all jobs")
        self.emergency_stop = stop
        if stop:
            for runner in self.active_runners():
                runner.cancel("emergency stop")
        cancel_ids = resp.get("cancel_job_ids") or []
        if isinstance(cancel_ids, list):
            for runner in self.active_runners():
                if runner.job_id in cancel_ids:
                    runner.cancel("cancellation requested by the website")
        version = resp.get("config_version")
        if version is not None and version != self.config_version:
            self.config_version = version
            self.refresh_server_config()

    def refresh_server_config(self) -> None:
        """Server config can tune the heartbeat interval and pause claiming (``execution_allowed: false``); it can
        never enable execution locally."""
        try:
            cfg = self.client.get_config()
        except ApiError as exc:
            self.record_error(f"config fetch failed: {exc.code}")
            return
        self.server_config = cfg if isinstance(cfg, dict) else None
        interval = cfg.get("heartbeat_interval_seconds") if isinstance(cfg, dict) else None
        if isinstance(interval, int | float) and not isinstance(interval, bool) and 5 <= interval <= 3600:
            self.heartbeat_interval = float(interval)

    # ------------------------------------------------------------------ claims

    def maybe_claim(self) -> list[JobRunner]:
        ok, _reason = self.can_claim()
        if not ok:
            return []
        self.claims_attempted += 1
        try:
            jobs = self.client.claim(1)
        except ApiError as exc:
            log.warning("claim failed", extra={"fields": {"code": exc.code}})
            self.record_error(f"claim failed: {exc.code}")
            return []
        started = []
        for job in jobs[:1]:
            if not all(k in job for k in ("job_id", "attempt", "lease_id", "fence")):
                self.record_error("claim returned an incomplete assignment")
                continue
            self.state.insert_job(job)  # durable before anything runs
            runner = JobRunner(
                job,
                config=self.config,
                client=self.client,
                state=self.state,
                worktrees=self.worktrees,
                on_done=self._runner_done,
                event_flush_interval=self.event_flush_interval,
                enforcement=self.enforcement,
            )
            with self._lock:
                self.runners[(runner.job_id, runner.attempt)] = runner
            log.info("job claimed", extra={"fields": {"job_id": runner.job_id, "attempt": runner.attempt}})
            runner.start()
            started.append(runner)
        return started

    def _runner_done(self, runner: JobRunner) -> None:
        self._worktrees_dirty = True

    def reap(self) -> None:
        with self._lock:
            for key in [k for k, r in self.runners.items() if not r.is_alive()]:
                del self.runners[key]

    def flush_pending_completions(self) -> None:
        active = {(r.job_id, r.attempt) for r in self.active_runners()}
        for rec in self.state.pending_completions():
            if (rec.job_id, rec.attempt) not in active:
                send_completion(self.client, self.state, rec.job_id, rec.attempt)

    def report_worktrees(self) -> None:
        if not self._worktrees_dirty or not self.config.repositories:
            return
        try:
            # WorktreeReport fields only: the server stamps the report time itself.
            self.client.report_worktrees(self.worktrees.reports()[:MAX_WORKTREES_PER_REPORT])
            self._worktrees_dirty = False
        except Exception as exc:
            self.record_error(f"worktree report failed: {type(exc).__name__}")

    # ------------------------------------------------------------------ lifecycle

    def recover(self) -> list[dict[str, Any]]:
        report = recover_interrupted(self.state, self.client)
        for item in report:
            log.warning("recovered local job after restart", extra={"fields": item})
        return report

    def cycle(self) -> None:
        self.heartbeat()
        self.reap()
        self.flush_pending_completions()
        self.maybe_claim()
        self.report_worktrees()

    def run(self, *, once: bool = False, once_timeout: float | None = None) -> None:
        log.info("orchestrator starting", extra={"fields": {"mode": self.config.operation_mode}})
        self.recover()
        if once:
            self.cycle()
            deadline = time.monotonic() + (
                once_timeout if once_timeout is not None else self.config.max_duration_seconds + 60
            )
            for runner in self.active_runners():
                runner.join(timeout=max(0.0, deadline - time.monotonic()))
            self.reap()
            self.flush_pending_completions()
            self.report_worktrees()
            return
        next_hb = next_claim = 0.0
        while not self._stop.is_set():
            now = self.clock()
            if now >= next_hb:
                self.heartbeat()
                next_hb = now + self.heartbeat_interval
            self.reap()
            if now >= next_claim:
                self.flush_pending_completions()
                self.maybe_claim()
                self.report_worktrees()
                next_claim = now + self.config.poll_interval_seconds
            self._stop.wait(0.5)
        self.shutdown()

    def request_stop(self) -> None:
        self._stop.set()

    def shutdown(self, timeout: float | None = None) -> None:
        """Graceful stop: no new claims; running agents get SIGTERM (SIGKILL after the grace period) and are
        reported ``interrupted`` with ``side_effects_possible`` so the server marks them recovery_required."""
        self._stop.set()
        runners = self.active_runners()
        for runner in runners:
            runner.stop("shutdown")
        limit = timeout if timeout is not None else self.config.cancel_grace_seconds + 20
        deadline = time.monotonic() + limit
        for runner in runners:
            runner.join(timeout=max(0.0, deadline - time.monotonic()))
        self.reap()
        log.info("orchestrator stopped")
