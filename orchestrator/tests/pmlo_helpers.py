"""Shared helpers for the Orchestrator tests (kept out of conftest.py so imports are unambiguous)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

GIT_ID = ["-c", "user.name=Test Owner", "-c", "user.email=owner@example.invalid", "-c", "commit.gpgsign=false"]


def run_git(*args: str, cwd: str | Path) -> str:
    out = subprocess.run(["git", *GIT_ID, *args], cwd=cwd, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def config_dict(tmp_path: Path, api_url: str, repo: dict[str, Any] | None = None, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "api_url": api_url,
        "operation_mode": "managed",
        "execution": {
            "enabled": True,
            "max_concurrent": 1,
            "poll_interval_seconds": 1,
            "heartbeat_interval_seconds": 5,
            "cancel_grace_seconds": 2,
            "max_duration_seconds": 120,
            "allowed_roots": [repo["root"]] if repo else [],
            "env_allowlist": [],
        },
        "providers": {"simulated": {"enabled": True, "write_commit": True, "slow_seconds": 30}},
        "state": {"dir": str(tmp_path / "state"), "data_dir": str(tmp_path / "data")},
        "logging": {"dir": str(tmp_path / "logs")},
    }
    if repo:
        data["repositories"] = {
            "app": {
                "path": repo["path"],
                "worktree_root": repo["worktree_root"],
                "allowed_remotes": [repo["origin"]],
                "base_branches": ["main"],
                "repository": "acme/app",
            }
        }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key] = {**data[key], **value}
        else:
            data[key] = value
    return data


def _toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    return "[" + ", ".join(_toml(v) for v in value) + "]"


def write_toml(path, data: dict, prefix: str = "") -> None:
    lines: list[str] = []

    def emit(table: dict, name: str) -> None:
        scalars = {k: v for k, v in table.items() if not isinstance(v, dict)}
        if name:
            lines.append(f"[{name}]")
        lines.extend(f'"{k}" = {_toml(v)}' for k, v in scalars.items())
        for k, v in table.items():
            if isinstance(v, dict):
                emit(v, f'{name}."{k}"' if name else f'"{k}"')

    emit(data, prefix)
    path.write_text("\n".join(lines) + "\n")
    os.chmod(path, 0o600)
