"""Persistent SQLite outbox so reports survive crashes, restarts and outages."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import time
from dataclasses import dataclass


@dataclass
class OutboxItem:
    id: int
    body: str
    idempotency_key: str
    attempts: int
    endpoint: str | None = None  # None = the reporter's ``api_url`` (``/v1/report``)


class Outbox:
    def __init__(self, path: str, max_items: int = 100_000) -> None:
        self.path = os.path.expanduser(path)
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self.max_items = max_items
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=10)
        # The outbox may contain sensitive report data: make it owner-only.
        with contextlib.suppress(OSError):
            os.chmod(self.path, 0o600)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    body TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at REAL NOT NULL,
                    created_at REAL NOT NULL,
                    last_error TEXT
                )"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS dead_letters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT NOT NULL,
                    body TEXT NOT NULL,
                    error TEXT,
                    failed_at REAL NOT NULL
                )"""
            )
            # v2.1: QA reports go to another endpoint. Additive migration of existing outboxes.
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(outbox)").fetchall()}
            if "endpoint" not in columns:
                self._conn.execute("ALTER TABLE outbox ADD COLUMN endpoint TEXT")

    def add(self, body: str, idempotency_key: str, endpoint: str | None = None) -> bool:
        with self._lock:
            (count,) = self._conn.execute("SELECT COUNT(*) FROM outbox").fetchone()
            if count >= self.max_items:
                return False
            now = time.time()
            self._conn.execute(
                "INSERT OR IGNORE INTO outbox (idempotency_key, body, next_attempt_at, created_at, endpoint) "
                "VALUES (?, ?, ?, ?, ?)",
                (idempotency_key, body, now, now, endpoint),
            )
            return True

    def due(self, limit: int = 50) -> list[OutboxItem]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, body, idempotency_key, attempts, endpoint FROM outbox WHERE next_attempt_at <= ? "
                "ORDER BY id LIMIT ?",
                (time.time(), limit),
            ).fetchall()
        return [OutboxItem(*row) for row in rows]

    def done(self, item_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM outbox WHERE id = ?", (item_id,))

    def retry_later(self, item_id: int, delay: float, error: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE outbox SET attempts = attempts + 1, next_attempt_at = ?, last_error = ? WHERE id = ?",
                (time.time() + delay, error[:500], item_id),
            )

    def dead_letter(self, item: OutboxItem, error: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO dead_letters (idempotency_key, body, error, failed_at) VALUES (?, ?, ?, ?)",
                (item.idempotency_key, item.body, error[:500], time.time()),
            )
            self._conn.execute("DELETE FROM outbox WHERE id = ?", (item.id,))

    def pending_count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]

    def dead_letter_count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM dead_letters").fetchone()[0]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
