"""Agent profiles (configured execution agents) and execution profiles (provider + fixed command template).

Storage: ``ACCT#<a>#ORCH`` / ``AGENTP#<id>`` and ``EXECP#<id>`` (versioned, optimistic concurrency).

Safety rules enforced here:

* The website never sends a command, argument list, flag or shell string. An execution profile names one of
  ``COMMAND_TEMPLATES[provider]`` and template-specific ``parameters`` validated against a fixed schema
  (``PARAMETER_SCHEMAS``); unknown keys anywhere are rejected (422). Permission-bypass options do not exist in
  the schema, and no parameter value may start with ``-`` (no flag injection).
* ``copilot_cli`` is unverified and needs ``acknowledge_unverified: true``.
* ``opencode`` (``opencode_run``) takes ``provider/model`` models (never the hosted ``opencode/*`` models), a
  built-in agent name, shell command patterns and web/edit switches; the host's local configuration still
  bounds every one of them (docs/orchestrator/opencode.md).
* The coding agent *runtime* (``provider`` / ``runtime``) is separate from the AI *model provider*
  (``model_provider``) and the ``model``; profiles without ``model_provider`` get a derived value.
* Environment variables are referenced by *name* only (``ENV_NAME_RE``), never values; ``ENV_DENYLIST`` names
  are refused.
* Repositories are ``owner/repo`` full names.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from activity.service import record_audit
from qa.common import (
    REPO_FULL_NAME_RE,
    Issues,
    body_object,
    check_expected,
    choice,
    expected_version,
    get_item,
    integer,
    load_all,
    string_list,
    text,
    versioned_update,
)
from qa.settings import plain
from shared import db
from shared.errors import conflict, not_found
from shared.ids import AGENT_ID_RE
from shared.responses import ok
from shared.validation import PROJECT_ID_RE

from . import keys
from .clock import now_iso
from .common import (
    AGENT_ROLES,
    BRANCH_STRATEGIES,
    COMMAND_TEMPLATES,
    COST_KINDS,
    ENV_DENYLIST,
    ENV_NAME_RE,
    MAX_LOG_BYTES_PER_ATTEMPT,
    MODEL_PROVIDERS,
    PROVIDERS,
    RUNTIME_PROVIDER,
    RUNTIMES,
    UNVERIFIED_PROVIDERS,
    check_id,
    derived_model_provider,
    is_id,
    new_id,
    runtime_for,
)

MAX_PROFILES = 200
MAX_DURATION_SECONDS = 86400
DEFAULT_DURATION_SECONDS = 3600
DEFAULT_OUTPUT_BYTES = 1024 * 1024
APPROVAL_POLICIES = ("always", "policy")
SANDBOX_MODES = ("read-only", "workspace-write")  # never danger-full-access
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,99}$")
TOOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}(?:\([A-Za-z0-9 _.:*/=@-]{1,120}\))?$")
CAPABILITY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+# -]{0,63}$")
OPENCODE_AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# Shell command patterns for OpenCode permissions: no shell metacharacters (; | & $ ` < > quotes, newlines).
SHELL_PATTERN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/=@*+,-]{0,199}$")

# Template → allowed parameter names. Nothing else can ever reach a command line.
PARAMETER_SCHEMAS: dict[str, frozenset[str]] = {
    "claude_code_print": frozenset({"model", "max_turns", "allowed_tools"}),
    "codex_exec": frozenset({"model", "sandbox"}),
    "copilot_prompt": frozenset({"model"}),
    "opencode_run": frozenset({"model", "agent", "shell_commands", "web_fetch", "web_search", "edit"}),
    "custom_local": frozenset(),
    "simulated_success": frozenset(),
    "simulated_failure": frozenset(),
    "simulated_slow": frozenset(),
    "simulated_crash": frozenset(),
}

EXEC_FIELDS = {
    "name",
    "provider",
    "command_template",
    "parameters",
    "env_allowlist",
    "max_duration_seconds",
    "max_output_bytes",
    "acknowledge_unverified",
    "max_cost_usd",  # v0.5.1 budgets (additive)
    "max_tokens",
    "cost_kind",
    "expected_version",
}
AGENT_FIELDS = {
    "name",
    "description",
    "project_ids",
    "host_id",
    "provider",
    "runtime",
    "model_provider",
    "execution_profile_id",
    "model",
    "role",
    "capabilities",
    "languages",
    "repositories",
    "max_duration_seconds",
    "max_concurrent",
    "max_cost_usd",
    "branch_strategy",
    "env_refs",
    "approval_policy",
    "reporting_agent_id",
    "enabled",
    "expected_version",
}


# ---------------------------------------------------------------- shared validators


def _unknown(payload: dict, allowed: set[str], issues: Issues) -> None:
    for key in payload:
        if key not in allowed:
            issues.add(str(key)[:64], "unknown field")


def env_names(payload: dict, name: str, issues: Issues) -> list[str] | None:
    values = string_list(payload, name, issues, max_items=50, max_length=64)
    if values is None:
        return None
    for idx, value in enumerate(values):
        if not ENV_NAME_RE.match(value):
            issues.add(f"{name}[{idx}]", "must be an environment variable name (A-Z, 0-9, _)")
            return None
        if value in ENV_DENYLIST:
            issues.add(f"{name}[{idx}]", "this variable can never be forwarded to an agent")
            return None
    return sorted(values)


def repositories(payload: dict, name: str, issues: Issues) -> list[str] | None:
    values = string_list(payload, name, issues, max_items=100, max_length=201)
    if values is None:
        return None
    for idx, value in enumerate(values):
        if not is_repository(value):
            issues.add(f"{name}[{idx}]", "must be a repository full name (owner/repo)")
            return None
    return values


def is_repository(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(REPO_FULL_NAME_RE.match(value))
        and not value.startswith(("-", "."))
        and ".." not in value
    )


def boolean(payload: dict, name: str, issues: Issues) -> bool | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, bool):
        issues.add(name, "must be true or false")
        return None
    return value


def _model(value: Any, name: str, issues: Issues) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not MODEL_RE.match(value.strip()):
        issues.add(name, "must be a model name (letters, digits, . _ : / @ -; not starting with -)")
        return None
    return value.strip()


def _opencode_model(model: str, name: str, issues: Issues) -> bool:
    """OpenCode models are ``provider/model``; the hosted ``opencode/*`` models (code leaves the host) are refused."""
    if "/" not in model:
        issues.add(name, "OpenCode models must be given as provider/model (for example anthropic/claude-sonnet-5-5)")
        return False
    if model.split("/", 1)[0] == "opencode":
        issues.add(name, "hosted opencode/* models are not allowed")
        return False
    return True


def validate_parameters(template: str | None, value: Any, issues: Issues) -> dict[str, Any]:
    """Validate parameters against the fixed schema of ``template``. Unknown keys → 422."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        issues.add("parameters", "must be an object")
        return {}
    allowed = PARAMETER_SCHEMAS.get(template or "", frozenset())
    out: dict[str, Any] = {}
    for key, raw in value.items():
        if key not in allowed:
            issues.add(f"parameters.{str(key)[:40]}", "not a parameter of this command template")
            continue
        if key == "model":
            model = _model(raw, "parameters.model", issues)
            if model and template == "opencode_run" and not _opencode_model(model, "parameters.model", issues):
                continue
            if model:
                out["model"] = model
        elif key == "agent":
            if not isinstance(raw, str) or not OPENCODE_AGENT_RE.match(raw):
                issues.add("parameters.agent", "must be an agent name such as build or plan")
            else:
                out["agent"] = raw
        elif key == "shell_commands":
            if not isinstance(raw, list) or len(raw) > 50:
                issues.add("parameters.shell_commands", "must be a list of at most 50 command patterns")
                continue
            commands: list[str] = []
            for idx, command in enumerate(raw):
                if not isinstance(command, str) or not SHELL_PATTERN_RE.match(command):
                    issues.add(f"parameters.shell_commands[{idx}]", "must be a command pattern such as 'git status *'")
                    break
                if command not in commands:
                    commands.append(command)
            else:
                out["shell_commands"] = commands
        elif key in ("web_fetch", "web_search", "edit"):
            if not isinstance(raw, bool):
                issues.add(f"parameters.{key}", "must be true or false")
            else:
                out[key] = raw
        elif key == "max_turns":
            if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 500:
                issues.add("parameters.max_turns", "must be an integer between 1 and 500")
            else:
                out["max_turns"] = raw
        elif key == "sandbox":
            if raw not in SANDBOX_MODES:
                issues.add("parameters.sandbox", "must be one of: " + ", ".join(SANDBOX_MODES))
            else:
                out["sandbox"] = raw
        elif key == "allowed_tools":
            if not isinstance(raw, list) or len(raw) > 50:
                issues.add("parameters.allowed_tools", "must be a list of at most 50 tool names")
                continue
            tools: list[str] = []
            for idx, tool in enumerate(raw):
                if not isinstance(tool, str) or not TOOL_RE.match(tool.strip()):
                    issues.add(f"parameters.allowed_tools[{idx}]", "must be a tool name such as Read or Bash(git:*)")
                    break
                if tool.strip() not in tools:
                    tools.append(tool.strip())
            else:
                out["allowed_tools"] = tools
    return out


# ---------------------------------------------------------------- execution profiles


def public_execution_profile(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "execution_profile_id": item["execution_profile_id"],
        "name": item.get("name"),
        "provider": item.get("provider"),
        "runtime": runtime_for(item.get("provider")),
        "command_template": item.get("command_template"),
        "parameters": plain(dict(item.get("parameters") or {})),
        "env_allowlist": list(item.get("env_allowlist") or []),
        "max_duration_seconds": int(item.get("max_duration_seconds", DEFAULT_DURATION_SECONDS)),
        "max_output_bytes": int(item.get("max_output_bytes", DEFAULT_OUTPUT_BYTES)),
        "acknowledge_unverified": bool(item.get("acknowledge_unverified", False)),
        "max_cost_usd": plain(item.get("max_cost_usd")),
        "max_tokens": plain(item.get("max_tokens")),
        "cost_kind": item.get("cost_kind"),
        "unverified": item.get("provider") in UNVERIFIED_PROVIDERS,
        "simulated": item.get("provider") == "simulated",
        "version": int(item.get("version", 1)),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
    }


def validate_execution_profile(payload: Any, current: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = body_object(payload)
    creating = current is None
    issues = Issues()
    _unknown(payload, EXEC_FIELDS, issues)
    out: dict[str, Any] = {}
    if creating or "name" in payload:
        out["name"] = text(payload, "name", 120, issues, required=True)
    provider = current.get("provider") if current else None
    if creating or "provider" in payload:
        provider = choice(payload, "provider", PROVIDERS, issues, required=True)
        out["provider"] = provider
    template = current.get("command_template") if current else None
    if creating or "command_template" in payload or "provider" in payload:
        template = payload.get("command_template", template)
        allowed = COMMAND_TEMPLATES.get(provider or "", ())
        if template not in allowed:
            issues.add("command_template", "must be one of: " + (", ".join(allowed) or "(choose a provider)"))
            template = None
        out["command_template"] = template
    if creating or "parameters" in payload or "command_template" in payload:
        params = payload.get("parameters", None if creating else (current or {}).get("parameters"))
        out["parameters"] = validate_parameters(template, plain(params), issues)
    if creating or "env_allowlist" in payload:
        out["env_allowlist"] = env_names(payload, "env_allowlist", issues) or []
    if creating or "max_duration_seconds" in payload:
        value = integer(payload, "max_duration_seconds", issues, minimum=60, maximum=MAX_DURATION_SECONDS)
        out["max_duration_seconds"] = value or DEFAULT_DURATION_SECONDS
    if creating or "max_output_bytes" in payload:
        value = integer(payload, "max_output_bytes", issues, minimum=1024, maximum=MAX_LOG_BYTES_PER_ATTEMPT)
        out["max_output_bytes"] = value or DEFAULT_OUTPUT_BYTES
    _budget_fields(payload, provider, out, issues)
    ack = boolean(payload, "acknowledge_unverified", issues)
    if ack is not None:
        out["acknowledge_unverified"] = ack
    effective_ack = ack if ack is not None else bool((current or {}).get("acknowledge_unverified"))
    if provider in UNVERIFIED_PROVIDERS and not effective_ack:
        issues.add(
            "acknowledge_unverified",
            "this provider's CLI behaviour is not verified; set acknowledge_unverified to true to use it",
        )
    if "expected_version" in payload:
        out["expected_version"] = expected_version(payload, issues)
    issues.raise_if_any()
    return out


def _budget_fields(payload: dict, provider: str | None, out: dict[str, Any], issues: Issues) -> None:
    """v0.5.1 budgets: per-job ``max_cost_usd`` / ``max_tokens`` and, for ``custom`` only, the cost kind the
    local command reports (``unknown`` when not configured). See docs/orchestrator/budgets.md."""
    if "max_cost_usd" in payload:
        value = payload.get("max_cost_usd")
        if value is None:
            out["max_cost_usd"] = None
        elif isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value <= 10000:
            issues.add("max_cost_usd", "must be null or a number between 0 and 10000")
        else:
            out["max_cost_usd"] = Decimal(str(round(float(value), 2)))
    if "max_tokens" in payload:
        value = payload.get("max_tokens")
        if value is None:
            out["max_tokens"] = None
        elif isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100_000_000:
            issues.add("max_tokens", "must be null or an integer between 1 and 100000000")
        else:
            out["max_tokens"] = value
    if "cost_kind" in payload:
        value = payload.get("cost_kind")
        if value is not None and value not in COST_KINDS:
            issues.add("cost_kind", "must be null or one of: " + ", ".join(COST_KINDS))
        elif value is not None and provider != "custom":
            issues.add("cost_kind", "can only be configured for the custom provider")
        else:
            out["cost_kind"] = value


def get_execution_profile(account_id: str, profile_id: str, *, consistent: bool = False) -> dict[str, Any]:
    check_id("execution_profile", profile_id, "Execution profile")
    item = get_item(keys.orch_partition(account_id), f"{keys.EXECP}{profile_id}", consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Execution profile not found.")
    return item


def list_execution_profiles(account_id: str) -> list[dict[str, Any]]:
    items = load_all(keys.orch_partition(account_id), keys.EXECP, maximum=MAX_PROFILES)
    return [i for i in items if i.get("account_id") == account_id]


def create_execution_profile(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    fields = validate_execution_profile(payload)
    fields.pop("expected_version", None)
    if len(list_execution_profiles(account_id)) >= MAX_PROFILES:
        raise conflict(f"An account can have at most {MAX_PROFILES} execution profiles.", "limit_reached")
    profile_id = new_id("execution_profile")
    at = now_iso()
    item = {
        "pk": keys.orch_partition(account_id),
        "sk": f"{keys.EXECP}{profile_id}",
        "account_id": account_id,
        "execution_profile_id": profile_id,
        "version": 1,
        "created_at": at,
        "updated_at": at,
        "created_by": actor[:200],
        **{k: v for k, v in fields.items() if v is not None},
    }
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    record_audit(
        account_id,
        actor,
        "execution.profile_created",
        "execution_profile",
        profile_id,
        {"provider": item["provider"], "command_template": item["command_template"]},
    )
    return public_execution_profile(item)


def update_execution_profile(account_id: str, profile_id: str, payload: Any, actor: str) -> dict[str, Any]:
    current = get_execution_profile(account_id, profile_id, consistent=True)
    fields = validate_execution_profile(payload, current)
    version = check_expected(current, fields.pop("expected_version", None), "execution profile")
    changed = {k: v for k, v in fields.items() if plain(current.get(k)) != v}
    if not changed:
        return public_execution_profile(current)
    versioned_update(
        keys.orch_partition(account_id),
        f"{keys.EXECP}{profile_id}",
        current_version=version,
        sets={**changed, "updated_at": now_iso(), "updated_by": actor[:200]},
        label="execution profile",
    )
    record_audit(
        account_id, actor, "execution.profile_updated", "execution_profile", profile_id, {"fields": sorted(changed)}
    )
    return public_execution_profile(get_execution_profile(account_id, profile_id, consistent=True))


# ---------------------------------------------------------------- agent profiles


def public_agent_profile(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "agent_profile_id": item["agent_profile_id"],
        "name": item.get("name"),
        "description": item.get("description"),
        "project_ids": list(item.get("project_ids") or []),
        "host_id": item.get("host_id"),
        "provider": item.get("provider"),
        "runtime": runtime_for(item.get("provider")),
        "model_provider": item.get("model_provider") or derived_model_provider(item.get("provider"), item.get("model")),
        "model_provider_source": "configured" if item.get("model_provider") else "derived",
        "execution_profile_id": item.get("execution_profile_id"),
        "model": item.get("model"),
        "role": item.get("role", "general_purpose"),
        "capabilities": list(item.get("capabilities") or []),
        "languages": list(item.get("languages") or []),
        "repositories": list(item.get("repositories") or []),
        "max_duration_seconds": int(item.get("max_duration_seconds", DEFAULT_DURATION_SECONDS)),
        "max_concurrent": int(item.get("max_concurrent", 1)),
        "max_cost_usd": plain(item.get("max_cost_usd")),
        "branch_strategy": item.get("branch_strategy", "task_branch"),
        "env_refs": list(item.get("env_refs") or []),
        "approval_policy": item.get("approval_policy", "always"),
        "reporting_agent_id": item.get("reporting_agent_id"),
        "enabled": bool(item.get("enabled", True)),
        "version": int(item.get("version", 1)),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
    }


def _project_ids(account_id: str, payload: dict, issues: Issues) -> list[str] | None:
    from qa.common import require_project

    values = string_list(payload, "project_ids", issues, max_items=50, max_length=40)
    if values is None:
        return None
    for idx, value in enumerate(values):
        if not PROJECT_ID_RE.match(value):
            issues.add(f"project_ids[{idx}]", "project not found")
            return None
        try:
            require_project(account_id, value)
        except Exception:
            issues.add(f"project_ids[{idx}]", "project not found")
            return None
    return values


def validate_agent_profile(account_id: str, payload: Any, current: dict[str, Any] | None = None) -> dict[str, Any]:
    from . import bridge

    payload = body_object(payload)
    creating = current is None
    issues = Issues()
    _unknown(payload, AGENT_FIELDS, issues)
    out: dict[str, Any] = {}
    if creating or "name" in payload:
        out["name"] = text(payload, "name", 120, issues, required=True)
    if "description" in payload:
        out["description"] = text(payload, "description", 2000, issues, multiline=True)
    if creating or "project_ids" in payload:
        out["project_ids"] = _project_ids(account_id, payload, issues) or []
    if "host_id" in payload:
        host_id = payload.get("host_id")
        if host_id in (None, ""):
            out["host_id"] = None
        elif not is_id("host", host_id) or bridge.get_host(account_id, host_id) is None:
            issues.add("host_id", "host not found")
        else:
            out["host_id"] = host_id
    provider = (current or {}).get("provider")
    runtime = payload.get("runtime")
    if runtime is not None and runtime not in RUNTIMES:
        issues.add("runtime", "must be one of: " + ", ".join(RUNTIMES))
        runtime = None
    if runtime is not None and "provider" not in payload:
        # ``runtime`` is the public name of the stored ``provider`` (coding agent runtime).
        provider = RUNTIME_PROVIDER[runtime]
        out["provider"] = provider
    elif creating or "provider" in payload:
        provider = choice(payload, "provider", PROVIDERS, issues, required=True)
        out["provider"] = provider
        if runtime is not None and provider and RUNTIME_PROVIDER[runtime] != provider:
            issues.add("runtime", "does not match provider (the coding agent runtime)")
    exec_id = (current or {}).get("execution_profile_id")
    if creating or "execution_profile_id" in payload:
        exec_id = payload.get("execution_profile_id")
        if exec_id in (None, ""):
            exec_id = None
            out["execution_profile_id"] = None
        elif not is_id("execution_profile", exec_id):
            issues.add("execution_profile_id", "execution profile not found")
            exec_id = None
        else:
            out["execution_profile_id"] = exec_id
    if exec_id and provider and (creating or "execution_profile_id" in payload or "provider" in payload):
        try:
            profile = get_execution_profile(account_id, exec_id)
        except Exception:
            issues.add("execution_profile_id", "execution profile not found")
        else:
            if profile.get("provider") != provider:
                issues.add("execution_profile_id", "execution profile uses a different provider")
    if "model" in payload:
        out["model"] = _model(payload.get("model"), "model", issues)
        if out["model"] and provider == "opencode" and not _opencode_model(out["model"], "model", issues):
            out["model"] = None
    if "model_provider" in payload:
        value = payload.get("model_provider")
        if value in (None, ""):
            out["model_provider"] = None
        elif value not in MODEL_PROVIDERS:
            issues.add("model_provider", "must be one of: " + ", ".join(MODEL_PROVIDERS))
        else:
            out["model_provider"] = value
    if provider == "opencode":
        model = out.get("model") if "model" in out else (current or {}).get("model")
        chosen = out.get("model_provider") if "model_provider" in out else (current or {}).get("model_provider")
        implied = derived_model_provider(provider, model)
        if chosen and implied and chosen != implied:
            issues.add("model_provider", f"does not match the model's provider ({implied})")
    if creating or "role" in payload:
        out["role"] = choice(payload, "role", AGENT_ROLES, issues, default="general_purpose")
    for name in ("capabilities", "languages"):
        if creating or name in payload:
            out[name] = string_list(payload, name, issues, max_items=50, max_length=64, pattern=CAPABILITY_RE) or []
    if creating or "repositories" in payload:
        out["repositories"] = repositories(payload, "repositories", issues) or []
    if creating or "max_duration_seconds" in payload:
        value = integer(payload, "max_duration_seconds", issues, minimum=60, maximum=MAX_DURATION_SECONDS)
        out["max_duration_seconds"] = value or DEFAULT_DURATION_SECONDS
    if creating or "max_concurrent" in payload:
        out["max_concurrent"] = integer(payload, "max_concurrent", issues, minimum=1, maximum=32) or 1
    if "max_cost_usd" in payload:
        value = payload.get("max_cost_usd")
        if value is None:
            out["max_cost_usd"] = None
        elif isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value <= 10000:
            issues.add("max_cost_usd", "must be a number between 0 and 10000")
        else:
            out["max_cost_usd"] = Decimal(str(round(float(value), 2)))
    if creating or "branch_strategy" in payload:
        out["branch_strategy"] = choice(payload, "branch_strategy", BRANCH_STRATEGIES, issues, default="task_branch")
    if creating or "env_refs" in payload:
        out["env_refs"] = env_names(payload, "env_refs", issues) or []
    if creating or "approval_policy" in payload:
        out["approval_policy"] = choice(payload, "approval_policy", APPROVAL_POLICIES, issues, default="always")
    if "reporting_agent_id" in payload:
        value = payload.get("reporting_agent_id")
        if value in (None, ""):
            out["reporting_agent_id"] = None
        elif not isinstance(value, str) or not AGENT_ID_RE.match(value):
            issues.add("reporting_agent_id", "must be a monitoring agent id (agt_…)")
        else:
            out["reporting_agent_id"] = value
    enabled = boolean(payload, "enabled", issues)
    if enabled is not None or creating:
        out["enabled"] = True if enabled is None else enabled
    if "expected_version" in payload:
        out["expected_version"] = expected_version(payload, issues)
    issues.raise_if_any()
    return out


def get_agent_profile(account_id: str, profile_id: str, *, consistent: bool = False) -> dict[str, Any]:
    check_id("agent_profile", profile_id, "Agent profile")
    item = get_item(keys.orch_partition(account_id), f"{keys.AGENTP}{profile_id}", consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Agent profile not found.")
    return item


def find_agent_profile(account_id: str, profile_id: str) -> dict[str, Any] | None:
    try:
        return get_agent_profile(account_id, profile_id, consistent=True)
    except Exception:
        return None


def find_execution_profile(account_id: str, profile_id: str | None) -> dict[str, Any] | None:
    if not profile_id:
        return None
    try:
        return get_execution_profile(account_id, profile_id, consistent=True)
    except Exception:
        return None


def list_agent_profiles(account_id: str) -> list[dict[str, Any]]:
    items = load_all(keys.orch_partition(account_id), keys.AGENTP, maximum=MAX_PROFILES)
    return [i for i in items if i.get("account_id") == account_id]


def create_agent_profile(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    fields = validate_agent_profile(account_id, payload)
    fields.pop("expected_version", None)
    if len(list_agent_profiles(account_id)) >= MAX_PROFILES:
        raise conflict(f"An account can have at most {MAX_PROFILES} agent profiles.", "limit_reached")
    profile_id = new_id("agent_profile")
    at = now_iso()
    item = {
        "pk": keys.orch_partition(account_id),
        "sk": f"{keys.AGENTP}{profile_id}",
        "account_id": account_id,
        "agent_profile_id": profile_id,
        "version": 1,
        "created_at": at,
        "updated_at": at,
        "created_by": actor[:200],
        **{k: v for k, v in fields.items() if v is not None},
    }
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    record_audit(
        account_id,
        actor,
        "execution.agent_profile_created",
        "agent_profile",
        profile_id,
        {"provider": item["provider"]},
    )
    return public_agent_profile(item)


def update_agent_profile(account_id: str, profile_id: str, payload: Any, actor: str) -> dict[str, Any]:
    current = get_agent_profile(account_id, profile_id, consistent=True)
    fields = validate_agent_profile(account_id, payload, current)
    version = check_expected(current, fields.pop("expected_version", None), "agent profile")
    changed = {k: v for k, v in fields.items() if plain(current.get(k)) != plain(v)}
    if not changed:
        return public_agent_profile(current)
    sets = {k: v for k, v in changed.items() if v is not None}
    removes = [k for k, v in changed.items() if v is None]
    versioned_update(
        keys.orch_partition(account_id),
        f"{keys.AGENTP}{profile_id}",
        current_version=version,
        sets={**sets, "updated_at": now_iso(), "updated_by": actor[:200]},
        removes=removes,
        label="agent profile",
    )
    record_audit(
        account_id, actor, "execution.agent_profile_updated", "agent_profile", profile_id, {"fields": sorted(changed)}
    )
    return public_agent_profile(get_agent_profile(account_id, profile_id, consistent=True))


# ---------------------------------------------------------------- routes


def list_agent_profiles_route(ctx):
    project_id = (ctx.params.get("project_id") or "").strip()
    provider = (ctx.params.get("provider") or "").strip()
    items = [public_agent_profile(i) for i in list_agent_profiles(ctx.account_id)]
    if project_id:
        items = [i for i in items if project_id in i["project_ids"]]
    if provider:
        items = [i for i in items if provider in (i["provider"], i["runtime"])]
    model_provider = (ctx.params.get("model_provider") or "").strip()
    if model_provider:
        items = [i for i in items if i["model_provider"] == model_provider]
    if ctx.params.get("enabled") in ("true", "false"):
        items = [i for i in items if i["enabled"] == (ctx.params["enabled"] == "true")]
    items.sort(key=lambda i: ((i["name"] or "").lower(), i["agent_profile_id"]))
    return ok({"items": items})


def create_agent_profile_route(ctx):
    ctx.require_active()
    return ok(create_agent_profile(ctx.account_id, ctx.json_body(), ctx.actor), status=201)


def get_agent_profile_route(ctx):
    return ok(public_agent_profile(get_agent_profile(ctx.account_id, ctx.path("agentProfileId"))))


def update_agent_profile_route(ctx):
    ctx.require_active()
    return ok(update_agent_profile(ctx.account_id, ctx.path("agentProfileId"), ctx.json_body(), ctx.actor))


def list_execution_profiles_route(ctx):
    items = [public_execution_profile(i) for i in list_execution_profiles(ctx.account_id)]
    items.sort(key=lambda i: ((i["name"] or "").lower(), i["execution_profile_id"]))
    return ok({"items": items})


def create_execution_profile_route(ctx):
    ctx.require_active()
    return ok(create_execution_profile(ctx.account_id, ctx.json_body(), ctx.actor), status=201)


def get_execution_profile_route(ctx):
    return ok(public_execution_profile(get_execution_profile(ctx.account_id, ctx.path("executionProfileId"))))


def update_execution_profile_route(ctx):
    ctx.require_active()
    return ok(update_execution_profile(ctx.account_id, ctx.path("executionProfileId"), ctx.json_body(), ctx.actor))


ROUTES: dict = {
    "GET /v1/agent-profiles": list_agent_profiles_route,
    "POST /v1/agent-profiles": create_agent_profile_route,
    "GET /v1/agent-profiles/{agentProfileId}": get_agent_profile_route,
    "PATCH /v1/agent-profiles/{agentProfileId}": update_agent_profile_route,
    "GET /v1/execution-profiles": list_execution_profiles_route,
    "POST /v1/execution-profiles": create_execution_profile_route,
    "GET /v1/execution-profiles/{executionProfileId}": get_execution_profile_route,
    "PATCH /v1/execution-profiles/{executionProfileId}": update_execution_profile_route,
}
