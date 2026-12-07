"""AI API routes of the Shared AI Engine (v0.6). Every route is account-scoped: the account comes from the verified
Cognito token (``ctx.account_id``), never from the path, query or body. See docs/api/openapi.yaml (tag ``AI``).

Writes that change configuration (settings, routes, budgets, credentials) are audited by the engine modules.
"""

from __future__ import annotations

from typing import Any

from ai_engine import budgets, catalog, credentials, features, knowledge, runs
from ai_engine import settings as ai_settings
from ai_engine.providers import all_providers
from ai_engine.settings import plain
from shared.errors import ApiError, bad_request, not_found
from shared.pagination import parse_limit
from shared.responses import ok


def _provider(ctx) -> str:
    name = ctx.path("provider")
    if name not in catalog.PROVIDERS:
        raise not_found("Unknown provider.")
    return name


# ---------------------------------------------------------------- settings


def get_settings_route(ctx) -> dict:
    return ok(ai_settings.public_settings(ctx.account_id))


def put_settings_route(ctx) -> dict:
    return ok(ai_settings.update_settings(ctx.account_id, ctx.json_body(), ctx.actor))


# ---------------------------------------------------------------- providers and credentials


def list_providers_route(ctx) -> dict:
    account = ai_settings.get_settings(ctx.account_id)
    allowed = set(account.get("allowed_providers") or [])
    acks = account.get("data_handling") or {}
    routes = ai_settings.get_routes(ctx.account_id)
    out = []
    for name, adapter in all_providers().items():
        info = catalog.provider_info(name)
        models = catalog.models(name) + [m for m in routes.get("models") or [] if m.get("provider") == name]
        out.append(
            {
                "provider": name,
                "label": info.get("label"),
                "support": info.get("support"),
                "verified_against_service": adapter.verified and not adapter.simulated,
                "simulated": adapter.simulated,
                "auth": info.get("auth"),
                "api": info.get("api"),
                "data_handling": info.get("data_handling"),
                "data_handling_docs": info.get("docs"),
                "allowed": name in allowed,
                "data_handling_acknowledged": name in acks or name == "simulated",
                "credential": credentials.status(ctx.account_id, name),
                "default_models": info.get("defaults") or {},
                "capabilities": adapter.capabilities().public() | {"notes": adapter.notes},
                "models": [
                    {
                        "model_id": m["model_id"],
                        "label": m.get("label"),
                        "context_window": m.get("context_window"),
                        "max_output_tokens": m.get("max_output_tokens"),
                        "capabilities": m.get("capabilities") or {},
                        "custom": bool(m.get("custom")),
                        "source_url": m.get("source_url"),
                        "read_date": m.get("read_date"),
                    }
                    for m in models
                ],
            }
        )
    return ok({"items": out, "catalog_version": catalog.version()})


def get_credential_route(ctx) -> dict:
    return ok(credentials.status(ctx.account_id, _provider(ctx)))


def put_credential_route(ctx) -> dict:
    ctx.require_active()
    return ok(credentials.put(ctx.account_id, _provider(ctx), ctx.json_body(max_bytes=8192), ctx.actor))


def delete_credential_route(ctx) -> dict:
    ctx.require_active()
    return ok(credentials.delete(ctx.account_id, _provider(ctx), ctx.actor))


def test_provider_route(ctx) -> dict:
    provider = _provider(ctx)
    run = runs.enqueue_run(
        ctx.account_id, actor=ctx.actor, feature="engine.provider_test", input={"provider": provider}, trigger="user"
    )
    return ok(run, status=202 if run.get("status") in runs.ACTIVE else 200)


# ---------------------------------------------------------------- models and routing


def get_routes_route(ctx) -> dict:
    routes = plain(ai_settings.get_routes(ctx.account_id))
    account = ai_settings.get_settings(ctx.account_id)
    defaults = {
        cls: {p: catalog.default_model(p, cls) for p in catalog.PROVIDERS if catalog.default_model(p, cls)}
        for cls in catalog.ROUTE_CLASSES
    }
    return ok(
        routes
        | {
            "route_classes": catalog.load()["route_classes"],
            "catalog_defaults": defaults,
            "default_provider": account.get("default_provider"),
            "fallback_providers": account.get("fallback_providers") or [],
            "fallback_policy": "Another provider is used only if it is listed in fallback_providers, allowed and "
            "acknowledged; otherwise only the configured chain of the primary provider is tried.",
            "catalog_version": catalog.version(),
            "prices": routes.get("prices") or [],
            "catalog_prices": catalog.load()["prices"],
            "price_note": "Prices are estimates copied from provider pricing pages (source_url, read_date).",
        }
    )


def put_routes_route(ctx) -> dict:
    return ok(ai_settings.update_routes(ctx.account_id, ctx.json_body(), ctx.actor))


# ---------------------------------------------------------------- budgets and usage


def get_budgets_route(ctx) -> dict:
    return ok(budgets.status(ctx.account_id))


def put_budgets_route(ctx) -> dict:
    ai_settings.update_budget(ctx.account_id, ctx.json_body(), ctx.actor)
    return ok(budgets.status(ctx.account_id))


def usage_route(ctx) -> dict:
    from boto3.dynamodb.conditions import Key

    from ai_api.config import usage_partition
    from shared import db
    from shared.timeutil import now

    try:
        days = int(ctx.params.get("days") or 30)
    except ValueError as exc:
        raise bad_request("days must be an integer.", "invalid_days") from exc
    if not 1 <= days <= 90:
        raise bad_request("days must be between 1 and 90.", "invalid_days")
    limit = parse_limit(ctx.params.get("limit"), 50, 200)
    since = (now().timestamp() - days * 86400) if days else 0
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(usage_partition(ctx.account_id)) & Key("sk").begins_with("USE#"),
        Limit=1000,
    )
    records = [
        r
        for r in resp.get("Items", [])
        if r.get("account_id") == ctx.account_id and str(r.get("recorded_at") or "") >= _iso_floor(since)
    ]
    records.sort(key=lambda r: str(r.get("recorded_at") or ""), reverse=True)
    totals: dict[str, dict[str, Any]] = {"provider": {}, "model": {}, "feature": {}, "project": {}}
    for r in records:
        for dim, key in (("provider", r.get("provider")), ("model", r.get("model")), ("feature", r.get("feature"))):
            _add(totals[dim], str(key), r)
        if r.get("project_id"):
            _add(totals["project"], str(r["project_id"]), r)
    items = [
        {
            k: plain(r.get(k))
            for k in (
                "run_id",
                "attempt",
                "feature",
                "project_id",
                "provider",
                "model",
                "simulated",
                "cost_usd",
                "reserved_usd",
                "cost_kind",
                "cost_label",
                "usage",
                "latency_ms",
                "price_source",
                "price_date",
                "recorded_at",
            )
            if r.get(k) is not None
        }
        for r in records[:limit]
    ]
    return ok(
        {
            "items": items,
            "totals": totals,
            "days": days,
            "records_scanned": len(resp.get("Items", [])),
            "complete": not resp.get("LastEvaluatedKey"),
            "unavailable_metrics": [
                "provider-reported money (no provider reports per-request cost; amounts are estimates)",
                "provider latency percentiles (per-call latency only)",
            ],
        }
    )


def _iso_floor(epoch: float) -> str:
    from datetime import UTC, datetime

    from shared.timeutil import iso

    return iso(datetime.fromtimestamp(epoch, tz=UTC))


def _add(bucket: dict[str, Any], key: str, record: dict[str, Any]) -> None:
    row = bucket.setdefault(key, {"calls": 0, "cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0, "simulated": 0})
    usage = record.get("usage") or {}
    row["calls"] += 1
    row["cost_usd"] = round(row["cost_usd"] + float(record.get("cost_usd") or 0), 6)
    row["input_tokens"] += int(usage.get("input_tokens") or 0)
    row["output_tokens"] += int(usage.get("output_tokens") or 0)
    row["simulated"] += 1 if record.get("simulated") else 0


# ---------------------------------------------------------------- features and runs


def list_features_route(ctx) -> dict:
    return ok({"items": [f.public() for f in features.list_features()]})


def create_run_route(ctx) -> dict:
    ctx.require_active()
    body = ctx.json_body()
    if not isinstance(body, dict) or set(body) - {"feature", "project_id", "input", "idempotency_key"}:
        raise bad_request("Send {feature, project_id?, input?, idempotency_key?}.")
    spec = features.get_feature(str(body.get("feature") or ""))
    if spec is not None and spec.internal:
        raise ApiError(404, "ai_feature_unknown", "Unknown AI feature.")
    run = runs.enqueue_run(
        ctx.account_id,
        actor=ctx.actor,
        feature=str(body.get("feature") or ""),
        input=body.get("input"),
        project_id=body.get("project_id"),
        idempotency_key=body.get("idempotency_key"),
    )
    status = 200 if run.get("idempotent_replay") or run.get("status") in runs.TERMINAL else 202
    return ok(run, status=status)


def list_runs_route(ctx) -> dict:
    items, pagination = runs.list_runs(ctx.account_id, ctx.params)
    return ok({"items": items}, pagination=pagination)


def get_run_route(ctx) -> dict:
    return ok(runs.get_run(ctx.account_id, ctx.path("runId")))


def get_run_body_route(ctx) -> dict:
    return ok(runs.get_body(ctx.account_id, ctx.path("runId")))


# ---------------------------------------------------------------- knowledge base


def list_knowledge_route(ctx) -> dict:
    items, pagination = knowledge.list_docs(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_knowledge_route(ctx) -> dict:
    ctx.require_active()
    return ok(knowledge.create(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor), status=201)


def get_knowledge_route(ctx) -> dict:
    return ok(knowledge.get(ctx.account_id, ctx.path("projectId"), ctx.path("docId")))


def put_knowledge_route(ctx) -> dict:
    ctx.require_active()
    return ok(knowledge.update(ctx.account_id, ctx.path("projectId"), ctx.path("docId"), ctx.json_body(), ctx.actor))


def delete_knowledge_route(ctx) -> dict:
    ctx.require_active()
    return ok(knowledge.delete(ctx.account_id, ctx.path("projectId"), ctx.path("docId"), ctx.actor))


ROUTES = {
    "GET /v1/ai/settings": get_settings_route,
    "PUT /v1/ai/settings": put_settings_route,
    "GET /v1/ai/providers": list_providers_route,
    "GET /v1/ai/providers/{provider}/credentials": get_credential_route,
    "PUT /v1/ai/providers/{provider}/credentials": put_credential_route,
    "DELETE /v1/ai/providers/{provider}/credentials": delete_credential_route,
    "POST /v1/ai/providers/{provider}/test": test_provider_route,
    "GET /v1/ai/routes": get_routes_route,
    "PUT /v1/ai/routes": put_routes_route,
    "GET /v1/ai/budgets": get_budgets_route,
    "PUT /v1/ai/budgets": put_budgets_route,
    "GET /v1/ai/usage": usage_route,
    "GET /v1/ai/features": list_features_route,
    "POST /v1/ai/runs": create_run_route,
    "GET /v1/ai/runs": list_runs_route,
    "GET /v1/ai/runs/{runId}": get_run_route,
    "GET /v1/ai/runs/{runId}/body": get_run_body_route,
    "GET /v1/ai/projects/{projectId}/knowledge": list_knowledge_route,
    "POST /v1/ai/projects/{projectId}/knowledge": create_knowledge_route,
    "GET /v1/ai/projects/{projectId}/knowledge/{docId}": get_knowledge_route,
    "PUT /v1/ai/projects/{projectId}/knowledge/{docId}": put_knowledge_route,
    "DELETE /v1/ai/projects/{projectId}/knowledge/{docId}": delete_knowledge_route,
}

# v0.6 AI Project Manager (PML02): report schedule (the PM analyses use POST /v1/ai/runs).
from ai_api import pm_routes  # noqa: E402

ROUTES.update(pm_routes.ROUTES)

# v0.7 AI Code Review Manager (PML05): reviews, findings, verification, reports, templates, release readiness.
from ai_api import review_routes  # noqa: E402

ROUTES.update(review_routes.ROUTES)

# v0.7 AI QA Manager (PML04): AI QA settings and dashboard (the QA analyses use POST /v1/ai/runs).
from ai_api import qa_routes  # noqa: E402

ROUTES.update(qa_routes.ROUTES)
