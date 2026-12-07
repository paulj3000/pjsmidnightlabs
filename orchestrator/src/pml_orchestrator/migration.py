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
import os
import re
import shutil
import subprocess
from pathlib import Path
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


_ORCH_NAME_RE = re.compile(r"orchestrat", re.IGNORECASE)
_OWN_NAMES = ("pml-orchestrator", "pml_orchestrator")


def other_orchestrator_processes(proc_root: str = "/proc", own_pid: int | None = None) -> list[dict[str, Any]]:
    """Python processes whose script name mentions "orchestrator" and are not this package (read-only).

    Only the pid and the *base name* of the script are reported — never the full command line, which can contain
    paths or secrets.
    """
    own_pid = os.getpid() if own_pid is None else own_pid
    found: list[dict[str, Any]] = []
    try:
        entries = sorted(os.listdir(proc_root), key=lambda e: (len(e), e))
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit() or int(entry) == own_pid:
            continue
        try:
            raw = Path(proc_root, entry, "cmdline").read_bytes()
        except OSError:
            continue
        argv = [a.decode(errors="replace") for a in raw.split(b"\0") if a]
        if not argv or "python" not in os.path.basename(argv[0]):
            continue
        for arg in argv[1:4]:
            if arg.startswith("-"):
                continue
            base = os.path.basename(arg)
            if _ORCH_NAME_RE.search(base) and not any(n in arg for n in _OWN_NAMES):
                found.append({"pid": int(entry), "script": _SAFE.sub("_", base)[:60]})
                break
        if len(found) >= 20:
            break
    return found


def manual_worktrees(config: Config, owned_paths: set[str]) -> list[dict[str, str]]:
    """Git worktrees of configured repositories that the Orchestrator did not create (``git worktree list``)."""
    from pml_orchestrator.worktree import GitError, git, parse_worktree_list

    out: list[dict[str, str]] = []
    for ref, repo in config.repositories.items():
        if not repo.path or not os.path.isdir(repo.path):
            continue
        try:
            listing = git(["worktree", "list", "--porcelain"], cwd=repo.path, timeout=30).stdout
        except (GitError, OSError, subprocess.SubprocessError):
            continue
        for item in parse_worktree_list(listing):
            path = str(item.get("path") or "")
            if not path or os.path.realpath(path) == os.path.realpath(repo.path) or path in owned_paths:
                continue
            out.append({"repository_ref": ref, "path": path, "branch": str(item.get("branch") or "(detached)")})
    return out[:100]


def migration_plan(config: Config, owned_worktrees: set[str] | None = None) -> dict[str, Any]:
    """Read-only migration report: what already runs on this machine and how the Orchestrator would coexist.

    Nothing is stopped, attached to, moved or modified.
    """
    sessions = tmux_sessions()
    processes = agent_processes()
    others = other_orchestrator_processes()
    worktrees = manual_worktrees(config, owned_worktrees or set())
    busy = bool(sessions or processes or others)
    recommended = "monitoring" if busy or config.operation_mode == "monitoring" else config.operation_mode
    steps = [
        "Keep the existing setup running; the Orchestrator never stops, attaches to or modifies it.",
        "Start in monitoring mode and check the host page (facts, heartbeats, reported conflicts).",
        "For new work, add a repository entry whose worktree_root is a directory no existing agent uses.",
        "Switch to hybrid with one locally registered agent profile; run a simulated job first.",
        "Retire the old orchestrator yourself when you are confident (its units, scripts and worktrees are yours).",
    ]
    return {
        "operation_mode": config.operation_mode,
        "recommended_mode": recommended,
        "tmux_sessions": sessions,
        "agent_processes": processes,
        "other_orchestrators": others,
        "manual_worktrees": worktrees,
        "steps": steps,
        "modifies_anything": False,
    }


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
