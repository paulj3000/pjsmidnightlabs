"""OpenCode adapter: ``opencode run --format json`` in a locked-down, per-job environment. Disabled by default.

Facts this adapter relies on are recorded in docs/orchestrator/opencode.md and provider-cli-verification.md
(official docs at opencode.ai/docs for 2.x and opencode.ai/v1/docs for 1.x, ``--help`` of 1.19.6 and 2.4.5,
the 2.4.5 source). Real execution against a real model was NOT verified; tests use fake binaries.

Versions
    ``opencode --version`` prints ``1.19.6`` (1.x, npm ``opencode-ai``) or ``opencode v2.4.5`` (2.x, npm
    ``@opencode/cli``). 2.x is supported from ``min_version`` (default and floor 2.2.6: hard-deny ``policies``
    including ``websearch.use``) up to ``max_version`` (exclusive, default 3.0.0). 1.x is refused unless the
    owner sets ``allow_v1 = true``; then only 1.19.6 up to 2.0 is accepted, with reduced controls (no hard-deny
    policies; local Ollama models are refused). Any other output is refused (fail closed).

Execution
    2.x: ``opencode run --standalone --format json --archived --model <provider/model> --agent <agent>``;
    1.x: ``opencode run --pure --format json --model <provider/model> --agent <agent>``. ``--standalone`` gives
    the job a private server (never the per-user background service). The prompt is written to stdin, which is
    then closed (both versions read a piped stdin to EOF when no message argument is given), so it never appears
    on the command line and the run can never wait for input. cwd is the job worktree. ``--auto`` (approve
    everything not denied), ``--attach``/``--server``, ``--worktree``, ``--continue``/``--session`` are never used.

Lockdown (every job)
    HOME, XDG_CONFIG_HOME/DATA/CACHE/STATE and TMPDIR live under the private job directory (removed afterwards:
    sessions, snapshots, logs and approvals never outlive the job); OPENCODE_CONFIG_DIR holds a generated
    ``opencode.json`` (deny-by-default permissions from the execution profile and the local configuration, no
    MCP servers, no plugins, no sharing, no auto-update, only the selected model provider); repository config,
    agents, plugins, skills, AGENTS.md/CLAUDE.md are switched off with OPENCODE_DISABLE_* variables. The
    environment is built from scratch: PATH, LANG, the lockdown variables, the selected provider's credential
    variables (from the Orchestrator's own environment, never from Midnight Labs) and allowlisted names that
    cannot steer OpenCode. If a control cannot be applied for the installed version the job is refused.

Usage
    ``step_finish`` events carry per-step ``tokens`` and ``cost``; they are summed into the single usage path
    (``parse_event`` → ``JobRunner.report_usage``). The cost is OpenCode's estimate from its models.dev price
    catalog (zero for subscription logins, local and unpriced models); OpenCode has no native spending cap, so
    ``limits.max_cost_usd`` / ``max_tokens`` are enforced by the Orchestrator (reactive: one step may overshoot).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Any

from pml_orchestrator.config import OPENCODE_SHELL_PATTERN_RE, ProviderConfig, semver
from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import (
    PROBE_TIMEOUT_SECONDS,
    AuthResult,
    CommandContext,
    ProbeResult,
    ProviderAdapter,
    _int,
    _short,
    json_event,
)
from pml_orchestrator.redact import redact_text
from pml_orchestrator.safety import ENV_DENYLIST, ENV_NAME_RE, MODEL_RE, SafetyError, check_argv_safe

# ---------------------------------------------------------------- versions

VERIFIED_VERSIONS = {"v1": "1.19.6", "v2": "2.4.5"}  # --help captured and source/binary inspected
V1_MIN, V1_MAX = (1, 19, 6), (2, 0, 0)
POLICIES_MIN = (2, 2, 3)
WEBSEARCH_POLICY_MIN = (2, 2, 6)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_V2_VERSION_RE = re.compile(r"^opencode v(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.]+)?$")
_V1_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.]+)?$")
# Flags the job command needs; the CLI surface is checked with ``run --help`` before anything runs.
REQUIRED_RUN_FLAGS = {
    "v1": ("--format", "--model", "--agent", "--pure"),
    "v2": ("--format", "--model", "--agent", "--standalone", "--archived"),
}
# Controls OpenCode itself does not provide, whatever the version (reported in the capability facts).
BASE_UNSUPPORTED = ("native_budget_cap", "shell_sandbox", "exact_cost", "native_output_redaction")
V1_UNSUPPORTED = ("hard_deny_policies", "local_models")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def parse_version(raw: str | None) -> tuple[str | None, tuple[int, int, int] | None]:
    """``"opencode v2.4.5"`` → ``("v2", (2, 4, 5))``; ``"1.19.6"`` → ``("v1", (1, 19, 6))``; anything else
    (including a 2.x number without the ``opencode v`` prefix) → flavor ``None``."""
    line = strip_ansi(raw or "").strip().splitlines()
    first = line[0].strip() if line else ""
    m = _V2_VERSION_RE.match(first)
    if m:
        version = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return ("v2" if version[0] == 2 else None), version
    m = _V1_VERSION_RE.match(first)
    if m:
        version = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return ("v1" if version[0] == 1 else None), version
    return None, None


@dataclass
class Compatibility:
    flavor: str | None
    version: tuple[int, int, int] | None
    compatible: bool
    reason: str
    lockdown: str = "unavailable"  # full | reduced | unavailable
    unsupported_controls: list[str] = field(default_factory=list)

    @property
    def version_text(self) -> str:
        return ".".join(map(str, self.version)) if self.version else "unknown"


def evaluate_compatibility(
    config: ProviderConfig, version_raw: str | None, run_help: str | None, platform: str | None = None
) -> Compatibility:
    """Decide whether this OpenCode can run managed jobs with the full lockdown. Fails closed."""
    flavor, version = parse_version(version_raw)
    if flavor is None or version is None:
        return Compatibility(None, version, False, "unrecognised 'opencode --version' output")
    platform = sys.platform if platform is None else platform
    if not platform.startswith("linux"):
        return Compatibility(flavor, version, False, "the OpenCode lockdown is verified on Linux and WSL2 only")
    text = ".".join(map(str, version))
    if flavor == "v2":
        low = semver(config.min_version) or WEBSEARCH_POLICY_MIN
        high = semver(config.max_version) or (3, 0, 0)
        if version < low or version >= high:
            return Compatibility(
                flavor,
                version,
                False,
                f"OpenCode {text} is outside the supported range {config.min_version} to below {config.max_version}",
            )
        unsupported = list(BASE_UNSUPPORTED)
        lockdown = "full"
    else:
        if not config.allow_v1:
            return Compatibility(
                flavor, version, False, "OpenCode 1.x (legacy) is disabled; install 2.x or set allow_v1 = true"
            )
        if version < V1_MIN or version >= V1_MAX:
            return Compatibility(flavor, version, False, f"OpenCode {text}: only 1.19.6 or newer 1.x is supported")
        unsupported = [*BASE_UNSUPPORTED, *V1_UNSUPPORTED]
        lockdown = "reduced"
    if run_help is None:
        return Compatibility(flavor, version, False, "'opencode run --help' could not be run")
    help_text = strip_ansi(run_help)
    missing = [f for f in REQUIRED_RUN_FLAGS[flavor] if not re.search(re.escape(f) + r"(?![A-Za-z0-9-])", help_text)]
    if missing:
        return Compatibility(
            flavor, version, False, f"'opencode run' does not offer {', '.join(missing)} (CLI changed); refusing"
        )
    return Compatibility(flavor, version, True, f"OpenCode {text} ({flavor})", lockdown, unsupported)


# ---------------------------------------------------------------- providers and credentials

# Credential variables per OpenCode provider id (from the OpenCode provider docs / models.dev ``env`` lists).
# Only the selected provider's names are forwarded. AWS static keys are on the global deny list and are never
# forwarded: use AWS_BEARER_TOKEN_BEDROCK or a profile with explicit AWS_CONFIG_FILE/AWS_SHARED_CREDENTIALS_FILE.
DEFAULT_CREDENTIAL_ENV: dict[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "google": ("GOOGLE_GENERATIVE_AI_API_KEY", "GEMINI_API_KEY"),
    "google-vertex": (
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_VERTEX_PROJECT",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_VERTEX_LOCATION",
        "GOOGLE_CLOUD_LOCATION",
    ),
    "amazon-bedrock": (
        "AWS_BEARER_TOKEN_BEDROCK",
        "AWS_PROFILE",
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
        "AWS_CONFIG_FILE",
        "AWS_SHARED_CREDENTIALS_FILE",
    ),
    "openrouter": ("OPENROUTER_API_KEY",),
    "azure": ("AZURE_API_KEY", "AZURE_RESOURCE_NAME"),
    "ollama": (),
}
# Variables that hold no secret (paths, regions, project names): forwarded but not masked in output.
NON_SECRET_CREDENTIAL_ENV = frozenset(
    {
        "AWS_PROFILE",
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
        "AWS_CONFIG_FILE",
        "AWS_SHARED_CREDENTIALS_FILE",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_VERTEX_PROJECT",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_VERTEX_LOCATION",
        "GOOGLE_CLOUD_LOCATION",
        "AZURE_RESOURCE_NAME",
    }
)
# OpenCode provider id → "AI model provider" category used by the website (agent profile ``model_provider``).
MODEL_PROVIDER_CATEGORIES = {
    "anthropic": "anthropic",
    "openai": "openai",
    "google": "google",
    "google-vertex": "google",
    "amazon-bedrock": "bedrock",
    "openrouter": "openrouter",
    "ollama": "ollama",
}
LOCAL_PROVIDERS = frozenset({"ollama"})  # no per-token cost is reported for local models
_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def model_provider_id(model: str) -> str:
    return model.split("/", 1)[0]


def model_provider_category(model: str | None) -> str | None:
    if not model or "/" not in model:
        return None
    return MODEL_PROVIDER_CATEGORIES.get(model_provider_id(model), "other")


# ---------------------------------------------------------------- lockdown

# Set for every OpenCode process the Orchestrator starts (jobs and diagnostics).
LOCKDOWN_FLAGS: dict[str, str] = {
    "OPENCODE_DISABLE_PROJECT_CONFIG": "1",  # opencode.json(c), .opencode/ (agents, plugins, skills), AGENTS.md
    "OPENCODE_DISABLE_CLAUDE_CODE": "1",  # CLAUDE.md, .claude/ skills (repository and home)
    "OPENCODE_DISABLE_CLAUDE_CODE_PROMPT": "1",
    "OPENCODE_DISABLE_CLAUDE_CODE_SKILLS": "1",
    "OPENCODE_DISABLE_AUTOUPDATE": "1",
    "OPENCODE_DISABLE_MODELS_FETCH": "1",  # bundled model catalog; no network refresh
    "OPENCODE_DISABLE_FREE_MODELS": "1",  # hosted opencode/* models (code would leave the host)
    "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
}
LOCKDOWN_FLAGS_V1: dict[str, str] = {
    "OPENCODE_PURE": "1",  # no external (npm) plugins
    "OPENCODE_DISABLE_EXTERNAL_SKILLS": "1",  # .agents/ skills
}
# Directory variables that must point into the job directory.
LOCKDOWN_DIRS = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "TMPDIR")
# Prefixes/names an allowlist can never forward to OpenCode (they would steer or bypass the lockdown).
_BLOCKED_PREFIXES = ("OPENCODE_", "OTEL_", "XDG_", "PML_", "AWS_", "GOOGLE_", "AZURE_")
_BLOCKED_NAMES = frozenset({"HOME", "TMPDIR", "PATH", "LANG", "NODE_OPTIONS", "BUN_OPTIONS", "LD_PRELOAD"})

# Repository-controlled ways to change OpenCode's behaviour and the control that disables each one per major
# version. ``None`` = no control exists for that version: a job that meets it is refused (fail closed).
VECTOR_CONTROLS: dict[str, dict[str, str | None]] = {
    "project_config": {"v1": "OPENCODE_DISABLE_PROJECT_CONFIG=1", "v2": "OPENCODE_DISABLE_PROJECT_CONFIG=1"},
    "project_dir": {"v1": "OPENCODE_DISABLE_PROJECT_CONFIG=1", "v2": "OPENCODE_DISABLE_PROJECT_CONFIG=1"},
    "instructions": {"v1": "OPENCODE_DISABLE_PROJECT_CONFIG=1", "v2": "OPENCODE_DISABLE_PROJECT_CONFIG=1"},
    "claude": {"v1": "OPENCODE_DISABLE_CLAUDE_CODE=1", "v2": "OPENCODE_DISABLE_CLAUDE_CODE=1"},
    "agents_skills": {"v1": "OPENCODE_DISABLE_EXTERNAL_SKILLS=1", "v2": "OPENCODE_DISABLE_PROJECT_CONFIG=1"},
    # /etc/opencode is the highest configuration layer and machine-wide: nothing a job sets overrides it.
    "managed_config": {"v1": None, "v2": None},
}
REPO_VECTORS: tuple[tuple[str, str, str], ...] = (
    ("opencode.json", "project_config", "OpenCode project configuration"),
    ("opencode.jsonc", "project_config", "OpenCode project configuration"),
    (".opencode", "project_dir", "OpenCode agents/commands/plugins/skills directory"),
    ("AGENTS.md", "instructions", "AGENTS.md instructions"),
    ("CLAUDE.md", "claude", "CLAUDE.md instructions"),
    (".claude", "claude", "Claude Code directory"),
    (".agents", "agents_skills", "skills directory"),
)
MANAGED_CONFIG_DIRS: tuple[str, ...] = ("/etc/opencode",)
_SCAN_SKIP = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__"})
_SCAN_LIMIT = 20000


def scan_repository_vectors(worktree: str) -> list[tuple[str, str, str]]:
    """``(vector, description, relative location)`` for every repository-controlled OpenCode input found in the
    worktree (bounded walk), in its parent directories up to ``/`` (OpenCode walks up for config) and in the
    machine-wide managed configuration directory. Only names are checked; nothing is read."""
    found: list[tuple[str, str, str]] = []
    names = {name: (vector, desc) for name, vector, desc in REPO_VECTORS}
    seen = 0
    for root, dirs, files in os.walk(worktree):
        rel = os.path.relpath(root, worktree)
        for entry in (*dirs, *files):
            if entry in names:
                vector, desc = names[entry]
                found.append((vector, desc, entry if rel == "." else os.path.join(rel, entry)))
        dirs[:] = [d for d in dirs if d not in _SCAN_SKIP and d not in names]
        seen += len(dirs) + len(files)
        if seen > _SCAN_LIMIT:
            break
    parent = os.path.dirname(os.path.abspath(worktree))
    while True:
        for name, (vector, desc) in names.items():
            if os.path.lexists(os.path.join(parent, name)):
                found.append((vector, desc, os.path.join(parent, name)))
        nxt = os.path.dirname(parent)
        if nxt == parent:
            break
        parent = nxt
    for path in MANAGED_CONFIG_DIRS:
        if os.path.exists(path):
            found.append(("managed_config", "machine-wide managed OpenCode configuration", path))
    return found


@dataclass
class Permissions:
    """What one job may do inside OpenCode (execution profile parameters, bounded by the local config)."""

    edit: bool = True
    shell_commands: list[str] = field(default_factory=list)
    web_fetch: bool = False
    web_search: bool = False


def v2_config(perms: Permissions, provider_id: str, ollama_base_url: str | None = None) -> dict[str, Any]:
    """OpenCode 2.x configuration: ordered permission rules (last match wins, unmatched = ask = rejected by
    ``run``) and hard-deny policies that no other layer can lift."""
    rules: list[dict[str, str]] = [
        {"action": "*", "resource": "*", "effect": "deny"},
        {"action": "read", "resource": "*", "effect": "allow"},
        {"action": "glob", "resource": "*", "effect": "allow"},
        {"action": "grep", "resource": "*", "effect": "allow"},
    ]
    if perms.edit:
        rules.append({"action": "edit", "resource": "*", "effect": "allow"})
    rules += [{"action": "shell", "resource": c, "effect": "allow"} for c in perms.shell_commands]
    if perms.web_fetch:
        rules.append({"action": "webfetch", "resource": "*", "effect": "allow"})
    if perms.web_search:
        rules.append({"action": "websearch", "resource": "*", "effect": "allow"})
    rules += [
        {"action": "read", "resource": "*.env", "effect": "deny"},
        {"action": "read", "resource": "*.env.*", "effect": "deny"},
        {"action": "external_directory", "resource": "*", "effect": "deny"},
    ]
    policies: list[dict[str, str]] = [
        {"action": "tool.use", "resource": "external_directory:*", "effect": "deny"},
        {"action": "mcp.use", "resource": "*", "effect": "deny"},
        {"action": "plugin.use", "resource": "*", "effect": "deny"},
        {"action": "skill.use", "resource": "*", "effect": "deny"},
        {"action": "provider.use", "resource": "*", "effect": "deny"},
        {"action": "provider.use", "resource": provider_id, "effect": "allow"},
    ]
    if not perms.web_fetch:
        policies.append({"action": "tool.use", "resource": "webfetch:*", "effect": "deny"})
    if not perms.web_search:
        policies.append({"action": "websearch.use", "resource": "*", "effect": "deny"})
    if not perms.shell_commands:
        policies.append({"action": "tool.use", "resource": "shell:*", "effect": "deny"})
    if not perms.edit:
        policies.append({"action": "tool.use", "resource": "edit:*", "effect": "deny"})
    config: dict[str, Any] = {"permissions": rules, "policies": policies, "snapshots": False, "update": "disable"}
    if provider_id == "ollama" and ollama_base_url:
        config["providers"] = {"ollama": {"settings": {"baseURL": ollama_base_url + "/v1"}}}
    return config


def v1_permission(perms: Permissions) -> dict[str, Any]:
    """OpenCode 1.x ``permission`` map (also passed as OPENCODE_PERMISSION, which 1.x merges last)."""
    bash: Any = "deny"
    if perms.shell_commands:
        bash = {"*": "deny", **dict.fromkeys(perms.shell_commands, "allow")}
    return {
        "*": "deny",
        "read": {"*": "allow", "*.env": "deny", "*.env.*": "deny"},
        "glob": "allow",
        "grep": "allow",
        "list": "allow",
        "edit": "allow" if perms.edit else "deny",
        "bash": bash,
        "webfetch": "allow" if perms.web_fetch else "deny",
        "websearch": "allow" if perms.web_search else "deny",
        "external_directory": "deny",
        "task": "deny",
        "skill": "deny",
        "doom_loop": "deny",
    }


def v1_config(perms: Permissions, provider_id: str) -> dict[str, Any]:
    return {
        "permission": v1_permission(perms),
        "enabled_providers": [provider_id],
        "disabled_providers": ["opencode"],
        "autoupdate": False,
        "share": "disabled",
        "snapshot": False,
        "mcp": {},
        "plugin": [],
        "formatter": False,
        "lsp": False,
        "instructions": [],
    }


def lockdown_env(job_dir: str, flavor: str | None) -> dict[str, str]:
    """Directories (created, 0700) and variables of the per-job OpenCode environment (no credentials)."""
    paths = {
        "HOME": os.path.join(job_dir, "home"),
        "XDG_CONFIG_HOME": os.path.join(job_dir, "xdg", "config"),
        "XDG_DATA_HOME": os.path.join(job_dir, "xdg", "data"),
        "XDG_CACHE_HOME": os.path.join(job_dir, "xdg", "cache"),
        "XDG_STATE_HOME": os.path.join(job_dir, "xdg", "state"),
        "TMPDIR": os.path.join(job_dir, "tmp"),
        "OPENCODE_CONFIG_DIR": os.path.join(job_dir, "opencode-config"),
    }
    for path in paths.values():
        os.makedirs(path, mode=0o700, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        **paths,
        **LOCKDOWN_FLAGS,
    }
    if flavor == "v1":
        env.update(LOCKDOWN_FLAGS_V1)
    return env


def check_lockdown(env: dict[str, str], job_dir: str, flavor: str) -> None:
    """Self-check before launch: every lockdown variable is present and every directory is inside the job
    directory. A regression here refuses the job instead of running OpenCode unrestricted."""
    required = {**LOCKDOWN_FLAGS, **(LOCKDOWN_FLAGS_V1 if flavor == "v1" else {})}
    for name, value in required.items():
        if env.get(name) != value:
            raise SafetyError(f"OpenCode lockdown incomplete ({name}); refusing to run")
    if flavor == "v1" and not env.get("OPENCODE_PERMISSION"):
        raise SafetyError("OpenCode lockdown incomplete (OPENCODE_PERMISSION); refusing to run")
    root = os.path.realpath(job_dir)
    for name in (*LOCKDOWN_DIRS, "OPENCODE_CONFIG_DIR"):
        value = env.get(name)
        if not value or os.path.commonpath([os.path.realpath(value), root]) != root:
            raise SafetyError(f"OpenCode lockdown incomplete ({name}); refusing to run")
    if not os.path.isfile(os.path.join(env["OPENCODE_CONFIG_DIR"], "opencode.json")):
        raise SafetyError("OpenCode lockdown incomplete (generated configuration missing); refusing to run")
    for name in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_SERVER_PASSWORD", "OPENCODE_PASSWORD"):
        if name in env:
            raise SafetyError(f"{name} must not be set for OpenCode jobs; refusing to run")


# ---------------------------------------------------------------- the adapter

_USAGE_TOKEN_KEYS = ("input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens", "cache_write_tokens")
_AUTH_COUNT_RE = re.compile(r"(\d+)\s+credentials?\b", re.I)
_AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


def _step_usage(part: dict[str, Any]) -> dict[str, float]:
    tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    out: dict[str, float] = {}
    for key, value in (
        ("input_tokens", tokens.get("input")),
        ("output_tokens", tokens.get("output")),
        ("reasoning_tokens", tokens.get("reasoning")),
        ("cache_read_tokens", cache.get("read")),
        ("cache_write_tokens", cache.get("write")),
    ):
        if (v := _int(value)) is not None:
            out[key] = v
    cost = part.get("cost")
    if isinstance(cost, int | float) and not isinstance(cost, bool) and cost >= 0:
        out["cost_usd"] = float(cost)
    return out


class OpenCodeAdapter(ProviderAdapter):
    name = "opencode"
    default_binary = "opencode"
    supported_params = frozenset({"model", "agent", "shell_commands", "web_fetch", "web_search", "edit"})
    verified = False  # real execution against a real model not verified (fake binaries + real --help only)
    usage_reporting = "tokens_and_cost"
    live_usage = True  # per model step
    cost_enforcement = "estimated"  # models.dev catalog estimate; zero for subscriptions and local models
    resource_isolation = "none"  # OpenCode has no shell sandbox
    reported_cost_kind = "estimated"
    error_event_fails_run = True

    def __init__(self, config: ProviderConfig | None = None) -> None:
        super().__init__(config)
        self._compat: Compatibility | None = None
        self._steps: dict[str, dict[str, float]] = {}
        self.session_id: str | None = None
        self._last_text: str | None = None
        self._error: str | None = None
        self._zero_cost_warned = False
        self._max_cost_set = False

    # ------------------------------------------------------------------ probes (isolated)

    def probe(self, args: list[str], extra_env: dict[str, str] | None = None) -> ProbeResult | None:
        """Run a diagnostic in a throw-away HOME/XDG with the lockdown variables, in its own process group which
        is killed afterwards (so a private server a probe may start never survives). Never a prompt or a job."""
        path = self.binary_path()
        if not path:
            return None
        argv = [path, *args]
        check_argv_safe(argv)
        with tempfile.TemporaryDirectory(prefix="pml-opencode-probe-") as tmp:
            env = lockdown_env(tmp, "v1")  # the 1.x flags are harmless for 2.x
            env.update(extra_env or {})
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=tmp,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                    close_fds=True,
                )
            except (OSError, ValueError):
                return None
            try:
                out, err = proc.communicate(timeout=PROBE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                return None
            finally:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
        decode = lambda b: (b or b"")[: 256 * 1024].decode("utf-8", errors="replace")  # noqa: E731
        return ProbeResult(proc.returncode, decode(out), decode(err))

    def version(self) -> str | None:
        res = self.probe(["--version"])
        if res is None:
            return None
        lines = strip_ansi(res.stdout or res.stderr).strip().splitlines()
        return redact_text(lines[0].strip())[:100] if lines else None

    def compatibility(self, version: str | None = None, *, fresh: bool = False) -> Compatibility:
        if self._compat is not None and not fresh:
            return self._compat
        version = version or self.version()
        flavor, _ = parse_version(version)
        run_help = None
        if flavor is not None:
            res = self.probe(["run", "--help"])
            run_help = (res.stdout + "\n" + res.stderr) if res is not None and res.returncode == 0 else None
        self._compat = evaluate_compatibility(self.config, version, run_help)
        return self._compat

    # ------------------------------------------------------------------ credentials

    def credential_names(self, provider_id: str) -> tuple[str, ...]:
        if provider_id in self.config.credential_env:
            return tuple(self.config.credential_env[provider_id])
        return DEFAULT_CREDENTIAL_ENV.get(provider_id, ())

    def _all_credential_names(self) -> set[str]:
        names = {n for names in DEFAULT_CREDENTIAL_ENV.values() for n in names}
        for extra in self.config.credential_env.values():
            names.update(extra)
        return names

    def _allowed_provider_ids(self) -> list[str]:
        return sorted({model_provider_id(m) for m in self.config.allowed_models if "/" in m})

    def credential_presence(self) -> dict[str, list[str]]:
        """Names (never values) of credential variables present in this process's environment, per provider."""
        return {
            pid: [n for n in self.credential_names(pid) if os.environ.get(n) and n not in ENV_DENYLIST]
            for pid in self._allowed_provider_ids()
        }

    def check_auth(self, version: str | None) -> AuthResult:
        compat = self.compatibility(version)
        presence = self.credential_presence()
        present = sorted({n for names in presence.values() for n in names})
        names = ", ".join(present) or "none"
        if compat.flavor == "v2":
            return AuthResult(
                detail=f"unverified: 'opencode auth list' needs an OpenCode server, which the Orchestrator does not "
                f"start for diagnostics; credential variables present: {names}"
            )
        if compat.flavor != "v1":
            return AuthResult(detail="not checked: OpenCode version not recognised")
        env = {n: os.environ[n] for n in present}
        res = self.probe(["auth", "list"], extra_env=env)
        if res is None or res.returncode != 0:
            return AuthResult(detail=f"'opencode auth list' could not be run; credential variables present: {names}")
        text = strip_ansi(res.stdout + "\n" + res.stderr)
        m = _AUTH_COUNT_RE.search(text)
        count = int(m.group(1)) if m else None
        if (count or 0) > 0 or re.search(r"(?i)\benvironment\b", text):
            return AuthResult("authenticated", "api", "'opencode auth list' shows credentials visible to managed jobs")
        if count == 0 and not present:
            return AuthResult(
                "unauthenticated", None, "'opencode auth list' shows 0 credentials and no credential variable is set"
            )
        return AuthResult(detail=f"'opencode auth list' did not confirm credentials; variables present: {names}")

    # ------------------------------------------------------------------ models

    def list_models(self, *, allow_private_server: bool = False) -> tuple[list[str] | None, str]:
        """``opencode models`` with the bundled catalog (no network refresh). 2.x needs a server: it is only run
        when explicitly asked (``allow_private_server``), with ``--standalone`` in a killed process group."""
        compat = self.compatibility()
        if compat.flavor is None:
            return None, compat.reason
        if compat.flavor == "v2" and not allow_private_server:
            return None, "not run: OpenCode 2.x lists models through a server (use --allow-private-server)"
        args = ["models"] if compat.flavor == "v1" else ["models", "--standalone"]
        res = self.probe(args)
        if res is None or res.returncode != 0:
            return None, "'opencode models' failed"
        models = [
            line.strip()
            for line in strip_ansi(res.stdout).splitlines()
            if "/" in line and MODEL_RE.match(line.strip()) and not line.strip().startswith("opencode/")
        ]
        return models, f"{len(models)} model(s) from the bundled catalog"

    # ------------------------------------------------------------------ capabilities

    def execution_available(self, installed: bool) -> bool:
        if not (installed and self.config.enabled):
            return False
        return self.compatibility().compatible

    def capabilities(self, *, installed: bool, version: str | None, auth: AuthResult) -> dict[str, Any]:
        caps = super().capabilities(installed=installed, version=version, auth=auth)
        compat = self.compatibility(version) if installed and self.config.enabled else None
        caps.update(
            {
                "compatible": bool(compat and compat.compatible),
                "runtime_flavor": compat.flavor if compat and compat.flavor else "unknown",
                "lockdown": compat.lockdown if compat and compat.compatible else "unavailable",
                "budget_enforcement": "orchestrator",
                "native_budget": False,
                "cost_source": "catalog_estimate",
                "unsupported_controls": list(compat.unsupported_controls) if compat else list(BASE_UNSUPPORTED),
            }
        )
        return caps

    def detect(self, *, check_auth: bool | None = None, fresh_auth: bool = False):  # type: ignore[override]
        status = super().detect(check_auth=check_auth, fresh_auth=fresh_auth)
        status.reportable = status.enabled
        if status.enabled and self.binary_path():
            compat = self.compatibility(status.version)
            status.detail = compat.reason
            status.available = status.available and compat.compatible
        return status

    # ------------------------------------------------------------------ commands

    def validate_params(self, template: str, params: dict[str, Any] | None) -> dict[str, Any]:
        clean = super().validate_params(template, params)
        model = clean.get("model")
        if not model:
            raise SafetyError("OpenCode jobs need an explicit provider/model (none was given)")
        provider_id = model_provider_id(model)
        if "/" not in model or not _PROVIDER_ID_RE.match(provider_id):
            raise SafetyError("OpenCode models must be given as provider/model")
        if provider_id == "opencode":
            raise SafetyError("hosted opencode/* models are disabled (code would leave the host)")
        agent = clean.get("agent", "build")
        if not isinstance(agent, str) or not _AGENT_RE.match(agent) or agent not in self.config.allowed_agents:
            raise SafetyError("agent is not in the locally allowed OpenCode agents")
        clean["agent"] = agent
        shell = clean.get("shell_commands", [])
        if not isinstance(shell, list) or len(shell) > 50 or not all(isinstance(c, str) for c in shell):
            raise SafetyError("shell_commands must be a list of command patterns")
        for command in shell:
            if not OPENCODE_SHELL_PATTERN_RE.match(command):
                raise SafetyError("invalid shell command pattern")
            if command not in self.config.allowed_shell_commands:
                raise SafetyError("shell_commands contains a pattern that is not allowed in the local configuration")
        clean["shell_commands"] = list(dict.fromkeys(shell))
        for key, local in (("web_fetch", self.config.allow_web_fetch), ("web_search", self.config.allow_web_search)):
            value = clean.get(key, False)
            if not isinstance(value, bool):
                raise SafetyError(f"{key} must be true or false")
            if value and not local:
                raise SafetyError(f"{key} is not allowed by the local configuration")
            clean[key] = value
        edit = clean.get("edit", True)
        if not isinstance(edit, bool):
            raise SafetyError("edit must be true or false")
        clean["edit"] = edit
        return clean

    def _unsupported(self, notices: list[str], message: str) -> None:
        if self.config.on_unsupported_control == "warn":
            notices.append(f"WARNING: {message} (on_unsupported_control = warn)")
            return
        raise SafetyError(f"{message}; refusing to run (on_unsupported_control = refuse)")

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        path = self.require_binary()
        compat = self.compatibility()
        if not compat.compatible or compat.flavor is None:
            raise SafetyError(f"OpenCode cannot run managed jobs: {compat.reason}")
        flavor, model = compat.flavor, params["model"]
        provider_id = model_provider_id(model)
        notices = [
            f"OpenCode {compat.version_text} ({flavor}); lockdown {compat.lockdown}; "
            f"unsupported by OpenCode: {', '.join(compat.unsupported_controls)}"
        ]
        if flavor == "v1" and provider_id in LOCAL_PROVIDERS:
            raise SafetyError("local models are not supported with OpenCode 1.x by the Orchestrator; use OpenCode 2.x")
        if ctx.max_cost_usd:
            if provider_id in LOCAL_PROVIDERS:
                self._unsupported(notices, "a cost limit cannot be enforced for a local model (OpenCode reports 0)")
            notices.append(
                f"cost limit {ctx.max_cost_usd:.2f} USD: OpenCode has no native cap; the Orchestrator stops the job "
                "when the summed step cost estimate (models.dev prices) reaches it (one step may overshoot)"
            )
            self._max_cost_set = True
        perms = Permissions(
            edit=params["edit"],
            shell_commands=list(params["shell_commands"]),
            web_fetch=params["web_fetch"],
            web_search=params["web_search"],
        )
        if flavor == "v2":
            argv = [path, "run", "--standalone", "--format", "json", "--archived"]
        else:
            argv = [path, "run", "--pure", "--format", "json"]
        argv += ["--model", model, "--agent", params["agent"]]
        env: dict[str, str] | None = None
        secrets: list[str] = []
        if ctx.job_dir is not None:
            for vector, desc, where in scan_repository_vectors(ctx.worktree):
                control = VECTOR_CONTROLS[vector][flavor]
                if control is None:
                    if vector == "managed_config" and self.config.trust_managed_config:
                        notices.append(f"{desc} present ({where}); trusted by the local configuration")
                        continue
                    raise SafetyError(
                        f"OpenCode {compat.version_text} offers no way to disable the {desc} ({where}); refusing to run"
                    )
                notices.append(f"repository input ignored: {desc} ({where}) is disabled by {control}")
            env, secrets = self._job_env(ctx, flavor, provider_id, perms)
        return CommandSpec(argv=argv, prompt_via="stdin", env=env, redact_values=tuple(secrets), notices=notices)

    def _job_env(
        self, ctx: CommandContext, flavor: str, provider_id: str, perms: Permissions
    ) -> tuple[dict[str, str], list[str]]:
        assert ctx.job_dir is not None
        os.makedirs(ctx.job_dir, mode=0o700, exist_ok=True)
        env = lockdown_env(ctx.job_dir, flavor)
        if flavor == "v2":
            config = v2_config(perms, provider_id, self.config.ollama_base_url)
        else:
            config = v1_config(perms, provider_id)
            env["OPENCODE_PERMISSION"] = json.dumps(config["permission"], separators=(",", ":"))
        config_path = os.path.join(env["OPENCODE_CONFIG_DIR"], "opencode.json")
        fd = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2)
        # Allowlisted names (job ∩ local allowlist, minus the global deny list) that cannot steer OpenCode.
        blocked = self._all_credential_names()
        for name, value in (ctx.base_env or {}).items():
            if name in _BLOCKED_NAMES or name.startswith(_BLOCKED_PREFIXES) or name in blocked:
                continue
            env[name] = value
        secrets: list[str] = []
        for name in self.credential_names(provider_id):
            value = os.environ.get(name)
            if value and ENV_NAME_RE.match(name) and name not in ENV_DENYLIST:
                env[name] = value
                if name not in NON_SECRET_CREDENTIAL_ENV:
                    secrets.append(value)
        check_lockdown(env, ctx.job_dir, flavor)
        return env, secrets

    # ------------------------------------------------------------------ events

    def _usage_totals(self) -> dict[str, Any]:
        totals: dict[str, Any] = {}
        for step in self._steps.values():
            for key, value in step.items():
                totals[key] = totals.get(key, 0) + value
        out: dict[str, Any] = {k: int(totals[k]) for k in _USAGE_TOKEN_KEYS if k in totals}
        if out:
            out["total_tokens"] = sum(out.values())
        if "cost_usd" in totals:
            out["cost_usd"] = round(float(totals["cost_usd"]), 6)
        out["steps"] = len(self._steps)
        return out

    def parse_event(self, line: str) -> dict[str, Any] | None:
        if not line.strip():
            return None
        event = json_event(line)
        if event is None:
            return {"kind": "progress"}
        if self.session_id is None and isinstance(event.get("sessionID"), str):
            self.session_id = _short(event["sessionID"], 80)
        etype = event.get("type")
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        if etype == "step_finish":
            key = part.get("id") if isinstance(part.get("id"), str) else f"step-{len(self._steps)}"
            self._steps[key] = _step_usage(part)
            usage = self._set_usage(self._usage_totals())
            out: dict[str, Any] = {"kind": "usage", "usage": usage}
            if (
                self._max_cost_set
                and not self._zero_cost_warned
                and usage.get("total_tokens", 0) > 0
                and not usage.get("cost_usd")
            ):
                self._zero_cost_warned = True
                out = {
                    "kind": "warning",
                    "usage": usage,
                    "message": "OpenCode reports no cost for this model (subscription, local or unpriced model): "
                    "the cost limit cannot be enforced from it; token and time limits still apply",
                }
            return out
        if etype == "text":
            if isinstance(part.get("text"), str):
                self._last_text = part["text"][-4000:]
            return {"kind": "progress"}
        if etype == "tool_use":
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            if state.get("status") == "error":
                error = str(state.get("error", ""))
                tool = _short(part.get("tool", "tool"), 40)
                if re.search(r"(?i)permission|reject|denied|blocked by configuration policy", error):
                    return {"kind": "warning", "message": f"permission denied for tool {tool}"}
                return {"kind": "warning", "message": _short(f"tool {tool} failed: {error}")}
            return {"kind": "progress"}
        if etype == "error":
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            data = error.get("data") if isinstance(error.get("data"), dict) else {}
            message = error.get("message") or data.get("message") or error.get("name") or error.get("type") or "error"
            self._error = _short(message)
            return {"kind": "error", "message": self._error}
        if etype == "retry":
            attempt = _int(event.get("attempt"))
            return {"kind": "warning", "message": f"provider request retry {attempt if attempt is not None else '?'}"}
        return {"kind": "progress"}  # step_start, reasoning, background_wait, future types

    def parse_output(self, stdout_tail: list[str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        text = self._last_text
        if text is None:
            for line in reversed(stdout_tail):
                event = json_event(line)
                part = event.get("part") if event and isinstance(event.get("part"), dict) else {}
                if event and event.get("type") == "text" and isinstance(part.get("text"), str):
                    text = part["text"][-4000:]
                    break
        prefix = f"OpenCode session {self.session_id}" if self.session_id else ""
        if self._error:
            out["provider_error"] = True
            prefix = f"{prefix}: error: {self._error}" if prefix else f"error: {self._error}"
        if prefix or text:
            out["summary"] = (f"{prefix}. {text}" if prefix and text else prefix or text or "")[:4000]
        if self.usage:
            out["usage"] = {"provider_reported": dict(self.usage)}
        return out
