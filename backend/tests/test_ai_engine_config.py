"""v0.6 AI Engine configuration: account settings, provider credentials (Secrets Manager only, never echoed or
logged), routes and the fallback policy, budget limits. moto only; no provider is ever called."""

from __future__ import annotations

import json
import logging

import boto3
import pytest

from accounts.service import find_account_id_for_user
from ai_api import handler as ai_handler
from ai_engine import catalog, credentials, routing
from ai_engine.errors import AiEngineError
from ai_engine.testing import enable_simulated
from backend_helpers import api_event, body, dash
from shared import db

KEY = "sk-live-" + "Z" * 40


def call(route_key, sub="user-a", **kw):
    resp = ai_handler.handler(api_event(route_key, sub, **kw), None)
    return resp["statusCode"], body(resp), resp


def account(sub="user-a"):
    dash("GET /v1/account", sub)
    return find_account_id_for_user(sub)


@pytest.fixture
def acct(aws, monkeypatch):
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    monkeypatch.delenv("PML_AI_BEDROCK_ENABLED", raising=False)
    return account()


# ---------------------------------------------------------------- settings


def test_settings_default_to_safe_values(acct):
    status, data, _ = call("GET /v1/ai/settings")
    s = data["data"]
    assert status == 200 and s["enabled"] is False and s["mode"] == "advisory"
    assert s["allowed_providers"] == [] and s["default_provider"] is None and s["fallback_providers"] == []
    assert "never executes" in s["mode_note"]


def test_ai_defaults_are_pinned_for_a_fresh_account(acct):
    """Production-safe defaults (v0.6): read for an account that never wrote any AI setting or budget."""
    from decimal import Decimal

    from ai_engine import settings as ai_settings

    assert (
        db.platform_table().get_item(Key={"pk": ai_settings.partition(acct), "sk": ai_settings.SETTINGS_SK}).get("Item")
        is None
    )
    s = ai_settings.get_settings(acct)
    assert s["enabled"] is False and s["effective_enabled"] is False  # AI off for the account
    assert s["mode"] == "advisory"
    assert s["scheduled_enabled"] is False
    assert s["prompt_retention_days"] == 30
    assert s["run_retention_days"] == 90
    assert s["max_concurrent_runs"] == 3
    assert s["allowed_providers"] == [] and s["default_provider"] is None and s["fallback_providers"] == []
    b = ai_settings.get_budget(acct)
    assert b["daily_limit_usd"] is None and b["monthly_limit_usd"] is None
    assert b["per_request_max_usd"] == Decimal("1")
    assert b["per_request_max_tokens"] == 200000
    assert b["feature_limits"] == {} and b["provider_limits"] == {} and b["project_limits"] == {}
    # the same through the API
    status, data, _ = call("GET /v1/ai/settings")
    api = data["data"]
    assert status == 200 and api["enabled"] is False and api["mode"] == "advisory"
    assert (api["scheduled_enabled"], api["prompt_retention_days"], api["run_retention_days"]) == (False, 30, 90)
    assert api["max_concurrent_runs"] == 3


def test_ai_defaults_constants_are_pinned():
    from decimal import Decimal

    from ai_engine import settings as ai_settings

    assert ai_settings.DEFAULT_SETTINGS["enabled"] is False
    assert ai_settings.DEFAULT_SETTINGS["mode"] == "advisory"
    assert ai_settings.DEFAULT_SETTINGS["scheduled_enabled"] is False
    assert ai_settings.DEFAULT_SETTINGS["prompt_retention_days"] == 30
    assert ai_settings.DEFAULT_SETTINGS["run_retention_days"] == 90
    assert ai_settings.DEFAULT_SETTINGS["max_concurrent_runs"] == 3
    assert ai_settings.DEFAULT_BUDGET["daily_limit_usd"] is None
    assert ai_settings.DEFAULT_BUDGET["monthly_limit_usd"] is None
    assert ai_settings.DEFAULT_BUDGET["per_request_max_usd"] == Decimal("1")
    assert ai_settings.DEFAULT_BUDGET["per_request_max_tokens"] == 200000


def test_ai_platform_flag_defaults_to_off(aws, monkeypatch):
    from ai_engine import settings as ai_settings

    monkeypatch.delenv("PML_AI_ENABLED", raising=False)
    assert ai_settings.platform_enabled() is False


def test_settings_validation_and_data_handling_acknowledgement(acct):
    status, data, _ = call("PUT /v1/ai/settings", body={"allowed_providers": ["openai"], "default_provider": "openai"})
    assert status == 422 and "acknowledge" in json.dumps(data)
    status, data, _ = call("PUT /v1/ai/settings", body={"mode": "autonomous"})
    assert status == 422
    status, data, _ = call("PUT /v1/ai/settings", body={"default_provider": "openai"})
    assert status == 422  # default must be allowed
    status, data, _ = call("PUT /v1/ai/settings", body={"unknown": 1})
    assert status == 422
    status, data, _ = call(
        "PUT /v1/ai/settings",
        body={
            "enabled": True,
            "mode": "policy",
            "allowed_providers": ["openai", "simulated"],
            "acknowledge_data_handling": ["openai"],
            "default_provider": "openai",
            "version": 0,
        },
    )
    assert status == 200, data
    s = data["data"]
    assert s["enabled"] and s["mode"] == "policy" and s["data_handling"]["openai"]["acknowledged_by"]
    # optimistic concurrency: a stale version is refused
    status, data, _ = call("PUT /v1/ai/settings", body={"mode": "advisory", "version": 0})
    assert status == 409 and data["error"]["code"] == "version_conflict"
    status, data, _ = call("PUT /v1/ai/settings", body={"fallback_providers": ["anthropic"]})
    assert status == 422  # fallbacks must be allowed


@pytest.mark.parametrize(
    "options",
    [
        {"azure_openai": {"endpoint": "https://169.254.169.254"}},
        {"openai_compatible": {"base_url": "http://10.0.0.1/v1"}},
        {"openai_compatible": {"base_url": "https://ok.example.com/v1", "auth_style": "cookie"}},
        {"openai": {"secret": "x"}},
        {"made_up": {}},
    ],
)
def test_provider_options_are_validated(acct, options):
    status, data, _ = call("PUT /v1/ai/settings", body={"provider_options": options})
    assert status == 422, data


def test_settings_are_account_scoped(acct):
    other = account("user-b")
    call("PUT /v1/ai/settings", body={"mode": "assisted"})
    status, data, _ = call("GET /v1/ai/settings", sub="user-b")
    assert status == 200, data
    assert data["data"]["mode"] == "advisory" and data["data"].get("account_id") in (None, other)


# ---------------------------------------------------------------- credentials


@pytest.fixture
def log_capture(caplog):
    caplog.set_level(logging.INFO)  # application log level (botocore wire DEBUG is off in Lambda)
    return caplog


def test_credentials_live_only_in_secrets_manager_and_are_never_returned(acct, log_capture, capsys):
    status, data, resp = call(
        "PUT /v1/ai/providers/{provider}/credentials", path_params={"provider": "openai"}, body={"api_key": KEY}
    )
    assert status == 200, data
    raw = json.dumps(resp)
    assert KEY not in raw and data["data"]["configured"] is True and data["data"]["masked"] == "********"
    assert "arn:" not in raw and "pjsmidnightlabs/" not in raw  # no secret name or ARN either
    sm = boto3.client("secretsmanager", region_name="us-west-1")
    secret = sm.get_secret_value(SecretId=f"pjsmidnightlabs/test/ai/{acct}/openai")
    assert json.loads(secret["SecretString"]) == {"api_key": KEY}
    # nothing in DynamoDB carries the key
    for item in db.platform_table().scan()["Items"]:
        assert KEY not in json.dumps(item, default=str)
    status, data, resp = call("GET /v1/ai/providers/{provider}/credentials", path_params={"provider": "openai"})
    assert status == 200 and KEY not in json.dumps(resp) and data["data"]["configured"]
    status, data, resp = call("GET /v1/ai/providers")
    assert KEY not in json.dumps(resp)
    # rotate, then revoke
    call("PUT /v1/ai/providers/{provider}/credentials", path_params={"provider": "openai"}, body={"api_key": KEY + "2"})
    assert (
        json.loads(sm.get_secret_value(SecretId=f"pjsmidnightlabs/test/ai/{acct}/openai")["SecretString"])["api_key"]
        == KEY + "2"
    )
    status, data, _ = call("DELETE /v1/ai/providers/{provider}/credentials", path_params={"provider": "openai"})
    assert status == 200 and data["data"]["configured"] is False
    with pytest.raises(sm.exceptions.ResourceNotFoundException):
        sm.get_secret_value(SecretId=f"pjsmidnightlabs/test/ai/{acct}/openai")
    out = capsys.readouterr()
    logs = out.out + out.err + log_capture.text
    assert KEY not in logs and (KEY + "2") not in logs
    actions = [a for a in _audit_actions(acct) if a.startswith("ai.credential")]
    assert actions.count("ai.credential.updated") == 2 and "ai.credential.revoked" in actions


def _audit_actions(account_id):
    items = db.platform_table().scan()["Items"]
    return [i.get("action") for i in items if i.get("account_id") == account_id and i.get("action")]


@pytest.mark.parametrize(
    "provider,payload,code",
    [
        ("bedrock", {"api_key": KEY}, 400),
        ("simulated", {"api_key": KEY}, 400),
        ("made-up", {"api_key": KEY}, 404),
        ("openai", {"api_key": "short"}, 422),
        ("openai", {"api_key": "has spaces in it ok"}, 422),
        ("openai", {"api_key": KEY, "account_id": "acct_x"}, 400),
    ],
)
def test_credential_input_is_validated(acct, provider, payload, code):
    status, data, resp = call(
        "PUT /v1/ai/providers/{provider}/credentials", path_params={"provider": provider}, body=payload
    )
    assert status == code, data
    assert KEY not in json.dumps(resp)


def test_credentials_are_isolated_per_account(acct):
    other = account("user-b")
    call("PUT /v1/ai/providers/{provider}/credentials", path_params={"provider": "anthropic"}, body={"api_key": KEY})
    status, data, _ = call(
        "GET /v1/ai/providers/{provider}/credentials", "user-b", path_params={"provider": "anthropic"}
    )
    assert status == 200, data
    assert data["data"]["configured"] is False
    with pytest.raises(AiEngineError) as exc:
        credentials.load(other, "anthropic")
    assert exc.value.code == "ai_credentials_missing"
    assert credentials.load(acct, "anthropic").api_key == KEY  # worker path
    with pytest.raises(ValueError):
        credentials.secret_name("acct_../../other", "openai")
    with pytest.raises(ValueError):
        credentials.secret_name(acct, "../openai")


def test_api_never_reads_secret_values(acct, monkeypatch):
    """The API Lambda writes/deletes secrets but never calls GetSecretValue (that permission is worker-only)."""
    real = db.secrets_client

    class Guard:
        def __init__(self):
            self.inner = real()

        def __getattr__(self, name):
            if name == "get_secret_value":
                raise AssertionError("the API must not read secret values")
            return getattr(self.inner, name)

    guarded = Guard()

    def factory():
        return guarded

    factory.cache_clear = lambda: None
    monkeypatch.setattr(db, "secrets_client", factory)
    call("PUT /v1/ai/providers/{provider}/credentials", path_params={"provider": "gemini"}, body={"api_key": KEY})
    for key in ("GET /v1/ai/providers", "GET /v1/ai/settings", "GET /v1/ai/status", "GET /v1/ai/routes"):
        status, _, _ = call(key)
        assert status == 200, key
    call("DELETE /v1/ai/providers/{provider}/credentials", path_params={"provider": "gemini"})


# ---------------------------------------------------------------- bedrock gating


def test_bedrock_needs_platform_flag_and_account_choice(acct, monkeypatch):
    status, data, _ = call("GET /v1/ai/providers/{provider}/credentials", path_params={"provider": "bedrock"})
    assert status == 200, data
    assert data["data"] == {
        "provider": "bedrock",
        "configured": False,
        "auth": "iam_role",
        "detail": data["data"]["detail"],
    }
    enable_simulated(
        acct,
        extra_settings={
            "allowed_providers": ["bedrock"],
            "default_provider": "bedrock",
            "data_handling": {"bedrock": {"acknowledged_at": "x", "acknowledged_by": "y"}},
        },
    )
    with pytest.raises(AiEngineError) as exc:
        routing.resolve(
            acct,
            feature_name="f.x",
            declared_class="balanced",
            project_id=None,
            estimated_input_tokens=10,
            max_output_tokens=10,
        )
    assert exc.value.code == "ai_no_route" and "platform flag" in exc.value.message
    monkeypatch.setenv("PML_AI_BEDROCK_ENABLED", "true")
    route = routing.resolve(
        acct,
        feature_name="f.x",
        declared_class="balanced",
        project_id=None,
        estimated_input_tokens=10,
        max_output_tokens=10,
    )
    assert route.candidates[0].provider == "bedrock" and route.candidates[0].model.startswith("us.")


# ---------------------------------------------------------------- routing and fallback policy


def configure(acct, **settings):
    base = {
        "allowed_providers": ["openai", "anthropic", "simulated"],
        "default_provider": "openai",
        "data_handling": {p: {"acknowledged_at": "x", "acknowledged_by": "y"} for p in ("openai", "anthropic")},
    }
    enable_simulated(acct, extra_settings={**base, **settings})
    for provider in ("openai", "anthropic"):
        credentials.put(acct, provider, {"api_key": KEY}, "test")


def resolve(acct, **kw):
    args = dict(
        feature_name="engine.smoke_test",
        declared_class="balanced",
        project_id=None,
        estimated_input_tokens=1000,
        max_output_tokens=500,
    )
    args.update(kw)
    return routing.resolve(acct, **args)


def test_no_cross_provider_fallback_without_permission(acct):
    configure(acct)
    route = resolve(acct)
    assert [c.provider for c in route.candidates] == ["openai"]
    # an account chain that names another provider is still not used unless that provider is a fallback
    call(
        "PUT /v1/ai/routes",
        body={
            "classes": {
                "balanced": [
                    {"provider": "openai", "model": catalog.default_model("openai", "balanced")},
                    {"provider": "anthropic", "model": catalog.default_model("anthropic", "balanced")},
                ]
            }
        },
    )
    route = resolve(acct)
    assert [c.provider for c in route.candidates] == ["openai"]
    assert route.skipped[0]["reason"] == "cross-provider fallback not allowed by the account"
    configure(acct, fallback_providers=["anthropic"])
    route = resolve(acct)
    assert [c.provider for c in route.candidates] == ["openai", "anthropic"]


def test_route_overrides_and_capability_checks(acct):
    configure(acct)
    call("PUT /v1/ai/routes", body={"features": {"engine.smoke_test": "deep"}})
    route = resolve(acct)
    assert route.route_class == "deep" and "owner override" in route.reason
    assert route.candidates[0].model == catalog.default_model("openai", "deep")
    with pytest.raises(AiEngineError) as exc:
        resolve(acct, estimated_input_tokens=5_000_000)
    assert exc.value.code == "ai_no_route" and "context window" in exc.value.message


def test_custom_models_need_a_price_with_source(acct):
    configure(acct)
    status, data, _ = call(
        "PUT /v1/ai/routes",
        body={"prices": [{"provider": "openai", "model_id": "my-ft-model", "input_per_mtok": 1, "output_per_mtok": 2}]},
    )
    assert status == 422 and "source_url" in json.dumps(data)
    status, data, _ = call(
        "PUT /v1/ai/routes",
        body={
            "models": [
                {
                    "provider": "openai",
                    "model_id": "my-ft-model",
                    "context_window": 100000,
                    "max_output_tokens": 4000,
                    "capabilities": {"structured_output": True},
                    "source_url": "https://example.com/m",
                    "read_date": "2026-12-01",
                }
            ],
            "classes": {"balanced": [{"provider": "openai", "model": "my-ft-model"}]},
        },
    )
    assert status == 200, data
    with pytest.raises(AiEngineError) as exc:
        resolve(acct)
    assert exc.value.code == "ai_price_unknown"
    status, data, _ = call(
        "PUT /v1/ai/routes",
        body={
            "prices": [
                {
                    "provider": "openai",
                    "model_id": "my-ft-model",
                    "input_per_mtok": 1,
                    "output_per_mtok": 2,
                    "source_url": "https://example.com/p",
                    "read_date": "2026-12-01",
                }
            ]
        },
    )
    assert status == 200, data
    assert resolve(acct).candidates[0].model == "my-ft-model"


def test_routes_view_has_sources_and_policy(acct):
    status, data, _ = call("GET /v1/ai/routes")
    d = data["data"]
    assert status == 200 and "fallback_providers" in d["fallback_policy"]
    assert all(p["source_url"] and p["read_date"] for p in d["catalog_prices"])
    assert set(d["catalog_defaults"]) == set(catalog.ROUTE_CLASSES)


# ---------------------------------------------------------------- budgets configuration


def test_budget_limits_validation(acct):
    status, data, _ = call("PUT /v1/ai/budgets", body={"daily_limit_usd": 50, "monthly_limit_usd": 10})
    assert status == 422
    status, data, _ = call("PUT /v1/ai/budgets", body={"daily_limit_usd": -1})
    assert status == 422
    status, data, _ = call("PUT /v1/ai/budgets", body={"per_request_max_usd": None})
    assert status == 422
    status, data, _ = call(
        "PUT /v1/ai/budgets",
        body={
            "daily_limit_usd": "2.50",
            "monthly_limit_usd": 20,
            "feature_limits": {"engine.project_brief": {"daily_limit_usd": 1}},
            "provider_limits": {"openai": {"monthly_limit_usd": 5}},
            "warning_thresholds": [80, 50],
        },
    )
    assert status == 200, data
    d = data["data"]
    assert d["limits"]["daily_limit_usd"] == 2.5 and d["limits"]["warning_thresholds"] == [50, 80]
    assert d["account"]["day"]["limit_usd"] == 2.5 and d["account"]["month"]["remaining_usd"] == 20
    assert {(v["scope"], v["owner"]) for v in d["scoped"]} == {
        ("feature", "engine.project_brief"),
        ("provider", "openai"),
    }
    status, data, _ = call("GET /v1/ai/budgets")
    assert status == 200 and "estimate" in json.dumps(data).lower()
