"""In-process fake of the host-facing Orchestrator API (contract §A) for tests. Loopback HTTP only."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
JOB_PATH = re.compile(r"^/v1/orchestrator/jobs/([^/]+)/(lease|events|complete)$")


def new_job_id() -> str:
    return "job_" + "".join(secrets.choice("0123456789abcdefghjkmnpqrstvwxyz") for _ in range(26))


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


class FakeApi:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.enrollment_tokens: set[str] = set()
        self.credentials: dict[str, str] = {}  # credential -> host_id
        self.queue: list[dict[str, Any]] = []
        self.jobs: dict[str, dict[str, Any]] = {}
        self.request_ids: set[str] = set()
        self.requests: list[dict[str, Any]] = []
        self.heartbeats: list[dict[str, Any]] = []
        self.worktree_reports: list[dict[str, Any]] = []
        self.emergency_stop = False
        self.config_version = 1
        self.fail_next: list[int] = []  # HTTP statuses to return for the next requests (any route)
        self.fail_routes: dict[str, list[int]] = {}  # route kind -> statuses
        self.stale_jobs: set[str] = set()
        self.claims = 0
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
        cred = f"pmlh_{secrets.token_hex(4)}_{secrets.token_urlsafe(24)}"
        self.credentials[cred] = host_id
        return cred

    def add_enrollment_token(self) -> str:
        token = f"pmle_{secrets.token_hex(4)}_{secrets.token_urlsafe(24)}"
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
                body = (
                    {"success": True, "data": data}
                    if status < 400
                    else {"success": False, "error": {"code": data[0], "message": data[1]}}
                )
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
                length = int(self.headers.get("Content-Length") or 0)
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
            auth = h.get("authorization", "")
            token = auth[7:] if auth.startswith("Bearer ") else ""
            if method == "POST":
                rid = h.get("x-pml-request-id", "")
                ts = h.get("x-pml-timestamp", "")
                if not UUID_RE.match(rid):
                    return 400, ("invalid_request", "X-PML-Request-Id must be a UUID"), {}
                try:
                    at = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                except ValueError:
                    return 400, ("invalid_request", "bad timestamp"), {}
                if abs((datetime.now(UTC) - at).total_seconds()) > 300:
                    return 401, ("clock_skew", "timestamp outside the allowed window"), {}
            if path == "/v1/orchestrator/register":
                if token not in self.enrollment_tokens:
                    return 401, ("unauthorized", "invalid enrollment token"), {}
                self.enrollment_tokens.discard(token)
                cred = self.add_host()
                return 201, {"host_id": self.credentials[cred], "credential": cred, "config": {}}, {}
            if token not in self.credentials:
                return 401, ("unauthorized", "invalid host credential"), {}
            if method == "POST" and kind != "complete":
                rid = h["x-pml-request-id"]
                if rid in self.request_ids:
                    return 409, ("duplicate_request", "request id already used"), {}
                self.request_ids.add(rid)
            if path == "/v1/orchestrator/config":
                return 200, {"heartbeat_interval_seconds": 60, "config_version": self.config_version}, {}
            if path == "/v1/orchestrator/heartbeat":
                self.heartbeats.append(body)
                cancel_ids = [
                    jid
                    for jid, rec in self.jobs.items()
                    if rec["cancel_requested"] and rec["status"] in ("claimed", "starting", "running", "cancelling")
                ]
                return (
                    200,
                    {
                        "status": "online",
                        "config_version": self.config_version,
                        "cancel_job_ids": cancel_ids,
                        "emergency_stop": self.emergency_stop,
                    },
                    {},
                )
            if path == "/v1/orchestrator/jobs/claim":
                self.claims += 1
                if self.emergency_stop:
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
                self.worktree_reports.append(body)
                return 200, {"accepted": len(body.get("worktrees", []))}, {}
            if path == "/v1/orchestrator/credentials/rotate":
                cred = self.add_host(self.credentials[token])
                return 200, {"credential": cred, "expires_previous_at": "2026-12-07T00:15:00Z"}, {}
            if path == "/v1/orchestrator/unregister":
                del self.credentials[token]
                return 200, {"status": "deregistered"}, {}
            if m:
                return self._job_route(m.group(1), kind, body)
            return 404, ("not_found", "no route"), {}

    def _job_route(self, job_id: str, kind: str, body: dict[str, Any]) -> tuple[int, Any, dict[str, str]]:
        rec = self.jobs.get(job_id)
        if rec is None:
            return 404, ("not_found", "job not found"), {}
        if (
            job_id in self.stale_jobs
            or body.get("lease_id") != rec["lease_id"]
            or body.get("fence") != rec["fence"]
            or ("attempt" in body and body["attempt"] != rec["attempt"])
        ):
            return 409, ("stale_lease", "lease or fence is no longer valid"), {}
        if kind == "lease":
            if rec["status"] in ("claimed", "starting", "running") and body.get("status"):
                rec["status"] = body["status"]
                rec["lease_statuses"].append(body["status"])
            if rec["cancel_requested"] and rec["status"] in ("claimed", "starting", "running"):
                rec["status"] = "cancelling"
            return 200, {"lease_expires_at": "2099-01-01T00:00:00Z", "cancel_requested": rec["cancel_requested"]}, {}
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
        if rec["status"] not in ("claimed", "starting", "running", "cancelling"):
            return 200, {"status": rec["status"]}, {}
        outcome = body["outcome"]
        if outcome == "interrupted" and body.get("side_effects_possible"):
            rec["status"] = "recovery_required"
        else:
            rec["status"] = outcome
        return 200, {"status": rec["status"]}, {}
