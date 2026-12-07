"""Host facts and resource utilisation. Never collects usernames, paths, environment variables or IPs."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import time
from typing import Any

from pml_orchestrator import __version__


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
