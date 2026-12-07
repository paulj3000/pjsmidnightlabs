#!/usr/bin/env python3
"""SIMULATED Orchestrator host for local development and demos (never a real machine enrollment).

Runs the real host package (``orchestrator/src/pml_orchestrator``) against the local API
(``scripts/local_api.py``) with the built-in ``simulated`` provider only: no AI CLI, no credentials, no real
repository. Everything lives in a fresh temporary directory created by this script:

* ``origin.git``  - a throwaway bare repository (the job's "remote"), with one commit on the base branch;
* ``src/app``     - the owner checkout (never modified by jobs);
* ``worktrees/``  - job worktrees (one branch per job);
* ``config.toml`` - the host configuration (0600; managed mode, local execution on, simulated provider only);
* ``state/``, ``data/`` (host credential, 0600), ``logs/``.

The directory is deleted on exit unless ``--keep`` is given. ``--workdir`` must be a new or empty directory.

Lifecycle demo:

1. ``python scripts/local_api.py`` and the frontend (``npm run dev``), sign in.
2. Hosts -> Add host: create an enrollment token (link it to your project). Save it to a 0600 file
   (tokens are never accepted on the command line; they would be visible in ``ps`` and shell history)::

       umask 077; echo "pmle_..." > /tmp/pml-token

3. ``python scripts/simulate_host.py --token-file /tmp/pml-token --repository demo-org/web``
   The host registers, heartbeats and appears online. Then enable remote execution (account), the project's
   execution policy and the host's execution switch on the website, create agent/execution profiles with a
   ``simulated_*`` command template, create a job for a task whose repository is ``--repository``, submit,
   approve and dispatch it. The host claims it, runs the simulated agent in a worktree (with a commit when
   ``--write-commit``), streams events and completes. ``simulated_slow`` lets you try cancel/emergency stop.

Options: ``--once`` runs a single poll cycle (waits for a claimed job) and exits; ``--token-stdin`` reads the
token from stdin.

Never as root (owner decision): the Orchestrator never executes jobs as root, simulated jobs included, and
there is no override. This script refuses to start as root. In a sandbox or container that only gives you root,
create the dedicated unprivileged user once and run the host as that user::

    scripts/setup_sim_user.sh                                   # creates "pmlsim" (idempotent)
    setpriv --reuid=pmlsim --regid=pmlsim --init-groups -- env HOME=/home/pmlsim \
        python3 scripts/simulate_host.py --token-file /tmp/pml-token   # token file readable by pmlsim

The Playwright helper (``frontend/e2e/simulatedHost.ts``) does exactly that when the test process is root.

Usage:  python scripts/simulate_host.py (--token-file PATH | --token-stdin) [--api-url http://127.0.0.1:8787]
            [--repository demo-org/web] [--base-branch main] [--workdir DIR] [--keep] [--once]
            [--slow-seconds 20] [--no-write-commit] [--display-name NAME]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestrator" / "src"))

REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
GIT_ID = ["-c", "user.name=Simulated Owner", "-c", "user.email=owner@simulated.invalid", "-c", "commit.gpgsign=false"]


def git(*args: str, cwd: Path | None = None) -> None:
    subprocess.run(["git", *GIT_ID, *args], cwd=cwd, check=True, capture_output=True, text=True)


def make_repository(root: Path, base_branch: str) -> dict[str, str]:
    """A throwaway bare origin plus an owner checkout with one commit on the base branch."""
    origin, checkout, worktrees = root / "origin.git", root / "src" / "app", root / "worktrees" / "app"
    git("init", "-q", "--bare", "-b", base_branch, str(origin))
    git("clone", "-q", str(origin), str(checkout))
    git("checkout", "-q", "-B", base_branch, cwd=checkout)
    (checkout / "README.md").write_text("Simulated repository for Pjs Midnight Labs local demos.\n")
    git("add", "README.md", cwd=checkout)
    git("commit", "-q", "-m", "Initial simulated commit", cwd=checkout)
    git("push", "-q", "origin", base_branch, cwd=checkout)
    worktrees.parent.mkdir(parents=True, exist_ok=True)
    return {"origin": str(origin), "path": str(checkout), "worktree_root": str(worktrees)}


def host_config(root: Path, args: argparse.Namespace, repo: dict[str, str]) -> dict[str, Any]:
    return {
        "api_url": args.api_url,
        "operation_mode": "managed",
        "display_name": args.display_name,
        "tags": ["simulated"],
        "execution": {
            "enabled": True,
            "max_concurrent": 1,
            "poll_interval_seconds": args.poll_seconds,
            "heartbeat_interval_seconds": args.heartbeat_seconds,
            "cancel_grace_seconds": 2,
            "max_duration_seconds": 600,
            "allowed_roots": [str(root)],
            "env_allowlist": [],
        },
        "repositories": {
            "app": {
                "path": repo["path"],
                "worktree_root": repo["worktree_root"],
                "allowed_remotes": [repo["origin"]],
                "base_branches": [args.base_branch],
                "repository": args.repository,
            }
        },
        # Only the simulated provider: no AI CLI is ever started by this script.
        "providers": {
            "simulated": {"enabled": True, "write_commit": args.write_commit, "slow_seconds": args.slow_seconds}
        },
        "watchdog": {
            "connectivity_timeout_seconds": min(30, args.max_offline_seconds),
            "max_offline_seconds": args.max_offline_seconds,
        },
        "state": {"dir": str(root / "state"), "data_dir": str(root / "data")},
        "logging": {"dir": str(root / "logs")},
    }


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value))  # a TOML basic string is a JSON string for these values


def write_toml(path: Path, data: dict[str, Any]) -> None:
    lines: list[str] = []

    def emit(table: dict[str, Any], name: str) -> None:
        if name:
            lines.append(f"[{name}]")
        lines.extend(f"{json.dumps(k)} = {_toml_value(v)}" for k, v in table.items() if not isinstance(v, dict))
        for key, value in table.items():
            if isinstance(value, dict):
                emit(value, f"{name}.{json.dumps(key)}" if name else json.dumps(key))

    emit(data, "")
    path.write_text("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


def read_token(args: argparse.Namespace) -> str:
    from pml_orchestrator.credentials import read_secret_file

    token = read_secret_file(args.token_file) if args.token_file else sys.stdin.readline()
    token = token.strip()
    if not token.startswith("pmle_"):
        raise SystemExit("that does not look like an enrollment token (pmle_...)")
    return token


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--token-file", help="enrollment token file (mode 0600)")
    source.add_argument("--token-stdin", action="store_true", help="read the enrollment token from stdin")
    parser.add_argument("--api-url", default="http://127.0.0.1:8787", help="local API base URL (loopback only)")
    parser.add_argument("--repository", default="demo-org/web", help="owner/repo the jobs name")
    parser.add_argument("--base-branch", default="main")
    parser.add_argument("--workdir", help="new or empty directory (default: a new temporary directory)")
    parser.add_argument("--keep", action="store_true", help="keep the working directory on exit")
    parser.add_argument("--once", action="store_true", help="run one poll cycle (waits for a claimed job)")
    parser.add_argument("--slow-seconds", type=int, default=20, help="duration of the simulated_slow template")
    parser.add_argument("--no-write-commit", dest="write_commit", action="store_false")
    parser.add_argument("--display-name", default="Simulated host")
    parser.add_argument("--heartbeat-seconds", type=int, default=5)
    parser.add_argument("--poll-seconds", type=int, default=2)
    parser.add_argument("--max-offline-seconds", type=int, default=60, help="local [watchdog] max_offline_seconds")
    args = parser.parse_args(argv)
    if (urlsplit(args.api_url).hostname or "") not in LOOPBACK:
        parser.error("--api-url must point at the local API (127.0.0.1/localhost): this is a simulated host")
    if not REPOSITORY_RE.match(args.repository):
        parser.error("--repository must be owner/repo")
    if not BRANCH_RE.match(args.base_branch) or ".." in args.base_branch:
        parser.error("--base-branch is not a valid branch name")
    if not 1 <= args.max_offline_seconds <= 3600:
        parser.error("--max-offline-seconds must be between 1 and 3600")
    return args


def prepare_workdir(args: argparse.Namespace) -> tuple[Path, bool]:
    if not args.workdir:
        return Path(tempfile.mkdtemp(prefix="pml-simulated-host-")).resolve(), True
    root = Path(args.workdir).resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise SystemExit("--workdir must be a new or empty directory (this script never touches existing files)")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root, True


ROOT_REFUSAL = (
    "refusing to run as root: the Orchestrator never executes jobs as root, simulated jobs included, and there is"
    " no override. Run as an ordinary user; in a root-only sandbox or container create one with"
    " scripts/setup_sim_user.sh and start this script as that user (setpriv/runuser/sudo -u)."
)


def refuse_root() -> None:
    from pml_orchestrator import safety

    if safety.effective_uid() == 0:
        raise SystemExit(ROOT_REFUSAL)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    refuse_root()  # before anything is read, written or registered
    from pml_orchestrator import cli
    from pml_orchestrator.api import OrchestratorClient
    from pml_orchestrator.config import parse_config
    from pml_orchestrator.credentials import HostCredential, save_credential
    from pml_orchestrator.service import Orchestrator
    from pml_orchestrator.state import StateStore

    token = read_token(args)
    os.umask(0o077)
    root, created = prepare_workdir(args)
    orch = state = None
    try:
        repo = make_repository(root, args.base_branch)
        data = host_config(root, args, repo)
        write_toml(root / "config.toml", data)
        cfg = parse_config(data, source=str(root / "config.toml"))
        enabled = [name for name, provider in cfg.providers.items() if getattr(provider, "enabled", False)]
        if enabled != ["simulated"]:
            raise SystemExit(f"unexpected providers enabled: {enabled}")

        # Register with the enrollment token (single use), store the host credential (0600) in data/.
        client = OrchestratorClient(cfg.api_url, None, use_env_proxy=False, max_retries=1)
        registration = client.register(token, cli._registration_facts(cfg))
        save_credential(cfg.data_dir, HostCredential(registration["host_id"], registration["credential"], cfg.api_url))
        print(f"SIMULATED host {registration['host_id']} registered (working directory {root})")
        print(f"  repository {args.repository} (base {args.base_branch}) -> throwaway origin {repo['origin']}")

        client = OrchestratorClient(cfg.api_url, registration["credential"], use_env_proxy=False)
        state = StateStore(cfg.state_dir)
        # Never inspect this machine's processes: a simulated host reports no conflicting agents.
        orch = Orchestrator(cfg, client, state, conflict_detector=lambda pids: [], event_flush_interval=0.5)
        signal.signal(signal.SIGTERM, lambda *_: orch.request_stop())
        signal.signal(signal.SIGINT, lambda *_: orch.request_stop())
        print("polling for jobs (Ctrl-C to stop)" if not args.once else "running one poll cycle")
        orch.run(once=args.once, once_timeout=args.slow_seconds + 120)
        return 0
    finally:
        if orch is not None:
            orch.shutdown(timeout=10)
        if state is not None:
            state.close()
        if created and not args.keep:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
