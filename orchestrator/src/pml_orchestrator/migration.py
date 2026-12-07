"""Coexistence with existing agent setups (tmux sessions, manually started ``claude``/``codex`` processes).

Detection is read-only (``tmux ls``, ``ps``); nothing is ever stopped, attached to or modified. Findings are
reported as heartbeat ``conflicts``. Operation modes:

* ``monitoring`` – existing agents keep running; the Orchestrator reports status and never claims jobs;
* ``managed``    – the Orchestrator claims and runs approved jobs through its provider adapters;
* ``hybrid``     – manual agents keep running; jobs are claimed only for agent profiles registered locally
  under ``[agents.<agent_profile_id>]``.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from typing import Any

from pml_orchestrator.config import Config

log = logging.getLogger("pml_orchestrator.migration")
AGENT_COMMANDS = frozenset({"claude", "codex", "copilot"})
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def _run(argv: list[str]) -> str | None:
    if not shutil.which(argv[0]):
        return None
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=10, shell=False, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else ""


def tmux_sessions() -> list[str]:
    out = _run(["tmux", "list-sessions", "-F", "#{session_name}"])
    return [_SAFE.sub("_", line.strip())[:40] for line in (out or "").splitlines() if line.strip()][:50]


def agent_processes(exclude_pids: set[int] | None = None) -> list[dict[str, Any]]:
    out = _run(["ps", "-eo", "pid=,comm="])
    found = []
    for line in (out or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid, comm = int(parts[0]), parts[1].strip()
        if comm in AGENT_COMMANDS and pid not in (exclude_pids or set()):
            found.append({"pid": pid, "command": comm})
    return found[:50]


def detect_conflicts(exclude_pids: set[int] | None = None) -> list[dict[str, str]]:
    conflicts = [{"kind": "tmux_session", "description": f"tmux session '{name}'"} for name in tmux_sessions()]
    conflicts += [
        {"kind": "process", "description": f"{p['command']} process (pid {p['pid']}) not started by the Orchestrator"}
        for p in agent_processes(exclude_pids)
    ]
    return conflicts[:50]


def describe_mode(config: Config) -> str:
    if config.operation_mode == "monitoring":
        return "monitoring: existing agents keep running; no jobs are claimed"
    if config.operation_mode == "hybrid":
        n = sum(1 for a in config.agents.values() if a.enabled)
        return f"hybrid: existing agents keep running; jobs are claimed only for {n} locally registered agent(s)"
    return "managed: approved jobs are claimed and run through the configured provider adapters"


class MonitoringForwarder:
    """Forwards detected existing agents as heartbeats through the reporting SDK (optional dependency)."""

    def __init__(self, config: Config, reporter: Any = None) -> None:
        self.config = config
        self.reporter = reporter
        if reporter is None and config.monitoring.forward_status:
            self.reporter = self._make_reporter()

    def _make_reporter(self) -> Any:
        try:
            from pjsmidnightlabs import Reporter  # optional dependency (sdk/python)
        except ImportError:
            log.warning("monitoring.forward_status needs the 'pjsmidnightlabs' SDK (pip install '.[monitoring]')")
            return None
        from pml_orchestrator.credentials import CredentialError, read_secret_file

        try:
            key = read_secret_file(self.config.monitoring.api_key_file or "")
        except (CredentialError, OSError) as exc:
            log.warning("monitoring reporter disabled: %s", exc)
            return None
        return Reporter(api_url=self.config.monitoring.report_url, api_key=key, max_retries=1)

    def forward(self, conflicts: list[dict[str, str]]) -> int:
        if self.reporter is None:
            return 0
        prefix = self.config.monitoring.agent_prefix
        sent = 0
        for c in conflicts:
            name = _SAFE.sub("-", f"{prefix}-{c['kind']}-{c['description']}")[:64]
            self.reporter.heartbeat(name, status="working", message=c["description"])
            sent += 1
        return sent
