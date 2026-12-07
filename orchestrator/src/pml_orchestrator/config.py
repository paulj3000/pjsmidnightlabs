"""Local Orchestrator configuration (TOML, read with ``tomllib``).

The local configuration is the final authority on this machine: the website can never enable execution,
choose a filesystem path, add a repository, or define a command. Everything that touches the filesystem or
starts a process is declared here and validated strictly (unknown keys are errors).
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pml_orchestrator.safety import (
    AGENT_PROFILE_ID_RE,
    BRANCH_RE,
    ENV_DENYLIST,
    ENV_NAME_RE,
    MODEL_RE,
    OPERATION_MODES,
    TOOL_RE,
    SafetyError,
    check_argv_safe,
)

APP = "pml-orchestrator"
CUSTOM_PLACEHOLDERS = frozenset({"prompt_file", "worktree", "model"})
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_BINARY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class ConfigError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


# ---------------------------------------------------------------- default locations


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var, "")
    return Path(value) if value and os.path.isabs(value) else Path.home() / fallback


def default_config_path() -> Path:
    override = os.environ.get("PML_ORCHESTRATOR_CONFIG", "")
    if override:
        return Path(override)
    return _xdg("XDG_CONFIG_HOME", ".config") / APP / "config.toml"


def default_data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / APP


def default_state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / APP


# ---------------------------------------------------------------- model


@dataclass
class RepositoryConfig:
    ref: str
    path: str
    worktree_root: str
    allowed_remotes: list[str]
    base_branches: list[str]
    remote_name: str = "origin"
    fetch: bool = True
    repository: str | None = None  # "owner/repo" this checkout is for (checked against jobs)


@dataclass
class ProviderConfig:
    name: str
    enabled: bool = False
    binary: str | None = None
    allowed_models: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)  # claude_code only
    permission_mode: str = "default"  # claude_code only: "default" (flag omitted) or "acceptEdits"
    max_turns_limit: int = 50
    allowed_sandboxes: list[str] = field(default_factory=lambda: ["workspace-write"])  # codex only
    acknowledged_unverified: bool = False  # copilot_cli only
    argv: list[str] = field(default_factory=list)  # copilot_cli only (explicit local template)
    prompt_via: str = "stdin"
    write_commit: bool = False  # simulated only
    slow_seconds: float = 30.0  # simulated only
    # Run the provider's official auth status command for heartbeats (cached for an hour). Off by default:
    # authentication is then reported as "unknown". ``pml-orchestrator doctor --check-auth`` checks on demand.
    check_auth: bool = False  # claude_code, codex
    pass_budget_limit: bool = True  # claude_code only: pass a job's max_cost_usd as --max-budget-usd
    # ---- opencode only (docs/orchestrator/opencode.md). Everything defaults to the most restrictive value.
    allowed_agents: list[str] = field(default_factory=lambda: ["build"])
    allowed_shell_commands: list[str] = field(default_factory=list)  # command patterns a job may allow
    allow_web_fetch: bool = False
    allow_web_search: bool = False
    allow_v1: bool = False  # legacy OpenCode 1.x (reduced controls: no hard-deny policies)
    min_version: str = "2.2.6"  # OpenCode 2.x lower bound (policies incl. websearch.use need >= 2.2.6)
    max_version: str = "3.0.0"  # exclusive upper bound
    credential_env: dict[str, list[str]] = field(default_factory=dict)  # OpenCode provider id -> variable names
    ollama_base_url: str | None = None
    trust_managed_config: bool = False  # run even though /etc/opencode (machine-wide, highest layer) exists
    on_unsupported_control: str = "refuse"  # "refuse" | "warn" when a requested control cannot be enforced


@dataclass
class CustomAdapterConfig:
    name: str
    argv: list[str]
    prompt_via: str = "file"
    allowed_models: list[str] = field(default_factory=list)
    description: str = ""


@dataclass
class AgentConfig:
    agent_profile_id: str
    enabled: bool = True
    custom_adapter: str | None = None
    description: str = ""


@dataclass
class MonitoringConfig:
    forward_status: bool = False
    report_url: str | None = None
    api_key_file: str | None = None
    agent_prefix: str = "host"


# ---- runtime safety: watchdog and resource limits (sections [watchdog] and [resources]) ----
# Provider settings live in [providers.*]; these two sections only bound how long and how big a managed job may
# get on this machine. Values here can only make the website's limits stricter, never looser.

RESOURCE_LIMIT_NAMES = (
    "max_concurrent_jobs",
    "cpu",
    "memory",
    "process_count",
    "min_disk_free",
    "max_duration",
    "max_log_bytes",
    "max_artifact_bytes",
)
ISOLATION_MODES = ("auto", "systemd_scope", "rlimit", "none")
DEFAULT_MAX_OFFLINE_SECONDS = 300
MAX_OFFLINE_SECONDS_LIMIT = 3600


@dataclass
class WatchdogConfig:
    # Without a successful lease renewal for this long the host considers itself disconnected (warning only).
    connectivity_timeout_seconds: float = 60.0
    # Local cap on limits.max_offline_seconds: a managed job is stopped once it ran this long without a
    # successful lease renewal. The assignment's value applies when it is lower; local config can only lower it.
    max_offline_seconds: float = float(DEFAULT_MAX_OFFLINE_SECONDS)
    check_interval_seconds: float = 1.0


@dataclass
class ResourceConfig:
    isolation: str = "auto"  # auto | systemd_scope | rlimit | none
    memory_max_mb: int = 0  # 0 = not configured
    cpu_quota_percent: int = 0  # systemd scope CPUQuota (100 = one CPU); 0 = not configured
    cpu_time_seconds: int = 0  # RLIMIT_CPU per process; 0 = not configured
    max_processes: int = 0  # TasksMax (scope) or RLIMIT_NPROC (per user!); 0 = not configured
    min_free_disk_mb: int = 256  # no job starts (and a running job stops) below this; 0 = not configured
    max_log_bytes: int = 20 * 1024 * 1024  # local per-job log file; 0 = not configured
    max_artifact_bytes: int = 0  # largest single file an agent may write (RLIMIT_FSIZE); 0 = not configured
    required: list[str] = field(default_factory=list)  # limits that must be enforced, else execution is refused


@dataclass
class Config:
    api_url: str
    operation_mode: str = "monitoring"
    display_name: str | None = None
    hostname: str | None = None
    tags: list[str] = field(default_factory=list)
    execution_enabled: bool = False
    max_concurrent: int = 1
    poll_interval_seconds: float = 15.0
    heartbeat_interval_seconds: float = 60.0
    cancel_grace_seconds: float = 15.0
    max_duration_seconds: int = 7200
    max_output_bytes: int = 5 * 1024 * 1024
    env_allowlist: list[str] = field(default_factory=list)
    allowed_roots: list[str] = field(default_factory=list)
    repositories: dict[str, RepositoryConfig] = field(default_factory=dict)
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    custom_adapters: dict[str, CustomAdapterConfig] = field(default_factory=dict)
    agents: dict[str, AgentConfig] = field(default_factory=dict)
    monitoring: MonitoringConfig = field(default_factory=MonitoringConfig)
    watchdog: WatchdogConfig = field(default_factory=WatchdogConfig)
    resources: ResourceConfig = field(default_factory=ResourceConfig)
    state_dir: str = ""
    data_dir: str = ""
    log_dir: str = ""
    log_max_bytes: int = 10 * 1024 * 1024
    log_backup_count: int = 5
    log_level: str = "INFO"
    source: str | None = None

    def provider(self, name: str) -> ProviderConfig:
        return self.providers.get(name) or ProviderConfig(name=name)

    @property
    def claims_allowed_by_mode(self) -> bool:
        if self.operation_mode == "monitoring":
            return False
        if self.operation_mode == "hybrid":
            return any(a.enabled for a in self.agents.values())
        return True


# ---------------------------------------------------------------- validation helpers


class _V:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def table(self, data: Any, where: str, allowed: set[str]) -> dict[str, Any]:
        if data is None:
            return {}
        if not isinstance(data, dict):
            self.err(f"{where}: must be a table")
            return {}
        for key in sorted(set(data) - allowed):
            self.err(f"{where}: unknown key '{key}'")
        return data

    def boolean(self, d: dict, key: str, where: str, default: bool) -> bool:
        v = d.get(key, default)
        if not isinstance(v, bool):
            self.err(f"{where}.{key}: must be true or false")
            return default
        return v

    def number(self, d: dict, key: str, where: str, default: float, lo: float, hi: float, integer=False) -> Any:
        v = d.get(key, default)
        if isinstance(v, bool) or not isinstance(v, int | float) or (integer and not isinstance(v, int)):
            self.err(f"{where}.{key}: must be a{'n integer' if integer else ' number'}")
            return default
        if not lo <= v <= hi:
            self.err(f"{where}.{key}: must be between {lo:g} and {hi:g}")
            return default
        return v

    def string(self, d: dict, key: str, where: str, default: str | None = None, pattern=None) -> str | None:
        v = d.get(key, default)
        if v is None:
            return None
        if not isinstance(v, str) or "\x00" in v or len(v) > 1000:
            self.err(f"{where}.{key}: must be a string")
            return default
        if pattern is not None and not pattern.match(v):
            self.err(f"{where}.{key}: invalid value")
            return default
        return v

    def str_list(self, d: dict, key: str, where: str, pattern=None, max_items: int = 200) -> list[str]:
        v = d.get(key, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or len(v) > max_items:
            self.err(f"{where}.{key}: must be a list of strings")
            return []
        if pattern is not None:
            for x in v:
                if not pattern.match(x):
                    self.err(f"{where}.{key}: invalid entry")
                    return []
        return list(v)

    def abs_path(self, value: Any, where: str) -> str | None:
        """Absolute, normalised, traversal-free path (``..``, ``.``, ``~`` and empty segments rejected)."""
        if not isinstance(value, str) or not value or "\x00" in value:
            self.err(f"{where}: must be an absolute path")
            return None
        if not value.startswith("/"):
            self.err(f"{where}: must be an absolute path (relative paths are not allowed)")
            return None
        trimmed = value.rstrip("/") or "/"
        parts = trimmed.split("/")[1:]
        if any(p in ("..", ".", "") for p in parts) and trimmed != "/":
            self.err(f"{where}: path traversal or non-normalised path is not allowed")
            return None
        if "~" in value:
            self.err(f"{where}: '~' is not expanded; use an absolute path")
            return None
        if trimmed == "/":
            self.err(f"{where}: the filesystem root is not allowed")
            return None
        return trimmed


def is_within(path: str, roots: list[str]) -> bool:
    for root in roots:
        try:
            if os.path.commonpath([path, root]) == root:
                return True
        except ValueError:
            continue
    return False


def is_within_real(path: str, roots: list[str]) -> bool:
    """Like ``is_within`` but resolving symlinks of both sides (for paths that exist)."""
    real = os.path.realpath(path)
    return is_within(real, [os.path.realpath(r) for r in roots])


def _check_api_url(v: _V, url: Any) -> str:
    if not isinstance(url, str) or not url:
        v.err("api_url: required")
        return ""
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.hostname:
        pass
    elif parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS:
        pass  # local development / tests only
    else:
        v.err("api_url: must be an https:// URL (http is allowed only for localhost)")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        v.err("api_url: must not contain credentials, a query or a fragment")
    return url.rstrip("/")


def _check_template_argv(v: _V, argv: Any, where: str) -> list[str]:
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv) or len(argv) > 64:
        v.err(f"{where}.argv: must be a non-empty list of strings")
        return []
    if not argv[0].startswith("/"):
        v.err(f"{where}.argv: the first element must be an absolute path to the program")
    for arg in argv:
        for name in _PLACEHOLDER_RE.findall(arg):
            if name not in CUSTOM_PLACEHOLDERS:
                v.err(f"{where}.argv: unknown placeholder '{{{name}}}' (allowed: prompt_file, worktree, model)")
        if "{" in _PLACEHOLDER_RE.sub("", arg) or "}" in _PLACEHOLDER_RE.sub("", arg):
            v.err(f"{where}.argv: unbalanced braces")
    if "{" in argv[0]:
        v.err(f"{where}.argv: the program path cannot contain placeholders")
    try:
        check_argv_safe(argv)
    except SafetyError as exc:
        v.err(f"{where}.argv: {exc}")
    return list(argv)


# ---------------------------------------------------------------- parsing

_TOP = {
    "api_url",
    "operation_mode",
    "display_name",
    "hostname",
    "tags",
    "execution",
    "repositories",
    "providers",
    "custom_adapters",
    "agents",
    "monitoring",
    "logging",
    "state",
    "watchdog",
    "resources",
}
_WATCHDOG = {"connectivity_timeout_seconds", "max_offline_seconds", "check_interval_seconds"}
_RESOURCES = {
    "isolation",
    "memory_max_mb",
    "cpu_quota_percent",
    "cpu_time_seconds",
    "max_processes",
    "min_free_disk_mb",
    "max_log_bytes",
    "max_artifact_bytes",
    "required",
}
_EXECUTION = {
    "enabled",
    "max_concurrent",
    "poll_interval_seconds",
    "heartbeat_interval_seconds",
    "cancel_grace_seconds",
    "max_duration_seconds",
    "max_output_bytes",
    "env_allowlist",
    "allowed_roots",
}
_REPO = {"path", "worktree_root", "allowed_remotes", "base_branches", "remote_name", "fetch", "repository"}
_PROVIDER_KEYS = {
    "claude_code": {
        "enabled",
        "binary",
        "allowed_models",
        "allowed_tools",
        "permission_mode",
        "max_turns_limit",
        "check_auth",
        "pass_budget_limit",
    },
    "codex": {"enabled", "binary", "allowed_models", "allowed_sandboxes", "max_turns_limit", "check_auth"},
    "copilot_cli": {"enabled", "acknowledged_unverified", "argv", "prompt_via", "allowed_models"},
    "opencode": {
        "enabled",
        "binary",
        "allowed_models",
        "allowed_agents",
        "allowed_shell_commands",
        "allow_web_fetch",
        "allow_web_search",
        "allow_v1",
        "min_version",
        "max_version",
        "credential_env",
        "ollama_base_url",
        "trust_managed_config",
        "on_unsupported_control",
        "check_auth",
    },
    "simulated": {"enabled", "write_commit", "slow_seconds"},
}
# OpenCode built-in primary agents a job may select. Repository-defined agents are never loaded (project
# configuration is disabled), so only these names exist inside a managed job.
OPENCODE_AGENTS = ("build", "plan")
OPENCODE_MIN_V2 = (2, 2, 6)
OPENCODE_SHELL_PATTERN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/=@*+,-]{0,199}$")
OPENCODE_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_SEMVER_RE = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")


def semver(value: str) -> tuple[int, int, int] | None:
    m = _SEMVER_RE.match(value) if isinstance(value, str) else None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _check_opencode(v: _V, p: dict[str, Any], pc: ProviderConfig, where: str) -> None:
    pc.allowed_agents = v.str_list(p, "allowed_agents", where) if "allowed_agents" in p else ["build"]
    for agent in pc.allowed_agents:
        if agent not in OPENCODE_AGENTS:
            v.err(f"{where}.allowed_agents: only the built-in agents {', '.join(OPENCODE_AGENTS)} can be allowed")
    pc.allowed_shell_commands = v.str_list(p, "allowed_shell_commands", where, OPENCODE_SHELL_PATTERN_RE, 100)
    pc.allow_web_fetch = v.boolean(p, "allow_web_fetch", where, False)
    pc.allow_web_search = v.boolean(p, "allow_web_search", where, False)
    pc.allow_v1 = v.boolean(p, "allow_v1", where, False)
    pc.trust_managed_config = v.boolean(p, "trust_managed_config", where, False)
    for key, default in (("min_version", "2.2.6"), ("max_version", "3.0.0")):
        value = p.get(key, default)
        if semver(value) is None:
            v.err(f"{where}.{key}: must be a version such as {default}")
            value = default
        setattr(pc, key, value)
    low, high = semver(pc.min_version), semver(pc.max_version)
    if low is not None and low < OPENCODE_MIN_V2:
        v.err(f"{where}.min_version: OpenCode 2.x below 2.2.6 lacks the policies the lockdown needs")
    if low is not None and high is not None and high <= low:
        v.err(f"{where}.max_version: must be greater than min_version")
    mode = p.get("on_unsupported_control", "refuse")
    if mode not in ("refuse", "warn"):
        v.err(f"{where}.on_unsupported_control: must be 'refuse' or 'warn'")
    else:
        pc.on_unsupported_control = mode
    url = p.get("ollama_base_url")
    if url is not None:
        parsed = urlparse(url) if isinstance(url, str) else None
        if (
            parsed is None
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or not (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS))
        ):
            v.err(f"{where}.ollama_base_url: must be an https:// URL (http only for localhost), without credentials")
        else:
            pc.ollama_base_url = url.rstrip("/")
    creds = p.get("credential_env", {})
    if not isinstance(creds, dict):
        v.err(f"{where}.credential_env: must be a table of provider id -> list of variable names")
        creds = {}
    for provider_id in creds:
        if not OPENCODE_PROVIDER_ID_RE.match(provider_id) or provider_id == "opencode":
            v.err(f"{where}.credential_env: invalid provider id '{provider_id[:40]}'")
            continue
        clean = v.str_list(creds, provider_id, f"{where}.credential_env", ENV_NAME_RE, 10)
        for name in clean:
            if name in ENV_DENYLIST or name.startswith(("OPENCODE_", "OTEL_", "XDG_", "PML_")):
                v.err(f"{where}.credential_env.{provider_id}: '{name}' can never be forwarded")
        pc.credential_env[provider_id] = clean


# GitHub Copilot CLI options that approve tools, paths or URLs wholesale (or are their shorthand). Refused in a
# local copilot_cli argv template in addition to the generic permission-bypass list in safety.py.
COPILOT_FORBIDDEN_ARGS = ("--allow-all", "--yolo", "--allow-all-tools", "--allow-all-paths", "--allow-all-urls")


def parse_config(data: dict[str, Any], *, source: str | None = None) -> Config:
    v = _V()
    top = v.table(data, "config", _TOP)
    api_url = _check_api_url(v, top.get("api_url"))
    mode = top.get("operation_mode", "monitoring")
    if mode not in OPERATION_MODES:
        v.err(f"operation_mode: must be one of {', '.join(OPERATION_MODES)}")
        mode = "monitoring"
    cfg = Config(api_url=api_url, operation_mode=mode, source=source)
    cfg.display_name = v.string(top, "display_name", "config")
    cfg.hostname = v.string(top, "hostname", "config", pattern=re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$"))
    cfg.tags = v.str_list(top, "tags", "config", re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,39}$"), 20)

    ex = v.table(top.get("execution"), "execution", _EXECUTION)
    cfg.execution_enabled = v.boolean(ex, "enabled", "execution", False)
    cfg.max_concurrent = v.number(ex, "max_concurrent", "execution", 1, 1, 16, integer=True)
    cfg.poll_interval_seconds = v.number(ex, "poll_interval_seconds", "execution", 15, 1, 3600)
    cfg.heartbeat_interval_seconds = v.number(ex, "heartbeat_interval_seconds", "execution", 60, 5, 3600)
    cfg.cancel_grace_seconds = v.number(ex, "cancel_grace_seconds", "execution", 15, 0.1, 300)
    cfg.max_duration_seconds = v.number(ex, "max_duration_seconds", "execution", 7200, 1, 7 * 86400, integer=True)
    cfg.max_output_bytes = v.number(ex, "max_output_bytes", "execution", 5 * 1024 * 1024, 1024, 1 << 30, integer=True)
    cfg.env_allowlist = v.str_list(ex, "env_allowlist", "execution", ENV_NAME_RE)
    for name in cfg.env_allowlist:
        if name in ENV_DENYLIST:
            v.err(f"execution.env_allowlist: '{name}' is on the deny list and is never forwarded")
    roots = []
    raw_roots = ex.get("allowed_roots", [])
    if not isinstance(raw_roots, list):
        v.err("execution.allowed_roots: must be a list of absolute paths")
        raw_roots = []
    for i, r in enumerate(raw_roots):
        p = v.abs_path(r, f"execution.allowed_roots[{i}]")
        if p:
            roots.append(p)
    cfg.allowed_roots = roots

    repos = top.get("repositories") or {}
    if not isinstance(repos, dict):
        v.err("repositories: must be a table of named repositories")
        repos = {}
    for ref, raw in repos.items():
        where = f"repositories.{ref}"
        if not _NAME_RE.match(ref):
            v.err(f"{where}: invalid repository reference name")
            continue
        r = v.table(raw, where, _REPO)
        path = v.abs_path(r.get("path"), f"{where}.path")
        wt = v.abs_path(r.get("worktree_root"), f"{where}.worktree_root")
        if path and not is_within(path, roots):
            v.err(f"{where}.path: must be inside one of execution.allowed_roots")
        if wt and not is_within(wt, roots):
            v.err(f"{where}.worktree_root: must be inside one of execution.allowed_roots")
        if path and wt and is_within(wt, [path]):
            v.err(f"{where}.worktree_root: must not be inside the repository checkout")
        for label, p in (("path", path), ("worktree_root", wt)):
            if p and os.path.exists(p) and roots and not is_within_real(p, roots):
                v.err(f"{where}.{label}: resolves (through a symlink) outside execution.allowed_roots")
        remotes = v.str_list(r, "allowed_remotes", where)
        if not remotes:
            v.err(f"{where}.allowed_remotes: at least one allowed remote URL is required")
        bases = v.str_list(r, "base_branches", where, BRANCH_RE) or ["main"]
        repo_name = v.string(
            r, "repository", where, pattern=re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
        )
        cfg.repositories[ref] = RepositoryConfig(
            ref=ref,
            path=path or "",
            worktree_root=wt or "",
            allowed_remotes=remotes,
            base_branches=bases,
            remote_name=v.string(r, "remote_name", where, "origin", re.compile(r"^[A-Za-z0-9_.-]{1,64}$")) or "origin",
            fetch=v.boolean(r, "fetch", where, True),
            repository=repo_name,
        )

    provs = top.get("providers") or {}
    if not isinstance(provs, dict):
        v.err("providers: must be a table")
        provs = {}
    for name, raw in provs.items():
        if name not in _PROVIDER_KEYS:
            v.err(f"providers.{name}: unknown provider (custom adapters go in [custom_adapters.<name>])")
            continue
        where = f"providers.{name}"
        p = v.table(raw, where, _PROVIDER_KEYS[name])
        pc = ProviderConfig(name=name, enabled=v.boolean(p, "enabled", where, False))
        binary = p.get("binary")
        if binary is not None:
            if isinstance(binary, str) and binary.startswith("/"):
                pc.binary = v.abs_path(binary, f"{where}.binary")
            elif isinstance(binary, str) and _BINARY_NAME_RE.match(binary):
                pc.binary = binary
            else:
                v.err(f"{where}.binary: must be a program name or an absolute path")
        pc.allowed_models = v.str_list(p, "allowed_models", where, MODEL_RE)
        pc.allowed_tools = v.str_list(p, "allowed_tools", where, TOOL_RE)
        mode_value = p.get("permission_mode", "default")
        if mode_value not in ("default", "acceptEdits"):
            v.err(f"{where}.permission_mode: only 'default' (flag omitted) or 'acceptEdits' are allowed")
        else:
            pc.permission_mode = mode_value
        pc.max_turns_limit = v.number(p, "max_turns_limit", where, 50, 1, 500, integer=True)
        sandboxes = v.str_list(p, "allowed_sandboxes", where) if "allowed_sandboxes" in p else ["workspace-write"]
        if any(s not in ("read-only", "workspace-write") for s in sandboxes):
            v.err(f"{where}.allowed_sandboxes: only 'read-only' and 'workspace-write' are allowed")
            sandboxes = ["workspace-write"]
        pc.allowed_sandboxes = sandboxes
        pc.acknowledged_unverified = v.boolean(p, "acknowledged_unverified", where, False)
        if "argv" in p:
            pc.argv = _check_template_argv(v, p.get("argv"), where)
        pc.prompt_via = p.get("prompt_via", "stdin" if name != "copilot_cli" else "file")
        if pc.prompt_via not in ("stdin", "file"):
            v.err(f"{where}.prompt_via: must be 'stdin' or 'file'")
        pc.write_commit = v.boolean(p, "write_commit", where, False)
        pc.slow_seconds = v.number(p, "slow_seconds", where, 30, 0, 3600)
        pc.check_auth = v.boolean(p, "check_auth", where, False)
        pc.pass_budget_limit = v.boolean(p, "pass_budget_limit", where, True)
        if name == "opencode":
            _check_opencode(v, p, pc, where)
        if name == "copilot_cli":
            for arg in pc.argv:
                if any(arg.lower().startswith(f) for f in COPILOT_FORBIDDEN_ARGS):
                    v.err(f"{where}.argv: '{arg[:40]}' approves tools/paths/URLs wholesale and is never allowed")
        if name == "copilot_cli" and pc.enabled and not (pc.acknowledged_unverified and pc.argv):
            v.err(
                f"{where}: unverified provider; requires acknowledged_unverified = true and an explicit argv template"
            )
        cfg.providers[name] = pc

    customs = top.get("custom_adapters") or {}
    if not isinstance(customs, dict):
        v.err("custom_adapters: must be a table")
        customs = {}
    for name, raw in customs.items():
        where = f"custom_adapters.{name}"
        if not _NAME_RE.match(name):
            v.err(f"{where}: invalid adapter name")
            continue
        c = v.table(raw, where, {"argv", "prompt_via", "allowed_models", "description"})
        argv = _check_template_argv(v, c.get("argv"), where)
        via = c.get("prompt_via", "file")
        if via not in ("stdin", "file"):
            v.err(f"{where}.prompt_via: must be 'stdin' or 'file'")
        cfg.custom_adapters[name] = CustomAdapterConfig(
            name=name,
            argv=argv,
            prompt_via=via,
            allowed_models=v.str_list(c, "allowed_models", where, MODEL_RE),
            description=v.string(c, "description", where, "") or "",
        )

    agents = top.get("agents") or {}
    if not isinstance(agents, dict):
        v.err("agents: must be a table keyed by agent profile id")
        agents = {}
    for agent_id, raw in agents.items():
        where = f"agents.{agent_id}"
        if not AGENT_PROFILE_ID_RE.match(agent_id):
            v.err(f"{where}: key must be an agent profile id (agp_...)")
            continue
        a = v.table(raw, where, {"enabled", "custom_adapter", "description"})
        custom = v.string(a, "custom_adapter", where)
        if custom is not None and custom not in cfg.custom_adapters:
            v.err(f"{where}.custom_adapter: '{custom}' is not defined in [custom_adapters]")
        cfg.agents[agent_id] = AgentConfig(
            agent_profile_id=agent_id,
            enabled=v.boolean(a, "enabled", where, True),
            custom_adapter=custom,
            description=v.string(a, "description", where, "") or "",
        )

    mon = v.table(top.get("monitoring"), "monitoring", {"forward_status", "report_url", "api_key_file", "agent_prefix"})
    cfg.monitoring = MonitoringConfig(
        forward_status=v.boolean(mon, "forward_status", "monitoring", False),
        report_url=v.string(mon, "report_url", "monitoring"),
        api_key_file=v.abs_path(mon["api_key_file"], "monitoring.api_key_file") if "api_key_file" in mon else None,
        agent_prefix=v.string(mon, "agent_prefix", "monitoring", "host", re.compile(r"^[A-Za-z0-9_.-]{1,40}$"))
        or "host",
    )
    if cfg.monitoring.forward_status and not (cfg.monitoring.report_url and cfg.monitoring.api_key_file):
        v.err("monitoring: forward_status requires report_url and api_key_file")

    logs = v.table(top.get("logging"), "logging", {"dir", "max_bytes", "backup_count", "level"})
    st = v.table(top.get("state"), "state", {"dir", "data_dir"})
    state_dir = v.abs_path(st["dir"], "state.dir") if "dir" in st else str(default_state_dir())
    cfg.state_dir = state_dir or str(default_state_dir())
    data_dir = v.abs_path(st["data_dir"], "state.data_dir") if "data_dir" in st else str(default_data_dir())
    cfg.data_dir = data_dir or str(default_data_dir())
    log_dir = v.abs_path(logs["dir"], "logging.dir") if "dir" in logs else os.path.join(cfg.state_dir, "logs")
    cfg.log_dir = log_dir or os.path.join(cfg.state_dir, "logs")
    cfg.log_max_bytes = v.number(logs, "max_bytes", "logging", 10 * 1024 * 1024, 64 * 1024, 1 << 30, integer=True)
    cfg.log_backup_count = v.number(logs, "backup_count", "logging", 5, 0, 100, integer=True)
    level = logs.get("level", "INFO")
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        v.err("logging.level: must be DEBUG, INFO, WARNING or ERROR")
        level = "INFO"
    cfg.log_level = level

    cfg.watchdog, cfg.resources = _parse_runtime_limits(v, top)

    if cfg.execution_enabled and cfg.operation_mode != "monitoring" and not cfg.repositories:
        v.err("execution.enabled requires at least one [repositories.<ref>] entry")
    if cfg.repositories and not cfg.allowed_roots:
        v.err("execution.allowed_roots: required when repositories are configured")
    if v.errors:
        raise ConfigError(v.errors)
    return cfg


def _parse_runtime_limits(v: _V, top: dict[str, Any]) -> tuple[WatchdogConfig, ResourceConfig]:
    wd = v.table(top.get("watchdog"), "watchdog", _WATCHDOG)
    watchdog = WatchdogConfig(
        connectivity_timeout_seconds=v.number(wd, "connectivity_timeout_seconds", "watchdog", 60, 1, 3600),
        max_offline_seconds=v.number(
            wd, "max_offline_seconds", "watchdog", DEFAULT_MAX_OFFLINE_SECONDS, 1, MAX_OFFLINE_SECONDS_LIMIT
        ),
        check_interval_seconds=v.number(wd, "check_interval_seconds", "watchdog", 1, 0.1, 60),
    )
    if watchdog.connectivity_timeout_seconds > watchdog.max_offline_seconds:
        v.err("watchdog.connectivity_timeout_seconds: must not exceed watchdog.max_offline_seconds")
    rs = v.table(top.get("resources"), "resources", _RESOURCES)
    isolation = rs.get("isolation", "auto")
    if isolation not in ISOLATION_MODES:
        v.err(f"resources.isolation: must be one of {', '.join(ISOLATION_MODES)}")
        isolation = "auto"
    required = v.str_list(rs, "required", "resources", max_items=len(RESOURCE_LIMIT_NAMES))
    for name in required:
        if name not in RESOURCE_LIMIT_NAMES:
            v.err(f"resources.required: unknown limit '{name}' (known: {', '.join(RESOURCE_LIMIT_NAMES)})")
    resources = ResourceConfig(
        isolation=isolation,
        memory_max_mb=v.number(rs, "memory_max_mb", "resources", 0, 0, 1 << 22, integer=True),
        cpu_quota_percent=v.number(rs, "cpu_quota_percent", "resources", 0, 0, 100 * 1024, integer=True),
        cpu_time_seconds=v.number(rs, "cpu_time_seconds", "resources", 0, 0, 30 * 86400, integer=True),
        max_processes=v.number(rs, "max_processes", "resources", 0, 0, 1 << 20, integer=True),
        min_free_disk_mb=v.number(rs, "min_free_disk_mb", "resources", 256, 0, 1 << 30, integer=True),
        max_log_bytes=v.number(rs, "max_log_bytes", "resources", 20 * 1024 * 1024, 0, 1 << 40, integer=True),
        max_artifact_bytes=v.number(rs, "max_artifact_bytes", "resources", 0, 0, 1 << 44, integer=True),
        required=[n for n in dict.fromkeys(required) if n in RESOURCE_LIMIT_NAMES],
    )
    for name in ("max_log_bytes", "max_artifact_bytes"):
        if 0 < getattr(resources, name) < 64 * 1024:
            v.err(f"resources.{name}: must be 0 (not configured) or at least 65536")
    return watchdog, resources


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    p = Path(path) if path else default_config_path()
    try:
        raw = p.read_bytes()
    except FileNotFoundError:
        raise ConfigError([f"configuration file not found: {p} (run 'pml-orchestrator init')"]) from None
    except OSError as exc:
        raise ConfigError([f"cannot read configuration file: {exc.strerror}"]) from None
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError([f"invalid TOML: {exc}"]) from None
    cfg = parse_config(data, source=str(p))
    return cfg


def config_file_warnings(path: str | os.PathLike[str]) -> list[str]:
    """Permission warnings for the config file (it defines what may run on this machine)."""
    warnings = []
    try:
        st = os.stat(path)
    except OSError:
        return warnings
    if st.st_mode & 0o022:
        warnings.append("configuration file is writable by group/others; run: chmod 600 <config>")
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        warnings.append("configuration file is owned by another user")
    return warnings
