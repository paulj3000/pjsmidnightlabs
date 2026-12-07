"""``pml-orchestrator`` command-line interface."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import getpass
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from pml_orchestrator import __version__
from pml_orchestrator.api import ApiError, OrchestratorClient
from pml_orchestrator.config import (
    Config,
    ConfigError,
    config_file_warnings,
    default_config_path,
    default_data_dir,
    default_state_dir,
    load_config,
)
from pml_orchestrator.credentials import (
    ENROLLMENT_TOKEN_RE,
    CredentialError,
    HostCredential,
    credentials_path,
    delete_credential,
    load_credential,
    read_secret_file,
    save_credential,
)
from pml_orchestrator.executor import build_env
from pml_orchestrator.migration import describe_mode, detect_conflicts, migration_plan
from pml_orchestrator.providers import PROVIDER_NAMES, CommandContext, adapter_for_job, provider_statuses
from pml_orchestrator.providers.base import version_tuple
from pml_orchestrator.providers.claude_code import MAX_BUDGET_MIN_VERSION
from pml_orchestrator.providers.opencode import OpenCodeAdapter
from pml_orchestrator.redact import redact_text
from pml_orchestrator.resources import detect_enforcement, host_facts, is_wsl
from pml_orchestrator.runner import JobRejected, validate_assignment
from pml_orchestrator.safety import SafetyError, effective_uid
from pml_orchestrator.service import (
    Orchestrator,
    local_execution_state,
    recover_interrupted,
    strip_v051_facts,
    uncertain_jobs,
)
from pml_orchestrator.state import StateStore
from pml_orchestrator.worktree import GitError, WorktreeManager

PID_FILE = "orchestrator.pid"
LOCK_FILE = "orchestrator.lock"

INIT_TEMPLATE = """# Pjs Midnight Labs Orchestrator configuration. Full reference: config.example.toml
api_url = "{api_url}"
# monitoring (report only, never run jobs) | managed | hybrid
operation_mode = "monitoring"

[execution]
# Jobs are never executed unless this is true (and execution is enabled on the website as well).
enabled = false
max_concurrent = 1
poll_interval_seconds = 15
heartbeat_interval_seconds = 60
# Every repository path and worktree root must be inside one of these absolute directories.
allowed_roots = []
env_allowlist = []

# [repositories.my-app]
# path = "/home/me/src/my-app"
# worktree_root = "/home/me/pml-worktrees/my-app"
# allowed_remotes = ["git@github.com:me/my-app.git"]
# base_branches = ["main"]

[providers.simulated]
enabled = true
"""


class CliError(Exception):
    pass


# ---------------------------------------------------------------- helpers


def _out(args: argparse.Namespace, data: Any, text: str | None = None) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, default=str))
    else:
        print(text if text is not None else json.dumps(data, indent=2, default=str))


def _config(args: argparse.Namespace) -> Config:
    return load_config(args.config)


def _client(cfg: Config, cred: HostCredential | None = None) -> OrchestratorClient:
    return OrchestratorClient(cfg.api_url, cred.credential if cred else None)


def _pid_path(cfg: Config) -> Path:
    return Path(cfg.state_dir) / PID_FILE


def _running_pid(cfg: Config) -> int | None:
    try:
        pid = int(_pid_path(cfg).read_text().strip())
    except (OSError, ValueError):
        return None
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return None
    return pid if ("pml-orchestrator" in cmdline or "pml_orchestrator" in cmdline) else None


def _registration_facts(cfg: Config) -> dict[str, Any]:
    enforcement = detect_enforcement(cfg)
    enabled, _ = local_execution_state(cfg, enforcement)
    facts = host_facts(disk_path=cfg.state_dir, hostname=cfg.hostname, display_name=cfg.display_name)
    facts.update(
        {
            "providers": [s.to_fact() for s in provider_statuses(cfg) if s.reportable],
            "operation_mode": cfg.operation_mode,
            "local_execution_enabled": enabled,
            "max_concurrent": cfg.max_concurrent,
        }
    )
    if cfg.tags:
        facts["tags"] = cfg.tags
    facts.update(enforcement.facts())  # additive v0.5.1 facts (resource_enforcement, isolation)
    return facts


def _register(client: OrchestratorClient, token: str, facts: dict[str, Any]) -> Any:
    """Register; an older (v0.5.0) server answers 422 to the additive v0.5.1 facts, so retry once in the v0.5.0
    shape. The server validates the facts before it consumes the single-use enrollment token."""
    try:
        return client.register(token, facts)
    except ApiError as exc:
        legacy = strip_v051_facts(facts)
        if exc.status != 422 or exc.code != "validation_error" or legacy == facts:
            raise
    print("note: the server does not accept v0.5.1 host facts; registered with the v0.5.0 shape")
    return client.register(token, legacy)


# ---------------------------------------------------------------- commands


def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.config) if args.config else default_config_path()
    if path.exists():
        print(f"configuration already exists: {path} (not modified)")
    else:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(INIT_TEMPLATE.format(api_url=args.api_url))
        print(f"created {path}")
    for d in (default_data_dir(), default_state_dir()):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    print("next: edit the configuration, run 'pml-orchestrator validate', then 'pml-orchestrator register'")
    return 0


def _read_token(args: argparse.Namespace) -> str:
    if args.token_file:
        token = read_secret_file(args.token_file)
    elif args.token_stdin:
        token = getpass.getpass("Enrollment token: ") if sys.stdin.isatty() else sys.stdin.readline()
    else:
        raise CliError("provide the enrollment token with --token-file PATH (mode 0600) or --token-stdin")
    token = token.strip()
    if not ENROLLMENT_TOKEN_RE.match(token):
        raise CliError("that does not look like an enrollment token (pmle_...)")
    return token


def cmd_register(args: argparse.Namespace) -> int:
    cfg = _config(args)
    if credentials_path(cfg.data_dir).exists() and not args.replace:
        raise CliError("this host is already registered; run 'pml-orchestrator unregister' first")
    token = _read_token(args)
    client = _client(cfg)
    data = _register(client, token, _registration_facts(cfg))
    if not isinstance(data, dict) or "host_id" not in data or "credential" not in data:
        raise CliError("unexpected registration response")
    save_credential(
        cfg.data_dir, HostCredential(host_id=data["host_id"], credential=data["credential"], api_url=cfg.api_url)
    )
    print(f"registered host {data['host_id']}; credential stored in {credentials_path(cfg.data_dir)} (0600)")
    print(f"mode: {describe_mode(cfg)}")
    return 0


def cmd_unregister(args: argparse.Namespace) -> int:
    cfg = _config(args)
    cred = load_credential(cfg.data_dir)
    if not args.yes:
        raise CliError("this revokes the host credential and disables the host; re-run with --yes to confirm")
    _client(cfg, cred).unregister()
    delete_credential(cfg.data_dir)
    print(f"host {cred.host_id} deregistered; local credential deleted")
    return 0


def cmd_rotate(args: argparse.Namespace) -> int:
    cfg = _config(args)
    cred = load_credential(cfg.data_dir)
    data = _client(cfg, cred).rotate_credentials()
    if not isinstance(data, dict) or "credential" not in data:
        raise CliError("unexpected rotation response")
    save_credential(cfg.data_dir, HostCredential(cred.host_id, data["credential"], cfg.api_url))
    print(f"credential rotated; the previous credential expires at {data.get('expires_previous_at', 'unknown')}")
    if _running_pid(cfg):
        print("restart the running service to use the new credential: pml-orchestrator stop && pml-orchestrator start")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    from pml_orchestrator.logs import setup_logging

    cfg = _config(args)
    os.umask(0o077)
    if cfg.execution_enabled and cfg.operation_mode != "monitoring" and effective_uid() == 0:
        raise CliError("refusing to run with execution enabled as root; use an unprivileged user")
    cred = load_credential(cfg.data_dir)
    Path(cfg.state_dir).mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_fd = os.open(Path(cfg.state_dir) / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise CliError("another Orchestrator instance is already running for this state directory") from None
    _pid_path(cfg).write_text(str(os.getpid()))
    setup_logging(
        cfg.log_dir,
        level=cfg.log_level,
        max_bytes=cfg.log_max_bytes,
        backup_count=cfg.log_backup_count,
        console=not args.quiet,
    )
    state = StateStore(cfg.state_dir)
    orch = Orchestrator(cfg, _client(cfg, cred), state)

    def _stop(signum: int, _frame: Any) -> None:
        orch.request_stop()

    previous = {sig: signal.signal(sig, _stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        orch.run(once=args.once)
    finally:
        if args.once:
            orch.shutdown()
        state.close()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        with contextlib.suppress(OSError):
            _pid_path(cfg).unlink()
        os.close(lock_fd)
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    cfg = _config(args)
    pid = _running_pid(cfg)
    if not pid:
        print("the Orchestrator is not running")
        return 0
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        if not Path(f"/proc/{pid}").exists():
            print("stopped")
            return 0
        time.sleep(0.2)
    print(f"sent SIGTERM to {pid}; still shutting down (running jobs are being stopped gracefully)")
    return 1


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _config(args)
    enabled, reason = local_execution_state(cfg)
    try:
        cred: HostCredential | None = load_credential(cfg.data_dir)
    except CredentialError:
        cred = None
    state = StateStore(cfg.state_dir)
    try:
        jobs = state.list_jobs(limit=200)
    finally:
        state.close()
    counts: dict[str, int] = {}
    for j in jobs:
        counts[j.status] = counts.get(j.status, 0) + 1
    data = {
        "version": __version__,
        "running_pid": _running_pid(cfg),
        "registered": bool(cred),
        "host_id": cred.host_id if cred else None,
        "operation_mode": cfg.operation_mode,
        "mode": describe_mode(cfg),
        "local_execution_enabled": enabled,
        "execution_detail": reason,
        "local_jobs": counts,
    }
    text = "\n".join(f"{k}: {v}" for k, v in data.items())
    _out(args, data, text)
    return 0


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"check": name, "status": status, "detail": detail}


def cmd_doctor(args: argparse.Namespace) -> int:
    checks: list[dict[str, str]] = []
    try:
        cfg = _config(args)
        checks.append(_check("config", "ok", cfg.source or "loaded"))
        for w in config_file_warnings(cfg.source or ""):
            checks.append(_check("config permissions", "warn", w))
    except ConfigError as exc:
        checks.append(_check("config", "fail", "; ".join(exc.errors)))
        _print_checks(args, checks)
        return 1
    enforcement = detect_enforcement(cfg)
    enabled, reason = local_execution_state(cfg, enforcement)
    checks.append(_check("execution", "ok" if enabled else "info", reason))
    checks += resource_checks(enforcement)
    if effective_uid() == 0:
        checks.append(_check("user", "warn", "running as root; job execution is refused"))
    cred = None
    try:
        cred = load_credential(cfg.data_dir)
        checks.append(_check("credential", "ok", f"host {cred.host_id}, file mode 0600"))
    except CredentialError as exc:
        checks.append(_check("credential", "fail" if credentials_path(cfg.data_dir).exists() else "warn", str(exc)))
    client = _client(cfg, cred)
    reachable, detail = client.reachable()
    checks.append(_check("api reachability", "ok" if reachable else "fail", detail))
    if cred and reachable:
        try:
            client.max_retries = 0
            server_config = client.get_config()
            checks.append(_check("api authentication", "ok", "host credential accepted"))
            checks.append(version_compatibility_check(server_config))
        except ApiError as exc:
            checks.append(_check("api authentication", "fail", f"{exc.status} {exc.code}"))
    else:
        checks.append(_check("server version", "info", "not checked (needs a registered host and a reachable API)"))
    checks += provider_checks(cfg, only=args.provider, check_auth=args.check_auth)
    if args.provider:
        _print_checks(args, checks)
        return 1 if any(c["status"] == "fail" for c in checks) else 0
    try:
        git_version = _cmd_output(["git", "--version"])
        checks.append(_check("git", "ok", git_version))
    except OSError:
        checks.append(_check("git", "fail", "git not found"))
    state = StateStore(cfg.state_dir)
    try:
        wm = WorktreeManager(cfg, state)
        for ref in cfg.repositories:
            try:
                wm.validate_repository(ref)
                checks.append(_check(f"repository {ref}", "ok", "valid checkout with an allowed remote"))
            except (SafetyError, GitError) as exc:
                checks.append(_check(f"repository {ref}", "fail", str(exc)))
    finally:
        state.close()
    checks.append(_systemd_check())
    conflicts = detect_conflicts(set())
    if conflicts:
        checks.append(
            _check("existing agents", "info", f"{len(conflicts)} existing session(s)/process(es); left untouched")
        )
    _print_checks(args, checks)
    return 1 if any(c["status"] == "fail" for c in checks) else 0


def resource_checks(enforcement: Any) -> list[dict[str, str]]:
    """Resource enforcement / isolation status (the same facts the heartbeat reports)."""
    missing = enforcement.unenforceable_required()
    isolation = enforcement.isolation
    detail = f"{isolation}" + (f" ({enforcement.detail})" if enforcement.detail else "")
    checks = [_check("isolation", "ok" if isolation != "none" else "info", detail)]
    for line in enforcement.describe():
        name = line.split(":", 1)[0]
        status = "fail" if name in missing else "ok" if enforcement.status.get(name) == "enforced" else "info"
        checks.append(_check(f"resource {name}", status, line.split(": ", 1)[1] if ": " in line else line))
    return checks


def version_compatibility_check(server_config: Any) -> dict[str, str]:
    """Compare this Orchestrator's version with the server's ``min_orchestrator_version`` (HostConfig)."""
    minimum = server_config.get("min_orchestrator_version") if isinstance(server_config, dict) else None
    local, required = version_tuple(__version__), version_tuple(minimum if isinstance(minimum, str) else None)
    if required is None or local is None:
        return _check("server version", "warn", "the server did not report a minimum Orchestrator version")
    if local < required:
        return _check(
            "server version",
            "fail",
            f"Orchestrator {__version__} is older than the server minimum {minimum}; upgrade (see installation docs)",
        )
    return _check("server version", "ok", f"Orchestrator {__version__} >= server minimum {minimum}")


def provider_checks(cfg: Config, *, only: str | None = None, check_auth: bool = False) -> list[dict[str, str]]:
    """Doctor lines for providers. Runs only ``--version`` and (with ``check_auth``) official auth status
    commands; never a prompt or a job."""
    checks: list[dict[str, str]] = []
    for s in provider_statuses(cfg, only=only, check_auth=True if check_auth else None, fresh_auth=check_auth):
        name = f"provider {s.provider}"
        if not s.enabled:
            checks.append(_check(name, "info", "disabled"))
            continue
        label = s.version or s.detail or "unknown version"
        auth = {
            "authenticated": "authenticated",
            "unauthenticated": "NOT authenticated",
            "unknown": "authentication unknown",
        }[s.auth_status]
        if s.auth_detail and s.auth_status == "unknown" and check_auth:
            auth += f" ({s.auth_detail})"
        extra = "" if s.verified else " (UNVERIFIED adapter)"
        status = "ok" if s.available else "fail"
        if s.available and s.auth_status == "unauthenticated":
            status = "warn"
        checks.append(_check(name, status, f"{label}; {auth}{extra}"))
        caps = s.capabilities
        if caps:
            checks.append(
                _check(
                    f"{name} capabilities",
                    "info",
                    f"execution available: {'yes' if caps.get('execution_available') else 'no'}; "
                    f"cost: {caps.get('cost_enforcement')}; usage: {caps.get('usage_reporting')}"
                    f"{' (live)' if caps.get('live_usage') else ''}; cancellation: {caps.get('cancellation')}; "
                    f"isolation: {caps.get('resource_isolation')}",
                )
            )
        if s.provider == "opencode" and s.enabled:
            checks += _opencode_checks(cfg, s)
        if s.provider == "claude_code" and s.available:
            found = version_tuple(s.version)
            if found is not None and found < MAX_BUDGET_MIN_VERSION:
                checks.append(_check(f"{name} budget cap", "warn", "this version predates --max-budget-usd; upgrade"))
    if only and not checks:
        checks.append(_check(f"provider {only}", "info", "not configured on this host"))
    return checks


def _opencode_checks(cfg: Config, s: Any) -> list[dict[str, str]]:
    """OpenCode status lines: installed, version, compatible, controls enforceable, auth readiness."""
    caps = s.capabilities or {}
    name = "provider opencode"
    if not caps.get("installed"):
        detail = "the opencode program was not found (PATH or providers.opencode.binary)"
        return [_check(f"{name} installed", "fail", detail)]
    compatible = bool(caps.get("compatible"))
    checks = [
        _check(
            f"{name} compatible",
            "ok" if compatible else "fail",
            f"{s.detail or 'unknown'} (runtime {caps.get('runtime_flavor')})",
        ),
        _check(
            f"{name} controls",
            "ok" if caps.get("lockdown") == "full" else "warn" if caps.get("lockdown") == "reduced" else "fail",
            f"lockdown {caps.get('lockdown')}; enforced by the Orchestrator: budget (cost/token limits from "
            f"step estimates), timeout, process-group cancellation, per-job HOME/config; not provided by OpenCode: "
            f"{', '.join(caps.get('unsupported_controls') or []) or 'none'}",
        ),
    ]
    auth = s.auth_status
    readiness = {"authenticated": "ok", "unauthenticated": "NOT ready"}.get(auth, "unverified")
    checks.append(
        _check(
            f"{name} auth readiness",
            "ok" if auth == "authenticated" else "warn" if auth == "unauthenticated" else "info",
            f"{readiness} ({s.auth_detail or 'run doctor --check-auth'})",
        )
    )
    if cfg.cancel_grace_seconds < 12:
        checks.append(
            _check(
                f"{name} cancellation",
                "warn",
                "execution.cancel_grace_seconds is below 12 s; OpenCode 2.x needs up to 10 s to tear down a run",
            )
        )
    return checks


def _cmd_output(argv: list[str]) -> str:
    import subprocess

    out = subprocess.run(argv, capture_output=True, text=True, timeout=10, check=False)
    return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr).strip() else ""


def _systemd_check() -> dict[str, str]:
    if not Path("/run/systemd/system").exists():
        hint = " (WSL: set systemd=true under [boot] in /etc/wsl.conf)" if is_wsl() else ""
        return _check(
            "systemd", "info", "systemd is not running; run in the foreground or use another supervisor" + hint
        )
    try:
        state = _cmd_output(["systemctl", "--user", "is-enabled", "pml-orchestrator.service"])
    except OSError:
        state = "unknown"
    return _check("systemd", "ok" if state == "enabled" else "info", f"user unit: {state or 'not installed'}")


def _print_checks(args: argparse.Namespace, checks: list[dict[str, str]]) -> None:
    text = "\n".join(f"[{c['status'].upper():4}] {c['check']}: {c['detail']}" for c in checks)
    _out(args, checks, text)


def cmd_validate(args: argparse.Namespace) -> int:
    cfg = _config(args)
    warnings = config_file_warnings(cfg.source or "")
    if effective_uid() == 0 and cfg.execution_enabled:
        warnings.append("running as root: execution will be refused")
    _out(
        args,
        {"valid": True, "warnings": warnings, "mode": cfg.operation_mode},
        "\n".join(["configuration is valid", f"mode: {describe_mode(cfg)}", *[f"warning: {w}" for w in warnings]]),
    )
    return 0


def cmd_providers(args: argparse.Namespace) -> int:
    cfg = _config(args)
    if getattr(args, "models", False):
        adapter = OpenCodeAdapter(cfg.provider("opencode"))
        if not adapter.config.enabled or not adapter.binary_path():
            raise CliError("OpenCode is not enabled or not installed on this host")
        models, detail = adapter.list_models(allow_private_server=args.allow_private_server)
        allowed = set(adapter.config.allowed_models)
        rows = [{"model": m, "allowed": m in allowed} for m in models or []]
        text = "\n".join([detail, *[f"{r['model']}{'  (allowed)' if r['allowed'] else ''}" for r in rows]])
        _out(args, {"detail": detail, "models": rows}, text)
        return 0 if models is not None else 1
    statuses = provider_statuses(cfg, check_auth=True if args.check_auth else None, fresh_auth=args.check_auth)
    rows = [
        {"provider": s.provider, "detail": s.detail, "auth_detail": s.auth_detail, **s.capabilities} for s in statuses
    ]
    lines = []
    for r in rows:
        lines.append(
            f"{r['provider']}: {'enabled' if r.get('enabled') else 'disabled'}, "
            f"{'installed' if r.get('installed') else 'not installed'}"
            f"{', ' + r['version'] if r.get('version') else ''}, auth {r.get('auth_status')}, "
            f"execution {'available' if r.get('execution_available') else 'unavailable'}, "
            f"cost {r.get('cost_enforcement')}, usage {r.get('usage_reporting')}"
            f"{'' if r.get('verified', True) else ' (UNVERIFIED)'}"
        )
    _out(args, rows, "\n".join(lines))
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    cfg = _config(args)
    owned: set[str] = set()
    if Path(cfg.state_dir).is_dir():
        state = StateStore(cfg.state_dir)
        try:
            owned = {w["path"] for w in state.list_worktrees(include_removed=True)}
        finally:
            state.close()
    plan = migration_plan(cfg, owned)
    lines = [
        "migration report (read-only: nothing was stopped, attached to, moved or modified)",
        f"current mode: {plan['operation_mode']}; recommended: {plan['recommended_mode']}",
        "tmux sessions: " + (", ".join(plan["tmux_sessions"]) or "none"),
        "agent processes: "
        + (", ".join(f"{p['command']} (pid {p['pid']})" for p in plan["agent_processes"]) or "none"),
        "other orchestrator processes: "
        + (", ".join(f"{p['script']} (pid {p['pid']})" for p in plan["other_orchestrators"]) or "none"),
        "worktrees not created by pml-orchestrator: "
        + (", ".join(f"{w['path']} [{w['branch']}]" for w in plan["manual_worktrees"]) or "none"),
        "next steps:",
        *[f"  {i}. {step}" for i, step in enumerate(plan["steps"], 1)],
    ]
    _out(args, plan, "\n".join(lines))
    return 0


def cmd_agents(args: argparse.Namespace) -> int:
    cfg = _config(args)
    agents = [
        {
            "agent_profile_id": a.agent_profile_id,
            "enabled": a.enabled,
            "custom_adapter": a.custom_adapter,
            "description": a.description,
        }
        for a in cfg.agents.values()
    ]
    providers = [
        {
            "provider": s.provider,
            "enabled": s.enabled,
            "available": s.available,
            "version": s.version,
            "verified": s.verified,
        }
        for s in provider_statuses(cfg)
    ]
    lines = [f"mode: {describe_mode(cfg)}", "registered agents:"]
    lines += [f"  {a['agent_profile_id']} enabled={a['enabled']} {a['description']}" for a in agents] or ["  (none)"]
    lines += ["providers:"] + [
        f"  {p['provider']}: {'enabled' if p['enabled'] else 'disabled'}, "
        f"{'available' if p['available'] else 'unavailable'}"
        f"{', ' + p['version'] if p['version'] else ''}{'' if p['verified'] else ' (unverified)'}"
        for p in providers
    ]
    _out(args, {"agents": agents, "providers": providers}, "\n".join(lines))
    return 0


def cmd_jobs(args: argparse.Namespace) -> int:
    cfg = _config(args)
    state = StateStore(cfg.state_dir)
    try:
        jobs = state.list_jobs(limit=args.limit)
    finally:
        state.close()
    rows = [
        {
            "job_id": j.job_id,
            "attempt": j.attempt,
            "status": j.status,
            "outcome": j.outcome,
            "provider": j.provider,
            "branch": j.branch,
            "side_effects_possible": j.side_effects_possible,
            "note": j.note,
        }
        for j in jobs
    ]
    text = "\n".join(
        f"{r['job_id']} #{r['attempt']} {r['status']:<10} {r['outcome'] or '-':<11} {r['provider'] or '-'}"
        for r in rows
    )
    _out(args, rows, text or "no local jobs")
    return 0


def _tail(path: Path, lines: int) -> list[str]:
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 256 * 1024))
        data = fh.read().decode("utf-8", errors="replace").splitlines()
    return data[-lines:]


def cmd_logs(args: argparse.Namespace) -> int:
    cfg = _config(args)
    if args.job_id:
        if not args.job_id.startswith("job_") or "/" in args.job_id:
            raise CliError("invalid job id")
        candidates = sorted((Path(cfg.log_dir) / "jobs").glob(f"{args.job_id}-*.log"))
        if not candidates:
            raise CliError("no local log for that job")
        path = candidates[-1]
    else:
        path = Path(cfg.log_dir) / "orchestrator.log"
        if not path.exists():
            raise CliError("no service log yet")
    for line in _tail(path, args.lines):
        print(redact_text(line))
    if args.follow:
        with open(path, encoding="utf-8", errors="replace") as fh:
            fh.seek(0, os.SEEK_END)
            try:
                while True:
                    line = fh.readline()
                    if line:
                        print(redact_text(line.rstrip("\n")), flush=True)
                    else:
                        time.sleep(0.5)
            except KeyboardInterrupt:
                return 0
    return 0


def dry_run_plan(cfg: Config, job: dict[str, Any], state: StateStore) -> dict[str, Any]:
    """Everything that would happen for ``job`` — nothing is executed and no git state is changed."""
    report: dict[str, Any] = {"job_id": job.get("job_id"), "would_execute": True, "refusals": [], "notes": []}
    try:
        report["limits"] = validate_assignment(job, cfg)
    except JobRejected as exc:
        report["refusals"].append(str(exc))
    if effective_uid() == 0:
        report["refusals"].append("running as root: execution would be refused")
    worktree_path = "<worktree>"
    try:
        plan = WorktreeManager(cfg, state).plan(job)
        report["worktree"] = plan.describe()
        worktree_path = plan.worktree_path
    except (SafetyError, GitError) as exc:
        report["refusals"].append(f"worktree: {exc}")
    prompt_path = os.path.join(cfg.state_dir, "prompts", "prompt-XXXXXXXX.txt")
    env = build_env(job.get("env_allowlist"), cfg.env_allowlist)
    report["environment_names"] = sorted(env)
    try:
        adapter = adapter_for_job(cfg, str(job.get("provider")), job.get("agent_profile_id"))
        with tempfile.TemporaryDirectory(prefix="pml-dry-run-") as tmp:
            # Adapters with their own environment (OpenCode) write it into a throw-away job directory here.
            job_dir = os.path.join(tmp, "job") if isinstance(adapter, OpenCodeAdapter) else None
            limits = report.get("limits") or {}
            ctx = CommandContext(
                worktree_path,
                prompt_path,
                max_cost_usd=limits.get("max_cost_usd"),
                job_dir=job_dir if os.path.isdir(worktree_path) else None,
                base_env=env,
            )
            spec = adapter.build_command(str(job.get("command_template")), job.get("parameters") or {}, ctx)
            if spec.env is not None and ctx.job_dir:
                report["environment_names"] = sorted(spec.env)
                config_file = Path(spec.env["OPENCODE_CONFIG_DIR"]) / "opencode.json"
                report["generated_config"] = json.loads(config_file.read_text(encoding="utf-8"))
        report["argv"] = spec.argv
        report["prompt_delivery"] = "stdin" if spec.prompt_via == "stdin" else f"file {prompt_path} (mode 0600)"
        if spec.notices:
            report["notes"] += spec.notices
    except SafetyError as exc:
        report["refusals"].append(f"command: {exc}")
    report["cwd"] = worktree_path
    report["prompt_characters"] = len(job.get("prompt") or "")
    report["would_execute"] = not report["refusals"]
    return report


def cmd_dry_run(args: argparse.Namespace) -> int:
    cfg = _config(args)
    try:
        job = json.loads(Path(args.job_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CliError(f"cannot read job JSON: {exc}") from None
    if not isinstance(job, dict):
        raise CliError("job JSON must be an object (a JobAssignment)")
    state = StateStore(cfg.state_dir)
    try:
        report = dry_run_plan(cfg, job, state)
    finally:
        state.close()
    lines = [f"dry run for {report['job_id']} — nothing was executed"]
    if report.get("argv"):
        lines.append("argv: " + json.dumps(report["argv"]))
        lines.append(f"prompt: {report.get('prompt_delivery')} ({report['prompt_characters']} characters)")
    lines.append(f"cwd: {report['cwd']}")
    lines.append("environment variables: " + ", ".join(report["environment_names"]))
    if report.get("worktree"):
        lines.append("worktree plan:")
        lines += [f"  {c}" for c in report["worktree"]["git_commands"]]
    if report.get("limits"):
        lines.append(f"limits: {report['limits']}")
    lines += [f"note: {n}" for n in report["notes"]]
    if report.get("generated_config"):
        lines.append("generated OpenCode configuration: " + json.dumps(report["generated_config"]))
    lines += [f"REFUSED: {r}" for r in report["refusals"]]
    lines.append("result: " + ("would execute" if report["would_execute"] else "would be refused"))
    _out(args, report, "\n".join(lines))
    return 0 if report["would_execute"] else 1


def cmd_recover(args: argparse.Namespace) -> int:
    cfg = _config(args)
    state = StateStore(cfg.state_dir)
    try:
        items = [
            {
                "job_id": rec.job_id,
                "attempt": rec.attempt,
                "local_status": rec.status,
                "process_alive": alive,
                "side_effects_possible": rec.side_effects_possible or rec.status in ("running", "finishing"),
            }
            for rec, alive in uncertain_jobs(state)
        ]
        pending = [
            {"job_id": r.job_id, "attempt": r.attempt, "outcome": r.outcome} for r in state.pending_completions()
        ]
        result: dict[str, Any] = {"uncertain_jobs": items, "pending_completions": pending}
        if args.report:
            if _running_pid(cfg):
                raise CliError("the service is running and recovers jobs itself; stop it first to report manually")
            cred = load_credential(cfg.data_dir)
            result["reported"] = recover_interrupted(state, _client(cfg, cred))
    finally:
        state.close()
    lines = ["jobs in an uncertain local state (never restarted automatically):"]
    lines += [
        f"  {i['job_id']} #{i['attempt']} {i['local_status']} process_alive={i['process_alive']} "
        f"side_effects_possible={i['side_effects_possible']}"
        for i in items
    ] or ["  (none)"]
    lines += [f"pending completion report: {p['job_id']} #{p['attempt']} {p['outcome']}" for p in pending]
    if "reported" in result:
        lines += [f"reported: {r['job_id']} #{r['attempt']} → {r['action']}" for r in result["reported"]]
    elif items:
        lines.append("run 'pml-orchestrator recover --report' (service stopped) to report them as interrupted")
    _out(args, result, "\n".join(lines))
    return 0


def cmd_worktrees(args: argparse.Namespace) -> int:
    cfg = _config(args)
    state = StateStore(cfg.state_dir)
    try:
        wm = WorktreeManager(cfg, state)
        if args.action == "cleanup":
            if not args.path:
                raise CliError("cleanup needs the worktree path")
            res = wm.cleanup(args.path, confirm_unmerged=args.confirm_unmerged, dry_run=args.dry_run)
            data = {"removed": res.removed, "actions": res.actions, "refused": res.refused, "dry_run": args.dry_run}
            text = (res.refused and f"refused: {res.refused}") or "\n".join(
                [("would run: " if args.dry_run else "ran: ") + a for a in res.actions]
            )
            _out(args, data, text)
            return 1 if res.refused else 0
        owned = state.list_worktrees()
        _out(
            args,
            owned,
            "\n".join(f"{w['path']} ({w['repository_ref']}, {w['branch']}, job {w['job_id']})" for w in owned)
            or "none",
        )
        return 0
    finally:
        state.close()


# ---------------------------------------------------------------- parser


class _RefuseTokenArg(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, *_: Any, **__: Any) -> None:
        parser.exit(
            2,
            "error: refusing a token on the command line (visible in process lists and shell history).\n"
            "       Use --token-file PATH (mode 0600) or --token-stdin.\n",
        )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pml-orchestrator", description="Pjs Midnight Labs Orchestrator")
    p.add_argument("--version", action="version", version=f"pml-orchestrator {__version__}")
    p.add_argument("--config", help="configuration file (default: $XDG_CONFIG_HOME/pml-orchestrator/config.toml)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init", help="create the configuration and local directories")
    s.add_argument("--api-url", default="https://api.example.invalid", help="Orchestrator API base URL")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("register", help="enroll this host with a one-time enrollment token")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--token-file", help="file containing the enrollment token (mode 0600)")
    g.add_argument("--token-stdin", action="store_true", help="read the enrollment token from stdin")
    s.add_argument("--token", nargs="?", action=_RefuseTokenArg, help=argparse.SUPPRESS)
    s.add_argument("--replace", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_register)

    s = sub.add_parser("unregister", help="deregister this host and delete the local credential")
    s.add_argument("--yes", action="store_true")
    s.set_defaults(func=cmd_unregister)

    s = sub.add_parser("start", help="run the service in the foreground")
    s.add_argument("--once", action="store_true", help="run one poll cycle (and wait for claimed jobs), then exit")
    s.add_argument("--quiet", action="store_true", help="log to the log file only")
    s.set_defaults(func=cmd_start)

    s = sub.add_parser("stop", help="stop a running service (SIGTERM via the pid file)")
    s.add_argument("--timeout", type=float, default=60)
    s.set_defaults(func=cmd_stop)

    sub.add_parser("status", help="local status").set_defaults(func=cmd_status)
    s = sub.add_parser(
        "doctor",
        help="check configuration, credential, API, server version, providers, git, systemd (never runs a job)",
    )
    s.add_argument("--provider", choices=PROVIDER_NAMES, help="check only this provider (plus configuration/API)")
    s.add_argument(
        "--check-auth",
        action="store_true",
        help="also run the providers' official auth status commands (Claude Code, Codex); never a prompt",
    )
    s.set_defaults(func=cmd_doctor)
    sub.add_parser("validate", help="validate the configuration").set_defaults(func=cmd_validate)
    s = sub.add_parser("config", help="configuration commands")
    config_sub = s.add_subparsers(dest="config_command", required=True)
    config_sub.add_parser("validate", help="validate the configuration (same as 'validate')").set_defaults(
        func=cmd_validate
    )
    s = sub.add_parser("providers", help="provider capabilities (installed, version, auth, cost/usage support)")
    s.add_argument("--check-auth", action="store_true", help="run the official auth status commands")
    s.add_argument(
        "--models", action="store_true", help="list OpenCode models from its bundled catalog (never refreshed)"
    )
    s.add_argument(
        "--allow-private-server",
        action="store_true",
        help="OpenCode 2.x only: allow a private (--standalone) server for --models; it is stopped afterwards",
    )
    s.set_defaults(func=cmd_providers)
    sub.add_parser("agents", help="list locally registered agents and providers").set_defaults(func=cmd_agents)
    sub.add_parser(
        "migrate", help="read-only report of existing agents, orchestrators and worktrees, with a migration path"
    ).set_defaults(func=cmd_migrate)

    s = sub.add_parser("jobs", help="list local jobs")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(func=cmd_jobs)

    s = sub.add_parser("logs", help="show the service log or a job log")
    s.add_argument("job_id", nargs="?")
    s.add_argument("--lines", type=int, default=100)
    s.add_argument("--follow", "-f", action="store_true")
    s.set_defaults(func=cmd_logs)

    s = sub.add_parser("dry-run", help="show exactly what a job would run, without executing it")
    s.add_argument("job_file", help="JobAssignment JSON file")
    s.set_defaults(func=cmd_dry_run)

    sub.add_parser("rotate-credentials", help="rotate the host credential").set_defaults(func=cmd_rotate)

    s = sub.add_parser("recover", help="list jobs interrupted by a restart (never restarts them)")
    s.add_argument("--report", action="store_true", help="report them to the server as interrupted")
    s.set_defaults(func=cmd_recover)

    s = sub.add_parser("worktrees", help="list or clean up Orchestrator-created worktrees")
    s.add_argument("action", choices=("list", "cleanup"), nargs="?", default="list")
    s.add_argument("path", nargs="?")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--confirm-unmerged", action="store_true")
    s.set_defaults(func=cmd_worktrees)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ConfigError as exc:
        print("configuration error:", file=sys.stderr)
        for e in exc.errors:
            print(f"  - {e}", file=sys.stderr)
        return 2
    except (CliError, CredentialError, SafetyError, GitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except ApiError as exc:
        print(f"error: API request failed: {exc.status} {exc.code}: {redact_text(exc.message)}", file=sys.stderr)
        return 1


__all__ = ["build_parser", "dry_run_plan", "main"]
