"""Persistent local job state (SQLite) used for restart recovery, local job listing and worktree ownership.

Local statuses:
  claimed → preparing → running → finishing → reporting → reported
  plus ``abandoned`` (lease lost / stale fence: the server owns the outcome) and ``orphaned`` (the
  recorded process is still alive after an Orchestrator restart; never killed or adopted automatically).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ACTIVE_STATUSES = ("claimed", "preparing", "running", "finishing")
UNCERTAIN_STATUSES = (*ACTIVE_STATUSES, "orphaned")
PRE_EXECUTION = ("claimed", "preparing")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    lease_id TEXT NOT NULL,
    fence INTEGER NOT NULL,
    status TEXT NOT NULL,
    provider TEXT,
    command_template TEXT,
    agent_profile_id TEXT,
    repository_ref TEXT,
    branch TEXT,
    worktree TEXT,
    pid INTEGER,
    pid_start TEXT,
    side_effects_possible INTEGER NOT NULL DEFAULT 0,
    next_seq INTEGER NOT NULL DEFAULT 1,
    outcome TEXT,
    completion_json TEXT,
    completion_request_id TEXT,
    started_at REAL,
    finished_at REAL,
    updated_at REAL NOT NULL,
    note TEXT,
    PRIMARY KEY (job_id, attempt)
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS worktrees (
    path TEXT PRIMARY KEY,
    repository_ref TEXT NOT NULL,
    branch TEXT,
    job_id TEXT,
    owner TEXT NOT NULL,
    created_at REAL NOT NULL,
    removed_at REAL
);
"""


@dataclass
class JobRecord:
    job_id: str
    attempt: int
    lease_id: str
    fence: int
    status: str
    provider: str | None
    command_template: str | None
    agent_profile_id: str | None
    repository_ref: str | None
    branch: str | None
    worktree: str | None
    pid: int | None
    pid_start: str | None
    side_effects_possible: bool
    next_seq: int
    outcome: str | None
    completion_json: str | None
    completion_request_id: str | None
    started_at: float | None
    finished_at: float | None
    updated_at: float
    note: str | None

    @property
    def completion(self) -> dict[str, Any] | None:
        return json.loads(self.completion_json) if self.completion_json else None


def process_start_time(pid: int) -> str | None:
    """Kernel start time of a process (guards against PID reuse). ``None`` if not running/readable."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as fh:
            data = fh.read()
        return data.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def process_alive(pid: int | None, start: str | None) -> bool:
    if not pid or pid <= 0:
        return False
    current = process_start_time(pid)
    if current is not None:
        if start is not None and current != start:
            return False
        try:
            with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as fh:
                if fh.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return False
        except (OSError, IndexError):
            pass
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return start is None


class StateStore:
    def __init__(self, state_dir: str | os.PathLike[str]) -> None:
        directory = Path(state_dir)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = directory / "state.sqlite3"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=10)
        os.chmod(self.path, 0o600)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ jobs

    def insert_job(self, assignment: dict[str, Any]) -> JobRecord:
        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT OR IGNORE INTO jobs (job_id, attempt, lease_id, fence, status, provider, command_template,"
                " agent_profile_id, repository_ref, branch, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    assignment["job_id"],
                    int(assignment["attempt"]),
                    assignment["lease_id"],
                    int(assignment["fence"]),
                    "claimed",
                    assignment.get("provider"),
                    assignment.get("command_template"),
                    assignment.get("agent_profile_id"),
                    assignment.get("working_directory_ref"),
                    assignment.get("target_branch"),
                    now,
                ),
            )
        rec = self.get_job(assignment["job_id"], int(assignment["attempt"]))
        assert rec is not None
        return rec

    def update_job(self, job_id: str, attempt: int, **fields: Any) -> None:
        if not fields:
            return
        if "side_effects_possible" in fields:
            fields["side_effects_possible"] = int(bool(fields["side_effects_possible"]))
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._db.execute(
                f"UPDATE jobs SET {cols} WHERE job_id = ? AND attempt = ?", (*fields.values(), job_id, attempt)
            )

    def get_job(self, job_id: str, attempt: int | None = None) -> JobRecord | None:
        with self._lock:
            if attempt is None:
                row = self._db.execute(
                    "SELECT * FROM jobs WHERE job_id = ? ORDER BY attempt DESC LIMIT 1", (job_id,)
                ).fetchone()
            else:
                row = self._db.execute(
                    "SELECT * FROM jobs WHERE job_id = ? AND attempt = ?", (job_id, attempt)
                ).fetchone()
        return _record(row) if row else None

    def list_jobs(self, statuses: tuple[str, ...] | None = None, limit: int = 100) -> list[JobRecord]:
        limit = max(1, min(limit, 1000))
        with self._lock:
            if statuses:
                marks = ",".join("?" for _ in statuses)
                rows = self._db.execute(
                    f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY updated_at DESC LIMIT ?",
                    (*statuses, limit),
                ).fetchall()
            else:
                rows = self._db.execute("SELECT * FROM jobs ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [_record(r) for r in rows]

    def reserve_seq(self, job_id: str, attempt: int, count: int) -> int:
        """Reserve ``count`` event sequence numbers; returns the first. Persisted, so never reused."""
        with self._lock:
            row = self._db.execute(
                "SELECT next_seq FROM jobs WHERE job_id = ? AND attempt = ?", (job_id, attempt)
            ).fetchone()
            first = int(row["next_seq"]) if row else 1
            self._db.execute(
                "UPDATE jobs SET next_seq = ? WHERE job_id = ? AND attempt = ?", (first + count, job_id, attempt)
            )
        return first

    def branch_in_use(self, repository_ref: str, branch: str, exclude_job: str | None = None) -> bool:
        marks = ",".join("?" for _ in ACTIVE_STATUSES)
        with self._lock:
            row = self._db.execute(
                f"SELECT job_id FROM jobs WHERE repository_ref = ? AND branch = ? AND status IN ({marks})"
                " AND job_id != ? LIMIT 1",
                (repository_ref, branch, *ACTIVE_STATUSES, exclude_job or ""),
            ).fetchone()
        return row is not None

    def pending_completions(self, limit: int = 50) -> list[JobRecord]:
        return self.list_jobs(("reporting",), limit)

    # ------------------------------------------------------------------ worktrees

    def record_worktree(
        self, path: str, repository_ref: str, branch: str | None, job_id: str | None, owner: str
    ) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO worktrees (path, repository_ref, branch, job_id, owner, created_at, removed_at)"
                " VALUES (?,?,?,?,?,?,NULL)",
                (path, repository_ref, branch, job_id, owner, time.time()),
            )

    def worktree(self, path: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM worktrees WHERE path = ?", (path,)).fetchone()
        return dict(row) if row else None

    def list_worktrees(self, include_removed: bool = False, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM worktrees" + ("" if include_removed else " WHERE removed_at IS NULL")
            rows = self._db.execute(sql + " ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def mark_worktree_removed(self, path: str) -> None:
        with self._lock:
            self._db.execute("UPDATE worktrees SET removed_at = ? WHERE path = ?", (time.time(), path))


def _record(row: sqlite3.Row) -> JobRecord:
    d = dict(row)
    d["side_effects_possible"] = bool(d["side_effects_possible"])
    return JobRecord(**d)
