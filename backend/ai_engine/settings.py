"""Per-account AI configuration in the shared platform table (``pk = ACCT#<account_id>#AI``).

==========  ===========================================================================================================
sk          item
==========  ===========================================================================================================
SETTINGS    enabled, operating mode, allowed/default/fallback providers, data-handling acknowledgements, non-secret
            provider options, retention, concurrency cap, scheduled-AI opt-in (versioned)
ROUTES      route-class chains, per-feature and per-project overrides, owner-added models and prices (versioned)
BUDGET      AI spending limits: daily/monthly account, per-request, per-feature/provider/project (versioned)
CRED#<p>    credential *metadata* only (configured, updated_at/by); the secret lives in Secrets Manager
==========  ===========================================================================================================

Every write is optimistic-versioned (conditional on the stored version) and audited. Defaults are production-safe:
AI disabled, advisory mode, no provider allowed, no budget (paid providers refuse to run without one).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from botocore.exceptions import ClientError

from ai_api.config import get_ai_settings
from ai_engine import catalog
from shared import db
from shared.errors import ApiError, bad_request, conflict, validation_error
from shared.timeutil import now_iso

MODES = ("advisory", "assisted", "policy")
SETTINGS_SK = "SETTINGS"
ROUTES_SK = "ROUTES"
BUDGET_SK = "BUDGET"
CRED_PREFIX = "CRED#"
MAX_CHAIN = 4
MAX_OVERRIDES = 50
MAX_CUSTOM_MODELS = 50
MAX_MONEY = Decimal("100000")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,127}$")
FEATURE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
PROJECT_RE = re.compile(r"^prj_[0-9a-z]{26}$")
_Q = Decimal("0.000001")

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "mode": "advisory",
    "allowed_providers": [],
    "default_provider": None,
    "fallback_providers": [],
    "data_handling": {},
    "provider_options": {},
    "prompt_retention_days": 30,
    "run_retention_days": 90,
    "max_concurrent_runs": 3,
    "scheduled_enabled": False,
}
DEFAULT_ROUTES: dict[str, Any] = {"classes": {}, "features": {}, "projects": {}, "models": [], "prices": []}
DEFAULT_BUDGET: dict[str, Any] = {
    "daily_limit_usd": None,
    "monthly_limit_usd": None,
    "per_request_max_usd": Decimal("1"),
    "per_request_max_tokens": 200000,
    "warning_thresholds": [50, 80, 100],
    "feature_limits": {},
    "provider_limits": {},
    "project_limits": {},
}
READ_ONLY = ("version", "updated_at", "updated_by")
PROVIDER_OPTION_KEYS: dict[str, dict[str, type]] = {
    "bedrock": {"allow_global_profiles": bool},
    "openai": {"organization": str, "project": str},
    "anthropic": {"api_version": str},
    "gemini": {"paid_tier_confirmed": bool},
    "azure_openai": {"endpoint": str},
    "openai_compatible": {"base_url": str, "auth_style": str, "json_schema": bool, "local": bool},
    "simulated": {},
}


def partition(account_id: str) -> str:
    return f"ACCT#{account_id}#AI"


# ---------------------------------------------------------------- helpers


def money(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = Decimal(str(value)).quantize(_Q)
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() else None


def plain(value: Any) -> Any:
    """DynamoDB values -> JSON-friendly (Decimal -> int/float)."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def _load(account_id: str, sk: str) -> dict[str, Any] | None:
    item = db.platform_table().get_item(Key={"pk": partition(account_id), "sk": sk}, ConsistentRead=True).get("Item")
    if item and item.get("account_id") not in (None, account_id):  # defence in depth: never another tenant's item
        return None
    return item


def _merged(defaults: dict[str, Any], item: dict[str, Any] | None) -> dict[str, Any]:
    out = {k: (v.copy() if isinstance(v, dict | list) else v) for k, v in defaults.items()}
    for key in (*defaults, *READ_ONLY):
        if item and key in item:
            out[key] = item[key]
    out.setdefault("version", 0)
    return out


def _save(account_id: str, sk: str, values: dict[str, Any], version: int, actor: str) -> dict[str, Any]:
    item = {
        "pk": partition(account_id),
        "sk": sk,
        "account_id": account_id,
        **{k: v for k, v in values.items() if k not in READ_ONLY},
        "version": version + 1,
        "updated_at": now_iso(),
        "updated_by": str(actor)[:200],
    }
    try:
        db.platform_table().put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(sk) OR #v = :v",
            ExpressionAttributeNames={"#v": "version"},
            ExpressionAttributeValues={":v": version},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                "The AI configuration was changed concurrently. Reload and retry.", "version_conflict"
            ) from exc
        raise
    return item


def _require_object(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise bad_request("The request body must be a JSON object.")
    return payload


def _check_version(payload: dict[str, Any], current: int) -> None:
    if "version" in payload and payload["version"] != current:
        raise conflict("The AI configuration was changed since you loaded it. Reload and retry.", "version_conflict")


def _audit(account_id: str, actor: str, action: str, target: str, details: dict[str, Any]) -> None:
    from activity.service import record_audit

    record_audit(account_id, actor, action, "ai_config", target, details)


def _bool(payload: dict, name: str, issues: list) -> bool | None:
    value = payload.get(name)
    if not isinstance(value, bool):
        issues.append({"field": name, "message": "must be true or false"})
        return None
    return value


def _int(payload: dict, name: str, low: int, high: int, issues: list) -> int | None:
    value = payload.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        issues.append({"field": name, "message": f"must be an integer between {low} and {high}"})
        return None
    return value


def _providers(value: Any, name: str, issues: list) -> list[str] | None:
    if not isinstance(value, list) or len(value) > len(catalog.PROVIDERS):
        issues.append({"field": name, "message": "must be a list of provider names"})
        return None
    bad = [p for p in value if p not in catalog.PROVIDERS]
    if bad:
        issues.append({"field": name, "message": f"unknown provider(s): {', '.join(map(str, bad[:5]))}"})
        return None
    return list(dict.fromkeys(value))


def _limit(value: Any, name: str, issues: list) -> Decimal | None:
    if value is None:
        return None
    amount = money(value)
    if amount is None or amount < 0 or amount > MAX_MONEY:
        issues.append({"field": name, "message": f"must be null or an amount between 0 and {MAX_MONEY}"})
        return None
    return amount


# ---------------------------------------------------------------- settings


def platform_enabled() -> bool:
    return get_ai_settings().enabled


def get_settings(account_id: str) -> dict[str, Any]:
    """Effective account AI settings (defaults merged). ``effective_enabled`` includes the platform flag."""
    out = _merged(DEFAULT_SETTINGS, _load(account_id, SETTINGS_SK))
    out["platform_enabled"] = platform_enabled()
    out["effective_enabled"] = bool(out["enabled"]) and out["platform_enabled"]
    return out


def public_settings(account_id: str) -> dict[str, Any]:
    s = plain(get_settings(account_id))
    s["mode_note"] = (
        "Advisory: AI only analyses and recommends. Assisted: AI drafts recommendations for one-click review. "
        "Policy: AI may auto-create recommendations under explicit owner policies. In every mode, AI never executes "
        "anything; approvals, WIP limits, budgets and the emergency stop still apply."
    )
    return s


def _provider_options(value: Any, issues: list) -> dict[str, Any] | None:
    from ai_engine import http
    from ai_engine.providers.azure_openai import validate_endpoint

    if not isinstance(value, dict):
        issues.append({"field": "provider_options", "message": "must be an object keyed by provider"})
        return None
    out: dict[str, Any] = {}
    for provider, options in value.items():
        allowed = PROVIDER_OPTION_KEYS.get(provider)
        if allowed is None or not isinstance(options, dict):
            issues.append({"field": f"provider_options.{provider}", "message": "unknown provider or not an object"})
            continue
        clean: dict[str, Any] = {}
        for key, val in options.items():
            kind = allowed.get(key)
            if kind is None or not isinstance(val, kind) or (kind is str and len(val) > 300):
                issues.append({"field": f"provider_options.{provider}.{key}", "message": "unknown option or bad value"})
                continue
            clean[key] = val.strip() if isinstance(val, str) else val
        try:
            if provider == "azure_openai" and "endpoint" in clean:
                clean["endpoint"] = validate_endpoint(clean["endpoint"])
            if provider == "openai_compatible" and "base_url" in clean:
                clean["base_url"] = http.check_url(clean["base_url"], allow_local=bool(clean.get("local")))
        except http.UnsafeEndpoint as exc:
            issues.append({"field": f"provider_options.{provider}", "message": str(exc)})
        if provider == "openai_compatible" and clean.get("auth_style", "bearer") not in ("bearer", "api-key", "none"):
            issues.append({"field": "provider_options.openai_compatible.auth_style", "message": "bearer|api-key|none"})
        if (
            provider == "anthropic"
            and "api_version" in clean
            and not re.match(r"^\d{4}-\d{2}-\d{2}$", clean["api_version"])
        ):
            issues.append({"field": "provider_options.anthropic.api_version", "message": "must be YYYY-MM-DD"})
        out[provider] = clean
    return out


def update_settings(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = _require_object(payload)
    stored = _load(account_id, SETTINGS_SK)
    current = _merged(DEFAULT_SETTINGS, stored)
    _check_version(payload, int(current["version"]))
    allowed_keys = set(DEFAULT_SETTINGS) - {"data_handling"} | {"version", "acknowledge_data_handling"}
    issues: list[dict[str, str]] = [
        {"field": str(k)[:64], "message": "unknown field"} for k in payload if k not in allowed_keys
    ]
    values = dict(current)
    if "enabled" in payload:
        values["enabled"] = _bool(payload, "enabled", issues)
    if "scheduled_enabled" in payload:
        values["scheduled_enabled"] = _bool(payload, "scheduled_enabled", issues)
    if "mode" in payload:
        if payload["mode"] not in MODES:
            issues.append({"field": "mode", "message": f"must be one of {', '.join(MODES)}"})
        values["mode"] = payload["mode"]
    for name in ("allowed_providers", "fallback_providers"):
        if name in payload:
            values[name] = _providers(payload[name], name, issues)
    if "default_provider" in payload:
        value = payload["default_provider"]
        if value is not None and value not in catalog.PROVIDERS:
            issues.append({"field": "default_provider", "message": "unknown provider"})
        values["default_provider"] = value
    if "provider_options" in payload:
        options = _provider_options(payload["provider_options"], issues)
        if options is not None:
            values["provider_options"] = {**(current.get("provider_options") or {}), **options}
    for name, low, high in (
        ("prompt_retention_days", 1, 365),
        ("run_retention_days", 7, 730),
        ("max_concurrent_runs", 1, 20),
    ):
        if name in payload:
            values[name] = _int(payload, name, low, high, issues)
    acks = dict(current.get("data_handling") or {})
    if "acknowledge_data_handling" in payload:
        names = _providers(payload["acknowledge_data_handling"], "acknowledge_data_handling", issues) or []
        for provider in names:
            acks[provider] = {"acknowledged_at": now_iso(), "acknowledged_by": str(actor)[:200]}
    values["data_handling"] = acks
    if issues:
        raise validation_error(issues)
    allowed = values.get("allowed_providers") or []
    if values.get("default_provider") and values["default_provider"] not in allowed:
        raise validation_error([{"field": "default_provider", "message": "must be one of allowed_providers"}])
    stray = [p for p in values.get("fallback_providers") or [] if p not in allowed]
    if stray:
        raise validation_error([{"field": "fallback_providers", "message": "fallback providers must be allowed"}])
    unacked = [p for p in allowed if p != "simulated" and p not in acks]
    if unacked:
        raise validation_error(
            [
                {
                    "field": "allowed_providers",
                    "message": "acknowledge the data handling of each paid provider first "
                    f"(acknowledge_data_handling): {', '.join(unacked)}",
                }
            ]
        )
    item = _save(account_id, SETTINGS_SK, {k: values[k] for k in DEFAULT_SETTINGS}, int(current["version"]), actor)
    changed = sorted(k for k in DEFAULT_SETTINGS if plain(current.get(k)) != plain(values.get(k)))
    _audit(account_id, actor, "ai.settings.updated", "settings", {"changed": changed})
    return public_settings(account_id) | {"version": int(item["version"])}


# ---------------------------------------------------------------- routes


def get_routes(account_id: str) -> dict[str, Any]:
    return _merged(DEFAULT_ROUTES, _load(account_id, ROUTES_SK))


def _chain(value: Any, field: str, issues: list) -> list[dict[str, str]] | None:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_CHAIN:
        issues.append({"field": field, "message": f"must be a list of 1..{MAX_CHAIN} {{provider, model}} entries"})
        return None
    out = []
    for idx, entry in enumerate(value):
        if (
            not isinstance(entry, dict)
            or set(entry) - {"provider", "model"}
            or entry.get("provider") not in catalog.PROVIDERS
            or not isinstance(entry.get("model"), str)
            or not MODEL_ID_RE.match(entry["model"])
        ):
            issues.append({"field": f"{field}[{idx}]", "message": "needs a known provider and a valid model id"})
            continue
        out.append({"provider": entry["provider"], "model": entry["model"]})
    return out


def _custom_model(entry: Any, idx: int, issues: list) -> dict[str, Any] | None:
    field = f"models[{idx}]"
    allowed = {"provider", "model_id", "label", "context_window", "max_output_tokens", "capabilities", "price_ref"}
    allowed |= {"source_url", "read_date"}
    if not isinstance(entry, dict) or set(entry) - allowed:
        issues.append({"field": field, "message": f"allowed fields: {', '.join(sorted(allowed))}"})
        return None
    if entry.get("provider") not in catalog.PROVIDERS or not MODEL_ID_RE.match(str(entry.get("model_id") or "")):
        issues.append({"field": field, "message": "needs a known provider and a valid model_id"})
        return None
    out: dict[str, Any] = {"provider": entry["provider"], "model_id": entry["model_id"], "custom": True}
    out["label"] = str(entry.get("label") or entry["model_id"])[:120]
    for key in ("context_window", "max_output_tokens"):
        val = entry.get(key)
        if val is not None and (not isinstance(val, int) or isinstance(val, bool) or not 1 <= val <= 10_000_000):
            issues.append({"field": f"{field}.{key}", "message": "must be a positive integer"})
        elif val is not None:
            out[key] = val
    caps = entry.get("capabilities") or {}
    if not isinstance(caps, dict) or any(
        k not in catalog.CAPABILITY_FLAGS or not isinstance(v, bool) for k, v in caps.items()
    ):
        issues.append({"field": f"{field}.capabilities", "message": "boolean flags only"})
    else:
        out["capabilities"] = caps
    if entry.get("price_ref") is not None:
        out["price_ref"] = str(entry["price_ref"])[:128]
    for key in ("source_url", "read_date"):
        if entry.get(key) is not None:
            out[key] = str(entry[key])[:300]
    return out


PRICE_FIELDS = (
    "input_per_mtok",
    "output_per_mtok",
    "cache_read_per_mtok",
    "cache_write_per_mtok",
    "long_input_per_mtok",
    "long_output_per_mtok",
)


def _custom_price(entry: Any, idx: int, issues: list) -> dict[str, Any] | None:
    field = f"prices[{idx}]"
    allowed = {
        "provider",
        "model_id",
        "endpoint_type",
        "long_context_threshold",
        "source_url",
        "read_date",
        *PRICE_FIELDS,
    }
    if not isinstance(entry, dict) or set(entry) - allowed:
        issues.append({"field": field, "message": f"allowed fields: {', '.join(sorted(allowed))}"})
        return None
    if entry.get("provider") not in catalog.PROVIDERS or not MODEL_ID_RE.match(str(entry.get("model_id") or "")):
        issues.append({"field": field, "message": "needs a known provider and a valid model_id"})
        return None
    if not entry.get("source_url") or not entry.get("read_date"):
        issues.append({"field": field, "message": "source_url and read_date are required for every price"})
        return None
    out: dict[str, Any] = {"provider": entry["provider"], "model_id": entry["model_id"], "custom": True}
    for key in PRICE_FIELDS:
        if key in entry:
            amount = money(entry[key])
            if amount is None or amount < 0 or amount > Decimal("10000"):
                issues.append({"field": f"{field}.{key}", "message": "must be an amount between 0 and 10000"})
            else:
                out[key] = amount
    for key in ("input_per_mtok", "output_per_mtok"):
        if key not in out:
            issues.append({"field": f"{field}.{key}", "message": "required"})
    if entry.get("long_context_threshold") is not None:
        out["long_context_threshold"] = int(entry["long_context_threshold"])
    for key in ("endpoint_type", "source_url", "read_date"):
        if entry.get(key) is not None:
            out[key] = str(entry[key])[:300]
    return out


def update_routes(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = _require_object(payload)
    current = get_routes(account_id)
    _check_version(payload, int(current["version"]))
    issues: list[dict[str, str]] = [
        {"field": str(k)[:64], "message": "unknown field"} for k in payload if k not in (*DEFAULT_ROUTES, "version")
    ]
    values = dict(current)
    if "classes" in payload:
        classes = payload["classes"]
        if not isinstance(classes, dict) or any(c not in catalog.ROUTE_CLASSES for c in classes):
            issues.append(
                {"field": "classes", "message": f"keys must be route classes: {', '.join(catalog.ROUTE_CLASSES)}"}
            )
        else:
            values["classes"] = {c: _chain(v, f"classes.{c}", issues) for c, v in classes.items()}
    if "features" in payload:
        feats = payload["features"]
        if (
            not isinstance(feats, dict)
            or len(feats) > MAX_OVERRIDES
            or any(not FEATURE_RE.match(str(k)) or v not in catalog.ROUTE_CLASSES for k, v in feats.items())
        ):
            issues.append({"field": "features", "message": "map of feature name -> route class"})
        else:
            values["features"] = dict(feats)
    if "projects" in payload:
        projects = payload["projects"]
        if not isinstance(projects, dict) or len(projects) > MAX_OVERRIDES:
            issues.append(
                {"field": "projects", "message": f"map of project id -> {{route class: chain}} (max {MAX_OVERRIDES})"}
            )
        else:
            out = {}
            for pid, classes in projects.items():
                if not PROJECT_RE.match(str(pid)) or not isinstance(classes, dict):
                    issues.append({"field": f"projects.{str(pid)[:40]}", "message": "invalid project id or value"})
                    continue
                if any(c not in catalog.ROUTE_CLASSES for c in classes):
                    issues.append({"field": f"projects.{pid}", "message": "keys must be route classes"})
                    continue
                out[pid] = {c: _chain(v, f"projects.{pid}.{c}", issues) for c, v in classes.items()}
            values["projects"] = out
    if "models" in payload:
        models = payload["models"]
        if not isinstance(models, list) or len(models) > MAX_CUSTOM_MODELS:
            issues.append({"field": "models", "message": f"list of at most {MAX_CUSTOM_MODELS} model entries"})
        else:
            values["models"] = [m for i, e in enumerate(models) if (m := _custom_model(e, i, issues))]
    if "prices" in payload:
        prices = payload["prices"]
        if not isinstance(prices, list) or len(prices) > MAX_CUSTOM_MODELS:
            issues.append({"field": "prices", "message": f"list of at most {MAX_CUSTOM_MODELS} price entries"})
        else:
            values["prices"] = [p for i, e in enumerate(prices) if (p := _custom_price(e, i, issues))]
    if issues:
        raise validation_error(issues)
    item = _save(account_id, ROUTES_SK, {k: values[k] for k in DEFAULT_ROUTES}, int(current["version"]), actor)
    _audit(account_id, actor, "ai.routes.updated", "routes", {"changed": sorted(k for k in payload if k != "version")})
    return plain(get_routes(account_id)) | {"version": int(item["version"])}


# ---------------------------------------------------------------- budget limits


def get_budget(account_id: str) -> dict[str, Any]:
    return _merged(DEFAULT_BUDGET, _load(account_id, BUDGET_SK))


def _scoped_limits(value: Any, name: str, key_ok, issues: list) -> dict[str, Any] | None:
    if not isinstance(value, dict) or len(value) > MAX_OVERRIDES:
        issues.append({"field": name, "message": f"map of at most {MAX_OVERRIDES} entries"})
        return None
    out: dict[str, Any] = {}
    for key, limits in value.items():
        if (
            not key_ok(str(key))
            or not isinstance(limits, dict)
            or set(limits) - {"daily_limit_usd", "monthly_limit_usd"}
        ):
            issues.append({"field": f"{name}.{str(key)[:40]}", "message": "invalid key or limits"})
            continue
        out[str(key)] = {
            "daily_limit_usd": _limit(limits.get("daily_limit_usd"), f"{name}.{key}.daily_limit_usd", issues),
            "monthly_limit_usd": _limit(limits.get("monthly_limit_usd"), f"{name}.{key}.monthly_limit_usd", issues),
        }
    return out


def update_budget(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = _require_object(payload)
    current = get_budget(account_id)
    _check_version(payload, int(current["version"]))
    issues: list[dict[str, str]] = [
        {"field": str(k)[:64], "message": "unknown field"} for k in payload if k not in (*DEFAULT_BUDGET, "version")
    ]
    values = dict(current)
    for name in ("daily_limit_usd", "monthly_limit_usd"):
        if name in payload:
            values[name] = _limit(payload[name], name, issues)
    if "per_request_max_usd" in payload:
        amount = _limit(payload["per_request_max_usd"], "per_request_max_usd", issues)
        if amount is None and not any(i["field"] == "per_request_max_usd" for i in issues):
            issues.append({"field": "per_request_max_usd", "message": "a per-request maximum is required"})
        values["per_request_max_usd"] = amount
    if "per_request_max_tokens" in payload:
        values["per_request_max_tokens"] = _int(payload, "per_request_max_tokens", 100, 2_000_000, issues)
    if "warning_thresholds" in payload:
        th = payload["warning_thresholds"]
        if (
            not isinstance(th, list)
            or not 1 <= len(th) <= 5
            or any(not isinstance(t, int) or isinstance(t, bool) or not 1 <= t <= 100 for t in th)
        ):
            issues.append({"field": "warning_thresholds", "message": "1..5 integers between 1 and 100"})
        else:
            values["warning_thresholds"] = sorted(set(th))
    if "feature_limits" in payload:
        values["feature_limits"] = _scoped_limits(payload["feature_limits"], "feature_limits", FEATURE_RE.match, issues)
    if "provider_limits" in payload:
        values["provider_limits"] = _scoped_limits(
            payload["provider_limits"], "provider_limits", lambda k: k in catalog.PROVIDERS, issues
        )
    if "project_limits" in payload:
        values["project_limits"] = _scoped_limits(payload["project_limits"], "project_limits", PROJECT_RE.match, issues)
    if issues:
        raise validation_error(issues)
    d, m = money(values.get("daily_limit_usd")), money(values.get("monthly_limit_usd"))
    if d is not None and m is not None and d > m:
        raise validation_error(
            [{"field": "daily_limit_usd", "message": "the daily limit cannot exceed the monthly limit"}]
        )
    item = _save(account_id, BUDGET_SK, {k: values[k] for k in DEFAULT_BUDGET}, int(current["version"]), actor)
    _audit(account_id, actor, "ai.budget.updated", "budget", {"changed": sorted(k for k in payload if k != "version")})
    return plain(get_budget(account_id)) | {"version": int(item["version"])}


def ensure_ready(account_id: str) -> dict[str, Any]:
    """Raise ``ai_disabled`` unless the platform and the account both enabled AI. Returns the settings."""
    from ai_engine.errors import ai_disabled

    settings = get_settings(account_id)
    if not settings["platform_enabled"]:
        raise ai_disabled("AI is disabled for this platform (PML_AI_ENABLED is off). No AI request was queued.")
    if not settings["enabled"]:
        raise ai_disabled("AI is disabled for this account. An owner can enable it in AI settings.")
    return settings


__all__ = ["ApiError"]
