"""Validation of host facts (register / heartbeat) sent by the Orchestrator.

Only the documented fields are accepted; anything else (usernames, home paths, environment
variables, file listings, IP addresses) is rejected with 422 rather than stored.

``resource_enforcement`` (v0.5.1, additive) maps the known local limits to an enforcement status; limit names
or statuses this server does not know are dropped (never 422), so newer hosts keep working.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from execution.common import ARCHITECTURES, OPERATING_SYSTEMS, OPERATION_MODES, PROVIDERS, is_id
from qa import common as qc
from qa.common import TAG_RE, Issues
from shared.logs import redact
from shared.timeutil import iso, parse_iso
from shared.validation import HOSTNAME_RE

MIN_ORCHESTRATOR_VERSION = "0.5.0"
VERSION_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}(?:[-+][0-9A-Za-z.-]{1,32})?$")
MAX_CONCURRENT_LIMIT = 32
MAX_PROVIDERS = 10
MAX_TAGS = 20
MAX_RUNNING_JOBS = 64
MAX_AGENTS = 50
MAX_CONFLICTS = 20
MAX_ERRORS = 20
CONFLICT_KINDS = ("tmux_session", "process")
AGENT_STATES = ("idle", "busy", "unavailable")
RESOURCE_LIMITS = (
    "max_concurrent_jobs",
    "cpu",
    "memory",
    "process_count",
    "min_disk_free",
    "max_duration",
    "max_log_bytes",
    "max_artifact_bytes",
)
ENFORCEMENT_STATUSES = ("enforced", "unsupported", "unavailable", "not_configured")
ISOLATION_MODES = ("systemd_scope", "rlimit", "none")
_SECRET_RES = (
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})"),
)
SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
VERSION_TOKEN_RE = re.compile(r"\d+(?:\.\d+)+(?:-[0-9A-Za-z.]+)?")

FACT_FIELDS = {
    "hostname",
    "display_name",
    "os",
    "os_version",
    "architecture",
    "cpu_count",
    "memory_mb",
    "disk_total_mb",
    "disk_free_mb",
    "orchestrator_version",
    "providers",
    "operation_mode",
    "local_execution_enabled",
    "max_concurrent",
    "tags",
    "resource_enforcement",
    "isolation",
}
HEARTBEAT_FIELDS = FACT_FIELDS | {
    "cpu_percent",
    "memory_percent",
    "disk_percent",
    "running_jobs",
    "agents",
    "conflicts",
    "errors",
}
INT_FACTS = {
    "cpu_count": (1, 4096),
    "memory_mb": (0, 1 << 32),
    "disk_total_mb": (0, 1 << 40),
    "disk_free_mb": (0, 1 << 40),
}


def scrub(text: str) -> str:
    """Defence in depth: the host already redacts, the server re-applies redaction of secrets."""
    out = redact(text)
    for pattern in _SECRET_RES:
        out = pattern.sub("[REDACTED]", out)
    return out


def version_tuple(value: Any) -> tuple[int, int, int] | None:
    if not isinstance(value, str) or not VERSION_RE.match(value):
        return None
    core = re.split(r"[-+]", value, maxsplit=1)[0]
    major, minor, patch = (int(p) for p in core.split("."))
    return (major, minor, patch)


def version_compatible(value: Any) -> bool:
    found = version_tuple(value)
    minimum = version_tuple(MIN_ORCHESTRATOR_VERSION)
    return found is not None and minimum is not None and found >= minimum


def _percent(payload: dict[str, Any], name: str, issues: Issues) -> Decimal | None:
    value = payload.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 100:
        issues.add(name, "must be a number between 0 and 100")
        return None
    return Decimal(str(round(float(value), 1)))


def _bool(payload: dict[str, Any], name: str, issues: Issues) -> bool | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, bool):
        issues.add(name, "must be a boolean")
        return None
    return value


def _objects(payload: dict[str, Any], name: str, limit: int, issues: Issues) -> list[dict[str, Any]] | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(v, dict) for v in value):
        issues.add(name, f"must be a list of at most {limit} objects")
        return None
    return value


def _provider_version(value: Any) -> str | bool | None:
    """A provider version token. Hosts may report a CLI's raw ``--version`` line (``"2.1.0 (Claude Code)"``):
    the version token is kept and anything else is dropped (``None``). ``False`` only for a non-string."""
    if value is None:
        return None
    if not isinstance(value, str):
        return False
    if SAFE_TOKEN_RE.match(value):
        return value
    match = VERSION_TOKEN_RE.search(value[:200])
    return match.group(0)[:64] if match else None


# Provider capability facts (v0.5.1, additive). Known keys are validated; unknown keys and invalid values are
# dropped (never stored, never a 422) so newer hosts keep working against this server.
CAPABILITY_ENUMS: dict[str, tuple[str, ...]] = {
    "auth_status": ("authenticated", "unauthenticated", "unknown"),
    "cost_enforcement": ("provider_reported", "estimated", "subscription", "unknown"),
    "usage_reporting": ("tokens_and_cost", "tokens", "none", "unknown"),
    "cancellation": ("process_group", "none"),
    "resource_isolation": ("provider_sandbox", "none"),
}
CAPABILITY_BOOLS = (
    "installed",
    "enabled",
    "verified",
    "execution_available",
    "live_usage",
    # v0.6 (OpenCode): runtime version is supported, and whether the runtime caps spending natively.
    "compatible",
    "native_budget",
)
CAPABILITY_ENUMS.update(
    {
        "runtime_flavor": ("v1", "v2", "unknown"),
        "lockdown": ("full", "reduced", "unavailable"),
        "budget_enforcement": ("native", "orchestrator", "none"),
        "cost_source": ("provider_reported", "catalog_estimate", "none", "unknown"),
    }
)
MAX_UNSUPPORTED_CONTROLS = 20


def _capabilities(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    out: dict[str, Any] = {}
    for key, allowed in CAPABILITY_ENUMS.items():
        if value.get(key) in allowed:
            out[key] = value[key]
    for key in CAPABILITY_BOOLS:
        if isinstance(value.get(key), bool):
            out[key] = value[key]
    version = _provider_version(value.get("version"))
    if isinstance(version, str):
        out["version"] = version
    controls = value.get("unsupported_controls")
    if isinstance(controls, list):
        out["unsupported_controls"] = [
            c for c in controls[:MAX_UNSUPPORTED_CONTROLS] if isinstance(c, str) and SAFE_TOKEN_RE.match(c)
        ]
    return out or None


def _providers(payload: dict[str, Any], issues: Issues) -> list[dict[str, Any]] | None:
    entries = _objects(payload, "providers", MAX_PROVIDERS, issues)
    if entries is None:
        return None
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(entries):
        field = f"providers[{idx}]"
        if set(entry) - {"provider", "available", "version", "authenticated", "capabilities"}:
            issues.add(field, "unknown field")
            continue
        if entry.get("provider") not in PROVIDERS:
            issues.add(f"{field}.provider", "must be one of: " + ", ".join(PROVIDERS))
            continue
        if not isinstance(entry.get("available"), bool):
            issues.add(f"{field}.available", "must be a boolean")
            continue
        version = _provider_version(entry.get("version"))
        if version is False:
            issues.add(f"{field}.version", "must be a short version string")
            continue
        authenticated = entry.get("authenticated")
        if authenticated is not None and not isinstance(authenticated, bool):
            issues.add(f"{field}.authenticated", "must be true, false or null")
            continue
        if any(p["provider"] == entry["provider"] for p in out):
            continue
        provider = {
            "provider": entry["provider"],
            "available": entry["available"],
            "version": version,
            "authenticated": authenticated,
        }
        capabilities = _capabilities(entry.get("capabilities"))
        if capabilities:
            provider["capabilities"] = capabilities
        out.append(provider)
    return out


def _facts(payload: dict[str, Any], issues: Issues, *, required: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    hostname = payload.get("hostname")
    if hostname is not None or required:
        if not isinstance(hostname, str) or not HOSTNAME_RE.match(hostname.strip()):
            issues.add("hostname", "must be a valid host name")
        else:
            out["hostname"] = hostname.strip()
    display = qc.text(payload, "display_name", 100, issues)
    if display:
        out["display_name"] = display
    os_name = payload.get("os")
    if os_name is not None or required:
        if os_name not in OPERATING_SYSTEMS:
            issues.add("os", "must be one of: " + ", ".join(OPERATING_SYSTEMS))
        else:
            out["os"] = os_name
    os_version = qc.text(payload, "os_version", 100, issues)
    if os_version:
        out["os_version"] = os_version
    arch = payload.get("architecture")
    if arch is not None:
        if arch not in ARCHITECTURES:
            issues.add("architecture", "must be one of: " + ", ".join(ARCHITECTURES))
        else:
            out["architecture"] = arch
    for name, (low, high) in INT_FACTS.items():
        value = qc.integer(payload, name, issues, minimum=low, maximum=high)
        if value is not None:
            out[name] = value
    version = payload.get("orchestrator_version")
    if version is not None or required:
        if version_tuple(version) is None:
            issues.add("orchestrator_version", "must be a semantic version such as 0.5.0")
        else:
            out["orchestrator_version"] = version
    providers = _providers(payload, issues)
    if providers is not None:
        out["providers"] = providers
    mode = payload.get("operation_mode")
    if mode is not None:
        if mode not in OPERATION_MODES:
            issues.add("operation_mode", "must be one of: " + ", ".join(OPERATION_MODES))
        else:
            out["operation_mode"] = mode
    local = _bool(payload, "local_execution_enabled", issues)
    if local is not None:
        out["local_execution_enabled"] = local
    max_concurrent = qc.integer(payload, "max_concurrent", issues, minimum=1, maximum=MAX_CONCURRENT_LIMIT)
    if max_concurrent is not None:
        out["reported_max_concurrent"] = max_concurrent
    tags = qc.string_list(payload, "tags", issues, max_items=MAX_TAGS, max_length=64, pattern=TAG_RE)
    if tags is not None:
        out["reported_tags"] = tags
    enforcement = _resource_enforcement(payload, issues)
    if enforcement is not None:
        out["resource_enforcement"] = enforcement
    isolation = payload.get("isolation")
    if isolation is not None:
        # An isolation mode this server does not know yet is stored as "none" rather than rejected.
        out["isolation"] = isolation if isolation in ISOLATION_MODES else "none"
    return out


def _resource_enforcement(payload: dict[str, Any], issues: Issues) -> dict[str, str] | None:
    """Known limits with a known status only; unknown keys/statuses are ignored, a non-object is a 422."""
    value = payload.get("resource_enforcement")
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.add("resource_enforcement", "must be an object of limit -> status")
        return None
    return {
        name: value[name]
        for name in RESOURCE_LIMITS
        if isinstance(value.get(name), str) and value[name] in ENFORCEMENT_STATUSES
    }


def validate_registration(payload: Any) -> dict[str, Any]:
    payload = qc.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in FACT_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    out = _facts(payload, issues, required=True)
    issues.raise_if_any()
    return out


def validate_heartbeat(payload: Any) -> dict[str, Any]:
    payload = qc.body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in HEARTBEAT_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    out = _facts(payload, issues, required=False)
    for name in ("cpu_percent", "memory_percent", "disk_percent"):
        value = _percent(payload, name, issues)
        if value is not None:
            out[name] = value

    running: list[dict[str, Any]] = []
    for idx, entry in enumerate(_objects(payload, "running_jobs", MAX_RUNNING_JOBS, issues) or []):
        field = f"running_jobs[{idx}]"
        if not is_id("job", entry.get("job_id")):
            issues.add(f"{field}.job_id", "must be a job id")
            continue
        attempt, fence = entry.get("attempt"), entry.get("fence")
        if attempt is not None and (isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 0):
            issues.add(f"{field}.attempt", "must be a non-negative integer")
            continue
        if fence is not None and (isinstance(fence, bool) or not isinstance(fence, int) or fence < 0):
            issues.add(f"{field}.fence", "must be a non-negative integer")
            continue
        lease_id, stage = entry.get("lease_id"), entry.get("stage")
        if lease_id is not None and (not isinstance(lease_id, str) or not SAFE_TOKEN_RE.match(lease_id)):
            issues.add(f"{field}.lease_id", "has an invalid format")
            continue
        if stage is not None and (not isinstance(stage, str) or not SAFE_TOKEN_RE.match(stage)):
            issues.add(f"{field}.stage", "has an invalid format")
            continue
        running.append(
            {
                k: v
                for k, v in {
                    "job_id": entry["job_id"],
                    "attempt": attempt,
                    "lease_id": lease_id,
                    "fence": fence,
                    "stage": stage,
                }.items()
                if v is not None
            }
        )
    out["running_jobs"] = running

    if "agents" in payload:
        agents: list[dict[str, Any]] = []
        for idx, entry in enumerate(_objects(payload, "agents", MAX_AGENTS, issues) or []):
            if not is_id("agent_profile", entry.get("agent_profile_id")) or entry.get("state") not in AGENT_STATES:
                issues.add(f"agents[{idx}]", "must be {agent_profile_id, state: idle|busy|unavailable}")
                continue
            agents.append({"agent_profile_id": entry["agent_profile_id"], "state": entry["state"]})
        out["agents"] = agents
    if "conflicts" in payload:
        conflicts: list[dict[str, Any]] = []
        for idx, entry in enumerate(_objects(payload, "conflicts", MAX_CONFLICTS, issues) or []):
            sub = Issues()
            description = qc.text(entry, "description", 300, sub, required=True)
            if entry.get("kind") not in CONFLICT_KINDS or sub:
                issues.add(f"conflicts[{idx}]", "must be {kind: tmux_session|process, description (≤300)}")
                continue
            conflicts.append({"kind": entry["kind"], "description": scrub(description or "")})
        out["conflicts"] = conflicts
    if "errors" in payload:
        errors: list[dict[str, Any]] = []
        for idx, entry in enumerate(_objects(payload, "errors", MAX_ERRORS, issues) or []):
            sub = Issues()
            message = qc.text(entry, "message", 500, sub, required=True)
            try:
                at = iso(parse_iso(entry.get("at")))
            except (ValueError, TypeError):
                at = None
            if sub or at is None:
                issues.add(f"errors[{idx}]", "must be {at: ISO-8601, message (≤500)}")
                continue
            errors.append({"at": at, "message": scrub(message or "")})
        out["errors"] = errors
    issues.raise_if_any()
    return out
