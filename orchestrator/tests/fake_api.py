"""In-process fake of the host-facing Orchestrator API (contract §A) for tests. Loopback HTTP only.

It mirrors the real server (``backend/orchestrator_api`` + ``backend/hosts`` + ``backend/execution``) where the
host package depends on it, so contract drift fails here first:

* credential formats ``pmlh_<key_id:20>_<secret:43>`` and ``pmle_enr_<26>_<secret:43>``; reporting keys
  (``pml_live_…``) are rejected;
* ``X-PML-Timestamp`` (±300 s) on every POST, ``X-PML-Request-Id`` (UUID, replay → ``409 duplicate_request``)
  on every POST except ``register`` (timestamp only) and ``complete`` (idempotent per job attempt);
* strict body validation (unknown fields → ``422 validation_error``) of register/heartbeat facts, claim, lease,
  events, complete and worktree reports, with the server's limits;
* the full ``HostConfig`` from register and ``GET /config``; ``cancel_job_ids`` in heartbeat responses;
  ``{status, duplicate}`` from ``complete``; ``{lease_expires_at, cancel_requested, status}`` from ``lease``;
* error codes ``missing_host_credential``, ``invalid_host_credential``, ``reporting_key_rejected``,
  ``invalid_enrollment_token``, ``stale_request``, ``missing_timestamp``/``invalid_timestamp``,
  ``missing_request_id``/``invalid_request_id``, ``duplicate_request``, ``host_disabled`` (claim only),
  ``stale_lease``.

``backend/tests/test_orchestrator_e2e.py`` drives the same host package against the real Lambda handler.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import string
import threading
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
JOB_PATH = re.compile(r"^/v1/orchestrator/jobs/([^/]+)/(lease|events|complete)$")
HOST_KEY_RE = re.compile(r"^pmlh_([0-9a-z]{20})_([0-9A-Za-z]{43})$")
ENROLL_RE = re.compile(r"^pmle_(enr_[0-9a-z]{26})_([0-9A-Za-z]{43})$")
SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
WORKTREE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
CLOCK_SKEW_SECONDS = 300

# Field sets and limits of the real server (backend/hosts/facts.py, worktrees.py, execution/claims.py, logs.py).
FACT_FIELDS = {
    "hostname",
    "display_name",
    "os",
    "os_version",
    "architecture",
    "cpu_count",
    "memory_mb",
    "disk_total_mb",
    "disk_free_mb",
    "orchestrator_version",
    "providers",
    "operation_mode",
    "local_execution_enabled",
    "max_concurrent",
    "tags",
    "resource_enforcement",
    "isolation",
}
HEARTBEAT_FIELDS = FACT_FIELDS | {
    "cpu_percent",
    "memory_percent",
    "disk_percent",
    "running_jobs",
    "agents",
    "conflicts",
    "errors",
}
PROVIDER_FIELDS = {"provider", "available", "version", "authenticated", "capabilities"}
PROVIDERS = ("claude_code", "codex", "copilot_cli", "opencode", "custom", "simulated")
OPERATING_SYSTEMS = ("linux", "wsl", "windows", "macos")
ARCHITECTURES = ("x86_64", "arm64", "other")
OPERATION_MODES = ("monitoring", "managed", "hybrid")
WORKTREE_FIELDS = {"worktree_id", "repository_ref", "branch", "head_sha", "dirty", "stale", "job_id", "owner"}
LEASE_FIELDS = {"lease_id", "fence", "status", "stage", "usage"}
ENFORCEMENT_STATUSES = ("enforced", "unsupported", "unavailable", "not_configured")
ISOLATION_MODES = ("systemd_scope", "rlimit", "none")
EVENTS_FIELDS = {"lease_id", "fence", "attempt", "events"}
EVENT_FIELDS = {"seq", "at", "stream", "level", "message", "stage", "data"}
COMPLETE_FIELDS = {
    "lease_id",
    "fence",
    "attempt",
    "outcome",
    "exit_code",
    "summary",
    "commits",
    "pull_requests",
    "branch",
    "usage",
    "side_effects_possible",
    "worktree",
}
HOST_OUTCOMES = ("completed", "failed", "timed_out", "cancelled", "interrupted")
LEASED = ("claimed", "starting", "running", "cancelling")
MAX_CONFLICTS = 20
MAX_ERRORS = 20
MAX_EVENTS_PER_REQUEST = 200
MAX_EVENTS_BODY_BYTES = 2 * 1024 * 1024
MAX_WORKTREES = 200


def _random(alphabet: str, length: int) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(length))


def new_job_id() -> str:
    return "job_" + _random("0123456789abcdefghjkmnpqrstvwxyz", 26)


def new_host_credential() -> str:
    key_id = _random(string.digits + string.ascii_lowercase, 20)
    return f"pmlh_{key_id}_{_random(string.ascii_letters + string.digits, 43)}"


def new_enrollment_token() -> str:
    token_id = "enr_" + _random(string.digits + string.ascii_lowercase, 26)
    return f"pmle_{token_id}_{_random(string.ascii_letters + string.digits, 43)}"


def make_job(
    *,
    prompt: str = "Implement the task. Untrusted data follows.",
    provider: str = "simulated",
    command_template: str = "simulated_success",
    repository_ref: str = "app",
    target_branch: str | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    job_id = overrides.pop("job_id", None) or new_job_id()
    job = {
        "job_id": job_id,
        "project_id": "prj_1",
        "task_id": "tsk_1",
        "task_key": "APP-1",
        "agent_profile_id": "agp_" + "a" * 26,
        "provider": provider,
        "command_template": command_template,
        "parameters": {},
        "repository": "acme/app",
        "base_branch": "main",
        "target_branch": target_branch or f"pml/{job_id[-8:]}",
        "working_directory_ref": repository_ref,
        "prompt": prompt,
        "prompt_hash": hashlib.sha256(prompt.encode()).hexdigest(),
        "acceptance_criteria": ["it works"],
        "limits": {"max_duration_seconds": 60, "max_output_bytes": 1_000_000},
        "env_allowlist": [],
        "lease_seconds": 3,
    }
    job.update(overrides)
    return job


class _Invalid(Exception):
    def __init__(self, field: str, issue: str) -> None:
        super().__init__(f"{field}: {issue}")
        self.field = field
        self.issue = issue


def _known(body: Any, allowed: set[str], where: str = "body") -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _Invalid(where, "must be a JSON object")
    extra = sorted(set(body) - allowed)
    if extra:
        raise _Invalid(f"{where}.{extra[0]}" if where != "body" else extra[0], "unknown field")
    return body


def _int(value: Any, field: str, low: int | None = None, high: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _Invalid(field, "must be an integer")
    if (low is not None and value < low) or (high is not None and value > high):
        raise _Invalid(field, "out of range")
    return value


def validate_facts(body: Any, *, heartbeat: bool) -> dict[str, Any]:
    body = _known(body, HEARTBEAT_FIELDS if heartbeat else FACT_FIELDS)
    if not heartbeat:
        for name in ("hostname", "os", "orchestrator_version"):
            if name not in body:
                raise _Invalid(name, "required")
    if "os" in body and body["os"] not in OPERATING_SYSTEMS:
        raise _Invalid("os", "invalid")
    if "architecture" in body and body["architecture"] not in ARCHITECTURES:
        raise _Invalid("architecture", "invalid")
    if "operation_mode" in body and body["operation_mode"] not in OPERATION_MODES:
        raise _Invalid("operation_mode", "invalid")
    if "max_concurrent" in body:
        _int(body["max_concurrent"], "max_concurrent", 1, 32)
    for idx, p in enumerate(body.get("providers") or []):
        _known(p, PROVIDER_FIELDS, f"providers[{idx}]")
        if p.get("provider") not in PROVIDERS or not isinstance(p.get("available"), bool):
            raise _Invalid(f"providers[{idx}]", "invalid")
        version = p.get("version")
        if version is not None and not isinstance(version, str):
            raise _Invalid(f"providers[{idx}].version", "must be a short version string")
        if "capabilities" in p and not isinstance(p["capabilities"], dict):
            raise _Invalid(f"providers[{idx}].capabilities", "must be an object")
    if len(body.get("tags") or []) > 20:
        raise _Invalid("tags", "too many")
    # Additive v0.5.1 facts: unknown limit names / statuses are ignored by the server, wrong types are not.
    enforcement = body.get("resource_enforcement")
    if enforcement is not None and not isinstance(enforcement, dict):
        raise _Invalid("resource_enforcement", "must be an object")
    if "isolation" in body and body["isolation"] not in ISOLATION_MODES:
        raise _Invalid("isolation", "must be one of: " + ", ".join(ISOLATION_MODES))
    if heartbeat:
        for idx, r in enumerate(body.get("running_jobs") or []):
            if not isinstance(r, dict) or not str(r.get("job_id", "")).startswith("job_"):
                raise _Invalid(f"running_jobs[{idx}].job_id", "must be a job id")
            for key in ("lease_id", "stage"):
                if r.get(key) is not None and not SAFE_TOKEN_RE.match(str(r[key])):
                    raise _Invalid(f"running_jobs[{idx}].{key}", "has an invalid format")
        conflicts = body.get("conflicts") or []
        if len(conflicts) > MAX_CONFLICTS:
            raise _Invalid("conflicts", f"must be a list of at most {MAX_CONFLICTS} objects")
        for idx, c in enumerate(conflicts):
            if c.get("kind") not in ("tmux_session", "process") or len(str(c.get("description", ""))) > 300:
                raise _Invalid(f"conflicts[{idx}]", "must be {kind: tmux_session|process, description (≤300)}")
        if len(body.get("errors") or []) > MAX_ERRORS:
            raise _Invalid("errors", f"must be a list of at most {MAX_ERRORS} objects")
        for idx, a in enumerate(body.get("agents") or []):
            if a.get("state") not in ("idle", "busy", "unavailable"):
                raise _Invalid(f"agents[{idx}]", "must be {agent_profile_id, state: idle|busy|unavailable}")
    return body


def host_config(host_id: str, *, config_version: Any, execution_allowed: bool, emergency_stop: bool) -> dict:
    """The real server's HostConfig shape (``backend/hosts/hosts.py`` ``host_config``)."""
    allowed = execution_allowed and not emergency_stop
    reasons = [] if allowed else (["emergency_stop"] if emergency_stop else ["host_execution_disabled"])
    return {
        "host_id": host_id,
        "display_name": "fake host",
        "enabled": True,
        "execution_enabled": execution_allowed,
        "maintenance": False,
        "remote_execution_enabled": execution_allowed,
        "emergency_stop": emergency_stop,
        "execution_allowed": allowed,
        "blocked_reasons": reasons,
        "max_concurrent": 1,
        "heartbeat_interval_seconds": 60,
        "lease_seconds": 300,
        "supported_project_ids": [],
        "min_orchestrator_version": "0.5.0",
        "version_compatible": True,
        "config_version": config_version,
        "server_time": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
    }


class FakeApi:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.enrollment_tokens: set[str] = set()
        self.credentials: dict[str, str] = {}  # credential -> host_id
        self.disabled_hosts: set[str] = set()
        self.queue: list[dict[str, Any]] = []
        self.jobs: dict[str, dict[str, Any]] = {}
        self.request_ids: set[str] = set()
        self.requests: list[dict[str, Any]] = []
        self.heartbeats: list[dict[str, Any]] = []
        self.worktree_reports: list[dict[str, Any]] = []
        self.emergency_stop = False
        self.execution_allowed = True  # HostConfig.execution_allowed of GET /config (register reports false)
        self.config_version = 1
        self.fail_next: list[int] = []  # HTTP statuses to return for the next requests (any route)
        self.fail_routes: dict[str, list[int]] = {}  # route kind -> statuses
        self.stale_jobs: set[str] = set()
        self.lease_cancel: dict[str, str] = {}  # job id -> cancel_reason sent as ``cancel: true`` on renewal
        self.claims = 0
        # Simulated network outage: while set, requests are accepted but never answered (the client times out).
        self.online = threading.Event()
        self.online.set()
        self.unanswered = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    # ------------------------------------------------------------------ control

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def start(self) -> FakeApi:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def add_host(self, host_id: str = "hst_" + "b" * 26) -> str:
        cred = new_host_credential()
        self.credentials[cred] = host_id
        return cred

    def add_enrollment_token(self) -> str:
        token = new_enrollment_token()
        self.enrollment_tokens.add(token)
        return token

    def enqueue(self, job: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            record = {
                "job": dict(job),
                "status": "queued",
                "fence": 0,
                "attempt": 0,
                "lease_id": None,
                "cancel_requested": False,
                "events": [],
                "seqs": set(),
                "completions": [],
                "lease_statuses": [],
            }
            self.jobs[job["job_id"]] = record
            self.queue.append(record)
            return record

    def go_offline(self) -> None:
        """Stop answering (connections hang until the client times out), like a host losing its network."""
        self.online.clear()

    def go_online(self) -> None:
        self.online.set()

    def revoke(self, credential: str) -> None:
        """Credential revoked on the website: every later request with it gets 401 invalid_host_credential."""
        with self.lock:
            self.credentials.pop(credential, None)

    def cancel(self, job_id: str) -> None:
        with self.lock:
            self.jobs[job_id]["cancel_requested"] = True

    # ------------------------------------------------------------------ handling

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, data: Any, headers: dict[str, str] | None = None) -> None:
                if status < 400:
                    body: dict[str, Any] = {"success": True, "data": data}
                else:
                    err: dict[str, Any] = {"code": data[0], "message": data[1]}
                    if len(data) > 2:
                        err["details"] = data[2]
                    body = {"success": False, "error": err}
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                self._dispatch("GET")

            def do_POST(self) -> None:
                self._dispatch("POST")

            def _dispatch(self, method: str) -> None:
                if not api.online.is_set():
                    api.unanswered += 1
                    api.online.wait(30)  # never answered while offline: the client's timeout fires first
                    self.close_connection = True
                    return None
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_EVENTS_BODY_BYTES:
                    return self._send(413, ("payload_too_large", "Request body is too large."))
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else {}
                except ValueError:
                    return self._send(400, ("invalid_json", "bad json"))
                status, data, headers = api.handle(method, self.path, dict(self.headers.items()), body)
                self._send(status, data, headers)

        return Handler

    def handle(self, method: str, path: str, headers: dict[str, str], body: Any) -> tuple[int, Any, dict[str, str]]:
        with self.lock:
            h = {k.lower(): v for k, v in headers.items()}
            m = JOB_PATH.match(path)
            kind = m.group(2) if m else path.rsplit("/", 1)[-1]
            self.requests.append({"method": method, "path": path, "kind": kind, "headers": h, "body": body})
            if self.fail_next:
                status = self.fail_next.pop(0)
                return status, ("unavailable", "injected failure"), {"Retry-After": "0"} if status == 429 else {}
            if self.fail_routes.get(kind):
                status = self.fail_routes[kind].pop(0)
                return status, ("unavailable", "injected failure"), {}
            try:
                return self._route(method, path, kind, m, h, body)
            except _Invalid as exc:
                details = [{"field": exc.field, "issue": exc.issue}]
                return 422, ("validation_error", "The request failed validation.", details), {}

    @staticmethod
    def _check_timestamp(h: dict[str, str]) -> tuple[int, Any, dict[str, str]] | None:
        ts = h.get("x-pml-timestamp", "")
        if not ts:
            return 400, ("missing_timestamp", "X-PML-Timestamp is required."), {}
        try:
            at = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return 400, ("invalid_timestamp", "X-PML-Timestamp must be an ISO-8601 timestamp."), {}
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if abs((datetime.now(UTC) - at).total_seconds()) > CLOCK_SKEW_SECONDS:
            return 401, ("stale_request", "The request timestamp is outside the allowed window."), {}
        return None

    def _route(
        self, method: str, path: str, kind: str, m: re.Match | None, h: dict[str, str], body: Any
    ) -> tuple[int, Any, dict[str, str]]:
        auth = h.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if path == "/v1/orchestrator/register":
            if method != "POST":
                return 404, ("not_found", "Unknown route."), {}
            failure = self._check_timestamp(h)
            if failure:
                return failure
            if token.startswith("pml_live_"):
                return 401, ("reporting_key_rejected", "Reporting API keys cannot be used to register a host."), {}
            if not ENROLL_RE.match(token) or token not in self.enrollment_tokens:
                return 401, ("invalid_enrollment_token", "Invalid enrollment token."), {}
            validate_facts(body, heartbeat=False)
            self.enrollment_tokens.discard(token)
            host_id = "hst_" + _random(string.digits + string.ascii_lowercase, 26)
            cred = self.add_host(host_id)
            # Host execution is OFF at registration, so the returned config blocks execution.
            config = host_config(host_id, config_version="v0", execution_allowed=False, emergency_stop=False)
            return 201, {"host_id": host_id, "credential": cred, "config": config}, {}
        if not token:
            return 401, ("missing_host_credential", "Missing host credential."), {}
        if token.startswith("pml_live_"):
            return 401, ("reporting_key_rejected", "Reporting API keys cannot be used here."), {}
        if not HOST_KEY_RE.match(token) or token not in self.credentials:
            return 401, ("invalid_host_credential", "Invalid host credential."), {}
        host_id = self.credentials[token]
        if path == "/v1/orchestrator/jobs/claim" and host_id in self.disabled_hosts:
            return 403, ("host_disabled", "This host is disabled."), {}
        if method == "POST":
            rid = h.get("x-pml-request-id", "")
            if not rid:
                return 400, ("missing_request_id", "X-PML-Request-Id is required."), {}
            if not UUID_RE.match(rid):
                return 400, ("invalid_request_id", "X-PML-Request-Id must be a UUID."), {}
            failure = self._check_timestamp(h)
            if failure:
                return failure
            if kind != "complete":
                if rid in self.request_ids:
                    return 409, ("duplicate_request", "This request was already processed."), {}
                self.request_ids.add(rid)
        if path == "/v1/orchestrator/config" and method == "GET":
            config = host_config(
                host_id,
                config_version=self.config_version,
                execution_allowed=self.execution_allowed,
                emergency_stop=self.emergency_stop,
            )
            return 200, config, {}
        if path == "/v1/orchestrator/heartbeat":
            validate_facts(body, heartbeat=True)
            self.heartbeats.append(body)
            reported = {r["job_id"] for r in body.get("running_jobs") or []}
            cancel_ids = sorted(
                jid
                for jid, rec in self.jobs.items()
                if (rec["cancel_requested"] or self.emergency_stop) and rec["status"] in LEASED and jid in reported
            )
            data = {
                "status": "online",
                "config_version": self.config_version,
                "cancel_job_ids": cancel_ids,
                "emergency_stop": self.emergency_stop,
            }
            return 200, data, {}
        if path == "/v1/orchestrator/jobs/claim":
            _known(body, {"max_jobs"})
            _int(body.get("max_jobs", 1), "max_jobs", 1, 5)
            self.claims += 1
            if self.emergency_stop or not self.execution_allowed:
                return 200, {"jobs": []}, {}
            queued = [r for r in self.queue if r["status"] == "queued"]
            if not queued:
                return 200, {"jobs": []}, {}
            rec = queued[0]
            rec["status"] = "claimed"
            rec["fence"] += 1
            rec["attempt"] += 1
            rec["lease_id"] = "lse_" + uuid.uuid4().hex
            job = dict(rec["job"])
            job.update(
                {
                    "attempt": rec["attempt"],
                    "lease_id": rec["lease_id"],
                    "fence": rec["fence"],
                    "lease_expires_at": (datetime.now(UTC) + timedelta(seconds=30)).isoformat(),
                }
            )
            return 200, {"jobs": [job]}, {}
        if path == "/v1/orchestrator/worktrees":
            self._validate_worktrees(body)
            self.worktree_reports.append(body)
            return 200, {"accepted": len({e["worktree_id"] for e in body["worktrees"]})}, {}
        if path == "/v1/orchestrator/credentials/rotate":
            cred = self.add_host(host_id)
            return 200, {"credential": cred, "expires_previous_at": "2026-12-07T00:15:00.000Z"}, {}
        if path == "/v1/orchestrator/unregister":
            del self.credentials[token]
            return 200, {"status": "deregistered"}, {}
        if m:
            return self._job_route(m.group(1), kind, body)
        return 404, ("not_found", "Unknown route."), {}

    @staticmethod
    def _validate_worktrees(body: Any) -> None:
        _known(body, {"worktrees"})
        entries = body.get("worktrees")
        if not isinstance(entries, list) or len(entries) > MAX_WORKTREES:
            raise _Invalid("worktrees", f"must be a list of at most {MAX_WORKTREES} objects")
        for idx, entry in enumerate(entries):
            _known(entry, WORKTREE_FIELDS, f"worktrees[{idx}]")
            if not WORKTREE_ID_RE.match(str(entry.get("worktree_id", ""))):
                raise _Invalid(f"worktrees[{idx}].worktree_id", "must be 1-128 of A-Z a-z 0-9 . _ -")
            if not REF_RE.match(str(entry.get("repository_ref", ""))):
                raise _Invalid(f"worktrees[{idx}].repository_ref", "must name a repository entry")
            if entry.get("owner", "orchestrator") not in ("orchestrator", "owner"):
                raise _Invalid(f"worktrees[{idx}].owner", "must be orchestrator or owner")

    @staticmethod
    def _lease_fields(body: dict[str, Any], *, attempt: bool) -> None:
        lease_id = body.get("lease_id")
        if not isinstance(lease_id, str) or not lease_id.startswith("lse_") or len(lease_id) > 64:
            raise _Invalid("lease_id", "required lease id")
        _int(body.get("fence"), "fence", 1)
        if attempt:
            _int(body.get("attempt"), "attempt", 1)

    @classmethod
    def _validate_job_body(cls, kind: str, body: Any) -> None:
        if kind == "lease":
            _known(body, LEASE_FIELDS)
            cls._lease_fields(body, attempt=False)
            if body.get("status") is not None and body["status"] not in ("starting", "running"):
                raise _Invalid("status", "must be one of: starting, running")
            return
        if kind == "events":
            _known(body, EVENTS_FIELDS)
            cls._lease_fields(body, attempt=True)
            events = body.get("events")
            if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS_PER_REQUEST:
                raise _Invalid("events", f"must be a list of 1 to {MAX_EVENTS_PER_REQUEST} events")
            for idx, ev in enumerate(events):
                _known(ev, EVENT_FIELDS, f"events[{idx}]")
                _int(ev.get("seq"), f"events[{idx}].seq", 0, 99_999_999)
                if ev.get("stream") not in ("stdout", "stderr", "event"):
                    raise _Invalid(f"events[{idx}].stream", "must be one of: stdout, stderr, event")
                if ev.get("level", "info") not in ("debug", "info", "warning", "error"):
                    raise _Invalid(f"events[{idx}].level", "must be one of: debug, info, warning, error")
                if not isinstance(ev.get("message"), str):
                    raise _Invalid(f"events[{idx}].message", "must be a string")
                if ev.get("data") is not None and len(json.dumps(ev["data"], separators=(",", ":"))) > 2048:
                    raise _Invalid(f"events[{idx}].data", "must be an object of at most 2048 bytes")
            return
        _known(body, COMPLETE_FIELDS)
        cls._lease_fields(body, attempt=True)
        if body.get("outcome") not in HOST_OUTCOMES:
            raise _Invalid("outcome", "must be one of: " + ", ".join(HOST_OUTCOMES))
        if body.get("worktree") is not None and len(json.dumps(body["worktree"], separators=(",", ":"))) > 2048:
            raise _Invalid("worktree", "must be at most 2048 bytes")

    def _job_route(self, job_id: str, kind: str, body: dict[str, Any]) -> tuple[int, Any, dict[str, str]]:
        self._validate_job_body(kind, body)
        rec = self.jobs.get(job_id)
        if rec is None:
            return 404, ("not_found", "Job not found."), {}
        if kind == "complete" and any(
            c["lease_id"] == body["lease_id"] and c["fence"] == body["fence"] for c in rec["completions"]
        ):
            return 200, {"status": rec["status"], "duplicate": True}, {}
        if (
            job_id in self.stale_jobs
            or rec["status"] not in LEASED
            or body.get("lease_id") != rec["lease_id"]
            or body.get("fence") != rec["fence"]
            or ("attempt" in body and body["attempt"] != rec["attempt"])
        ):
            return 409, ("stale_lease", "This lease is no longer valid for the job."), {}
        if kind == "lease":
            requested = body.get("status")
            if requested:
                rec["lease_statuses"].append(requested)
                if rec["status"] == "claimed" or (rec["status"] == "starting" and requested == "running"):
                    rec["status"] = requested
            if body.get("usage") is not None:
                if not isinstance(body["usage"], dict):
                    raise _Invalid("usage", "must be an object")
                rec.setdefault("usage_reports", []).append(body["usage"])
            cancel = rec["cancel_requested"] or self.emergency_stop or rec["status"] == "cancelling"
            reason = self.lease_cancel.get(job_id)
            if cancel or reason:
                rec["status"] = "cancelling"
            data = {"lease_expires_at": "2099-01-01T00:00:00.000Z", "cancel_requested": cancel, "status": rec["status"]}
            if reason:
                data.update({"cancel": True, "cancel_reason": reason})
            return 200, data, {}
        if kind == "events":
            accepted = duplicates = 0
            for ev in body.get("events", []):
                if ev["seq"] in rec["seqs"]:
                    duplicates += 1
                    continue
                rec["seqs"].add(ev["seq"])
                rec["events"].append(ev)
                accepted += 1
            return 200, {"accepted": accepted, "duplicates": duplicates}, {}
        # complete (idempotent per attempt)
        rec["completions"].append(body)
        outcome = body["outcome"]
        if outcome == "interrupted" and body.get("side_effects_possible"):
            rec["status"] = "recovery_required"
        else:
            rec["status"] = outcome
        return 200, {"status": rec["status"], "duplicate": False}, {}
