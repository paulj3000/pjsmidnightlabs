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
_HOST_ID = re.compile(r"^hst_[0-9a-z]{26}$")
# Detected command -> provider label for the structured report context (SDK >= 2.1).
_PROVIDER_FOR_COMMAND = {"claude": "claude_code", "codex": "codex", "copilot": "copilot_cli"}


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
        {
            "kind": "process",
            "description": f"{p['command']} process (pid {p['pid']}) not started by the Orchestrator",
            "command": p["command"],
        }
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


def _sdk_supports_context() -> bool:
    try:
        import pjsmidnightlabs  # optional dependency (sdk/python)
    except ImportError:
        return False
    return hasattr(pjsmidnightlabs, "ReportContext")


class MonitoringForwarder:
    """Forwards detected existing agents as heartbeats through the reporting SDK (optional dependency).

    With SDK >= 2.1 each heartbeat also carries a structured context (this host's id and, for detected
    processes, the provider label). Older SDKs keep receiving exactly the previous call.
    """

    def __init__(
        self,
        config: Config,
        reporter: Any = None,
        *,
        host_id: str | None = None,
        context_supported: bool | None = None,
    ) -> None:
        self.config = config
        self.reporter = reporter
        self._host_id = host_id
        self._host_id_loaded = host_id is not None
        self.context_supported = _sdk_supports_context() if context_supported is None else context_supported
        if reporter is None and config.monitoring.forward_status:
            self.reporter = self._make_reporter()

    def _host_label(self) -> str | None:
        if not self._host_id_loaded:
            self._host_id_loaded = True
            from pml_orchestrator.credentials import CredentialError, load_credential

            try:
                self._host_id = load_credential(self.config.data_dir).host_id if self.config.data_dir else None
            except (CredentialError, OSError, ValueError):
                self._host_id = None
        return self._host_id if self._host_id and _HOST_ID.match(self._host_id) else None

    def _context(self, conflict: dict[str, str]) -> dict[str, Any] | None:
        if not self.context_supported:
            return None
        ctx: dict[str, Any] = {}
        host_id = self._host_label()
        if host_id:
            ctx["host_id"] = host_id
        provider = _PROVIDER_FOR_COMMAND.get(conflict.get("command") or "")
        if provider:
            ctx["provider"] = provider
        return ctx or None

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
            ctx = self._context(c)
            if ctx:
                self.reporter.heartbeat(name, status="working", message=c["description"], context=ctx)
            else:
                self.reporter.heartbeat(name, status="working", message=c["description"])
            sent += 1
        return sent
