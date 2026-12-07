"""Host facts, resource utilisation and local resource-limit enforcement.

Never collects usernames, paths, environment variables or IPs."""

from __future__ import annotations

import functools
import os
import platform
import shutil
import socket
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pml_orchestrator import __version__
from pml_orchestrator.config import RESOURCE_LIMIT_NAMES

try:
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]


def is_wsl() -> bool:
    try:
        with open("/proc/sys/kernel/osrelease", encoding="ascii", errors="replace") as fh:
            release = fh.read().lower()
    except OSError:
        release = platform.release().lower()
    return "microsoft" in release or "wsl" in release


def os_name() -> str:
    system = platform.system().lower()
    if system == "linux":
        return "wsl" if is_wsl() else "linux"
    if system == "darwin":
        return "macos"
    if system == "windows":
        return "windows"
    return "linux"


def os_version() -> str:
    try:
        info = platform.freedesktop_os_release()
        value = info.get("PRETTY_NAME") or f"{info.get('NAME', '')} {info.get('VERSION_ID', '')}".strip()
        if value:
            return value[:100]
    except OSError:
        pass
    return f"{platform.system()} {platform.release()}"[:100]


def architecture() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    return "other"


def _meminfo() -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                parts = rest.split()
                if parts and parts[0].isdigit():
                    values[key] = int(parts[0])  # kB
    except OSError:
        pass
    return values


def _cpu_times() -> tuple[int, int] | None:
    try:
        with open("/proc/stat", encoding="ascii") as fh:
            fields = fh.readline().split()[1:]
        nums = [int(x) for x in fields]
    except (OSError, ValueError):
        return None
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
    return sum(nums), idle


class ResourceSampler:
    """CPU percentage is computed between consecutive samples (first call measures over a short interval)."""

    def __init__(self, disk_path: str = "/") -> None:
        self.disk_path = disk_path
        self._last = _cpu_times()

    def cpu_percent(self) -> float:
        now = _cpu_times()
        if self._last is None or now is None:
            return 0.0
        total = now[0] - self._last[0]
        idle = now[1] - self._last[1]
        if total <= 0:
            time.sleep(0.2)
            later = _cpu_times() or now
            total, idle = later[0] - now[0], later[1] - now[1]
            now = later
        self._last = now
        return round(100.0 * (1 - idle / total), 1) if total > 0 else 0.0

    def sample(self) -> dict[str, Any]:
        mem = _meminfo()
        total_kb = mem.get("MemTotal", 0)
        avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
        disk_path = self.disk_path if os.path.exists(self.disk_path) else "/"
        disk = shutil.disk_usage(disk_path)
        return {
            "cpu_percent": self.cpu_percent(),
            "memory_percent": round(100.0 * (1 - avail_kb / total_kb), 1) if total_kb else 0.0,
            "disk_percent": round(100.0 * disk.used / disk.total, 1) if disk.total else 0.0,
        }


def host_facts(*, disk_path: str = "/", hostname: str | None = None, display_name: str | None = None) -> dict[str, Any]:
    mem = _meminfo()
    disk = shutil.disk_usage(disk_path if os.path.exists(disk_path) else "/")
    facts: dict[str, Any] = {
        "hostname": (hostname or socket.gethostname().split(".")[0])[:253],
        "os": os_name(),
        "os_version": os_version(),
        "architecture": architecture(),
        "cpu_count": os.cpu_count() or 1,
        "memory_mb": mem.get("MemTotal", 0) // 1024,
        "disk_total_mb": disk.total // (1024 * 1024),
        "disk_free_mb": disk.free // (1024 * 1024),
        "orchestrator_version": __version__,
    }
    if display_name:
        facts["display_name"] = display_name[:100]
    return facts


# ---------------------------------------------------------------- resource limit enforcement
#
# Each limit of the [resources]/[execution] configuration is reported to the website as one of
#   enforced        configured and applied by a mechanism that exists on this machine;
#   unsupported     configured, but this operating system has no mechanism for it;
#   unavailable     configured, the OS could enforce it but the mechanism is not usable here (for example no
#                   user systemd manager or no delegated cgroup v2 controller);
#   not_configured  no value is set locally.
# A limit listed in ``resources.required`` that is not ``enforced`` blocks execution: nothing is ignored silently.
# Nothing here needs root: systemd scopes are created in the *user* manager, rlimits are lowered in the child.

ENFORCED, UNSUPPORTED, UNAVAILABLE, NOT_CONFIGURED = "enforced", "unsupported", "unavailable", "not_configured"
SCOPE_BUS_ENV = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
_SCOPE_PROBE_ENV = ("PATH", "HOME", *SCOPE_BUS_ENV)
SCOPE_CONTROLLERS = {"memory": "memory", "cpu": "cpu", "process_count": "pids"}


@dataclass
class Enforcement:
    """What this host can enforce for a job, and how. ``status`` is reported in heartbeats."""

    isolation: str  # systemd_scope | rlimit | none
    status: dict[str, str]
    mechanisms: dict[str, str] = field(default_factory=dict)  # limit -> human-readable mechanism
    scope_properties: list[str] = field(default_factory=list)  # systemd-run -p values
    rlimits: list[tuple[int, int]] = field(default_factory=list)  # (resource.RLIMIT_*, value)
    required: list[str] = field(default_factory=list)
    detail: str = ""

    def facts(self) -> dict[str, Any]:
        return {"resource_enforcement": dict(self.status), "isolation": self.isolation}

    def unenforceable_required(self) -> list[str]:
        return [name for name in self.required if self.status.get(name) != ENFORCED]

    def describe(self) -> list[str]:
        return [
            f"{name}: {self.status[name]}" + (f" ({self.mechanisms[name]})" if name in self.mechanisms else "")
            for name in self.status
        ]

    def wrap_argv(self, argv: list[str], unit: str, runtime_max_seconds: float | None = None) -> list[str]:
        """Prefix the agent command with a transient systemd *user* scope carrying the cgroup limits.

        ``RuntimeMaxSec`` makes systemd itself stop the scope after the maximum duration (plus margin), so the
        bound holds even if the Orchestrator process dies while the agent runs."""
        if self.isolation != "systemd_scope":
            return list(argv)
        prefix = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}"]
        props = list(self.scope_properties)
        if runtime_max_seconds:
            props.append(f"RuntimeMaxSec={int(runtime_max_seconds)}")
        for prop in props:
            prefix += ["-p", prop]
        # systemd-run needs the user bus address; the agent itself does not get it.
        strip = [arg for name in SCOPE_BUS_ENV for arg in ("-u", name)]
        return [*prefix, "--", shutil.which("env") or "/usr/bin/env", *strip, *argv]

    def scope_env(self, env: dict[str, str]) -> dict[str, str]:
        """Environment for ``systemd-run`` (adds the user bus location, removed again before the agent starts)."""
        if self.isolation != "systemd_scope":
            return env
        out = dict(env)
        for name in SCOPE_BUS_ENV:
            if os.environ.get(name):
                out[name] = os.environ[name]
        return out

    def preexec(self) -> Callable[[], None] | None:
        """Lowers rlimits in the forked child only (never in the Orchestrator). Nothing but setrlimit runs there."""
        if not self.rlimits or resource is None:
            return None
        limits = list(self.rlimits)
        setrlimit = resource.setrlimit

        def apply() -> None:  # pragma: no cover - runs in the child between fork and exec
            for which, value in limits:
                setrlimit(which, (value, value))

        return apply


def cgroup_v2() -> bool:
    return os.path.exists("/sys/fs/cgroup/cgroup.controllers")


def delegated_controllers(uid: int | None = None) -> set[str]:
    """cgroup v2 controllers delegated to this user's systemd manager (empty when not delegated)."""
    uid = os.getuid() if uid is None and hasattr(os, "getuid") else uid
    path = f"/sys/fs/cgroup/user.slice/user-{uid}.slice/user@{uid}.service/cgroup.controllers"
    try:
        with open(path, encoding="ascii") as fh:
            return set(fh.read().split())
    except OSError:
        return set()


@functools.lru_cache(maxsize=4)
def systemd_user_scope_available(timeout: float = 10.0) -> tuple[bool, str]:
    """Probe: can this user start a transient scope in its own systemd manager? (cached per process)"""
    if os_name() not in ("linux", "wsl"):
        return False, "systemd scopes exist only on Linux"
    if shutil.which("systemd-run") is None:
        return False, "systemd-run not found"
    if not cgroup_v2():
        return False, "cgroup v2 (unified hierarchy) is not mounted"
    try:
        proc = subprocess.run(
            ["systemd-run", "--user", "--scope", "--quiet", "--collect", "-p", "TasksMax=64", "--", "true"],
            capture_output=True,
            timeout=timeout,
            env={k: v for k, v in os.environ.items() if k in _SCOPE_PROBE_ENV},
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "systemd-run --user did not answer"
    if proc.returncode != 0:
        return False, "no systemd user manager is reachable (systemd-run --user failed)"
    return True, "systemd user manager with cgroup v2"


def _rlimit_available() -> bool:
    return resource is not None and os_name() in ("linux", "wsl", "macos")


def detect_enforcement(
    config: Any,
    *,
    platform: str | None = None,
    scope_probe: Callable[[], tuple[bool, str]] | None = None,
    controllers: set[str] | None = None,
) -> Enforcement:
    """Decide, per limit, whether and how it is enforced on this machine (no root, nothing is changed)."""
    rc = config.resources
    platform = platform or os_name()
    linux = platform in ("linux", "wsl")
    rlimit_ok = resource is not None and platform in ("linux", "wsl", "macos")
    scope_ok, scope_detail = False, "isolation mode does not use systemd"
    if rc.isolation in ("auto", "systemd_scope") and linux:
        scope_ok, scope_detail = (scope_probe or systemd_user_scope_available)()
    elif rc.isolation in ("auto", "systemd_scope"):
        scope_detail = "systemd scopes exist only on Linux"
    ctrls = (controllers if controllers is not None else delegated_controllers()) if scope_ok else set()
    if rc.isolation == "none":
        rlimit_ok = False
    if rc.isolation == "systemd_scope" and not scope_ok:
        rlimit_ok = False  # the owner asked for cgroups only: report what is missing instead of degrading

    status: dict[str, str] = {}
    mech: dict[str, str] = {}
    props: list[str] = []
    rlimits: list[tuple[int, int]] = []

    def unavailable() -> str:
        return UNAVAILABLE if linux else UNSUPPORTED

    status["max_concurrent_jobs"] = ENFORCED
    mech["max_concurrent_jobs"] = f"local slot limit ({config.max_concurrent})"
    status["max_duration"] = ENFORCED
    mech["max_duration"] = "local timer, process tree terminated"

    # memory
    if rc.memory_max_mb <= 0:
        status["memory"] = NOT_CONFIGURED
    elif scope_ok and "memory" in ctrls:
        status["memory"], mech["memory"] = ENFORCED, "systemd MemoryMax"
        props.append(f"MemoryMax={rc.memory_max_mb}M")
    elif rlimit_ok and linux:
        status["memory"], mech["memory"] = ENFORCED, "RLIMIT_AS (virtual memory, per process)"
        rlimits.append((resource.RLIMIT_AS, rc.memory_max_mb * 1024 * 1024))
    else:
        status["memory"] = unavailable()

    # cpu: rate (scope CPUQuota) and/or per-process CPU time (RLIMIT_CPU)
    cpu_parts: list[str] = []
    cpu_missing = False
    if rc.cpu_quota_percent > 0:
        if scope_ok and "cpu" in ctrls:
            props.append(f"CPUQuota={rc.cpu_quota_percent}%")
            cpu_parts.append("systemd CPUQuota")
        else:
            cpu_missing = True
    if rc.cpu_time_seconds > 0:
        if rlimit_ok:
            rlimits.append((resource.RLIMIT_CPU, rc.cpu_time_seconds))
            cpu_parts.append("RLIMIT_CPU (CPU seconds per process)")
        else:
            cpu_missing = True
    if rc.cpu_quota_percent <= 0 and rc.cpu_time_seconds <= 0:
        status["cpu"] = NOT_CONFIGURED
    elif cpu_missing:
        status["cpu"] = unavailable()
    else:
        status["cpu"], mech["cpu"] = ENFORCED, " + ".join(cpu_parts)

    # process count
    if rc.max_processes <= 0:
        status["process_count"] = NOT_CONFIGURED
    elif scope_ok and "pids" in ctrls:
        status["process_count"], mech["process_count"] = ENFORCED, "systemd TasksMax"
        props.append(f"TasksMax={rc.max_processes}")
    elif rlimit_ok:
        status["process_count"] = ENFORCED
        mech["process_count"] = "RLIMIT_NPROC (counts every process of this user)"
        rlimits.append((resource.RLIMIT_NPROC, rc.max_processes))
    else:
        status["process_count"] = unavailable()

    # disk, logs, artifacts
    status["min_disk_free"] = ENFORCED if rc.min_free_disk_mb > 0 else NOT_CONFIGURED
    if rc.min_free_disk_mb > 0:
        mech["min_disk_free"] = "checked before start and while running"
    status["max_log_bytes"] = ENFORCED if rc.max_log_bytes > 0 else NOT_CONFIGURED
    if rc.max_log_bytes > 0:
        mech["max_log_bytes"] = "local job log truncated"
    if rc.max_artifact_bytes <= 0:
        status["max_artifact_bytes"] = NOT_CONFIGURED
    elif rlimit_ok:
        status["max_artifact_bytes"], mech["max_artifact_bytes"] = ENFORCED, "RLIMIT_FSIZE (largest file written)"
        rlimits.append((resource.RLIMIT_FSIZE, rc.max_artifact_bytes))
    else:
        status["max_artifact_bytes"] = unavailable()

    if scope_ok and props:
        isolation = "systemd_scope"
    elif rlimits:
        isolation = "rlimit"
    else:
        isolation = "none"
    if not (scope_ok and props):
        props = []
    return Enforcement(
        isolation=isolation,
        status={name: status[name] for name in RESOURCE_LIMIT_NAMES},
        mechanisms=mech,
        scope_properties=props,
        rlimits=rlimits,
        required=list(rc.required),
        detail=scope_detail,
    )


def disk_free_mb(path: str) -> int:
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return shutil.disk_usage(probe or "/").free // (1024 * 1024)
