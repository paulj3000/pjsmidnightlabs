"""Structured JSON logging with rotation. Every message and field is redacted before it is written."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
from datetime import UTC, datetime
from pathlib import Path

from pml_orchestrator.redact import redact, redact_text

LOG_FILE = "orchestrator.log"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(redact(fields))
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))[-4000:]
        return json.dumps(payload, default=str)


def setup_logging(log_dir: str, *, level: str = "INFO", max_bytes: int, backup_count: int, console: bool = True) -> str:
    Path(log_dir).mkdir(parents=True, exist_ok=True, mode=0o700)
    path = os.path.join(log_dir, LOG_FILE)
    if not os.path.exists(path):
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    root = logging.getLogger("pml_orchestrator")
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    if console:
        stream = logging.StreamHandler()
        stream.setFormatter(JsonFormatter())
        root.addHandler(stream)
    root.propagate = False
    return path
