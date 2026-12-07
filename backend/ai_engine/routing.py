"""Model routing: route class -> ordered candidate chain, with capability checks and an explicit fallback policy.

Resolution order for a run (feature ``f``, project ``p``):

1. route class = owner override for the feature (``ROUTES.features[f]``) or the feature's declared class;
2. chain = ``ROUTES.projects[p][class]`` or ``ROUTES.classes[class]`` or the catalog default model of the account's
   ``default_provider`` for that class;
3. cross-provider fallback: the catalog default of each provider in ``SETTINGS.fallback_providers`` (in order) is
   appended. A candidate whose provider differs from the first candidate's provider is used **only** if that provider
   is listed in ``fallback_providers`` — project data never moves to another provider without the owner's consent;
4. every candidate must be allowed, data-handling acknowledged (paid providers), configured (credential or platform
   flag), known (catalog or owner-added model), capable (native structured output; context window large enough) and
   priced (paid models without a price cannot be budget-enforced and are skipped).

The result records the route class, the reason and every skipped candidate with its reason (stored on the run).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ai_engine import catalog, credentials
from ai_engine.errors import no_route, price_unknown
from ai_engine.settings import get_routes, get_settings


@dataclass
class Candidate:
    provider: str
    model: str
    model_entry: dict[str, Any]
    price: dict[str, Any] | None
    max_output_tokens: int

    @property
    def simulated(self) -> bool:
        return self.provider == "simulated"

    def public(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model}


@dataclass
class Route:
    route_class: str
    candidates: list[Candidate]
    reason: str
    skipped: list[dict[str, str]] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "class": self.route_class,
            "reason": self.reason,
            "candidates": [c.public() for c in self.candidates],
            "skipped": self.skipped[:10],
        }


def model_entry(account_id_routes: dict[str, Any], provider: str, model: str) -> dict[str, Any] | None:
    for entry in account_id_routes.get("models") or []:
        if entry.get("provider") == provider and entry.get("model_id") == model:
            return dict(entry)
    return catalog.model(provider, model)


def price_entry(
    routes: dict[str, Any], provider: str, model: str, entry: dict[str, Any] | None
) -> dict[str, Any] | None:
    refs = [model]
    if entry and entry.get("price_ref"):
        refs.append(str(entry["price_ref"]))
    for ref in refs:
        for price in routes.get("prices") or []:
            if price.get("provider") == provider and price.get("model_id") == ref:
                return dict(price)
    for ref in refs:
        found = catalog.price(provider, ref)
        if found:
            return found
    return None


def route_class_for(routes: dict[str, Any], feature_name: str, declared: str) -> str:
    override = (routes.get("features") or {}).get(feature_name)
    return override if override in catalog.ROUTE_CLASSES else declared


def resolve(
    account_id: str,
    *,
    feature_name: str,
    declared_class: str,
    project_id: str | None,
    estimated_input_tokens: int,
    max_output_tokens: int,
    needs_structured: bool = True,
    only_provider: str | None = None,
) -> Route:
    settings = get_settings(account_id)
    routes = get_routes(account_id)
    route_class = route_class_for(routes, feature_name, declared_class)
    reason_parts = [f"route class '{route_class}'" + (" (owner override)" if route_class != declared_class else "")]
    chain: list[dict[str, str]] = []
    project_chain = ((routes.get("projects") or {}).get(project_id or "") or {}).get(route_class)
    if project_chain:
        chain = list(project_chain)
        reason_parts.append("project-specific chain")
    elif (routes.get("classes") or {}).get(route_class):
        chain = list(routes["classes"][route_class])
        reason_parts.append("account chain for the class")
    elif settings.get("default_provider"):
        default = catalog.default_model(settings["default_provider"], route_class)
        if default:
            chain = [{"provider": settings["default_provider"], "model": default}]
            reason_parts.append(f"catalog default of the default provider ({settings['default_provider']})")
    primary = chain[0]["provider"] if chain else settings.get("default_provider")
    fallbacks = [p for p in settings.get("fallback_providers") or [] if p != primary]
    for provider in fallbacks:
        default = catalog.default_model(provider, route_class)
        if default and not any(c["provider"] == provider for c in chain):
            chain.append({"provider": provider, "model": default})
    if only_provider:
        chain = [c for c in chain if c["provider"] == only_provider] or (
            [{"provider": only_provider, "model": catalog.default_model(only_provider, route_class) or ""}]
        )
        primary = only_provider
    allowed = set(settings.get("allowed_providers") or [])
    acks = settings.get("data_handling") or {}
    candidates: list[Candidate] = []
    skipped: list[dict[str, str]] = []
    configured_cache: dict[str, bool] = {}

    def skip(entry: dict[str, str], why: str) -> None:
        skipped.append({"provider": entry["provider"], "model": entry.get("model", ""), "reason": why})

    for entry in chain:
        provider, model = entry["provider"], entry.get("model") or ""
        if provider != primary and provider not in fallbacks:
            skip(entry, "cross-provider fallback not allowed by the account")
            continue
        if provider not in allowed:
            skip(entry, "provider not allowed in AI settings")
            continue
        if provider in catalog.PAID_PROVIDERS and provider not in acks:
            skip(entry, "data handling not acknowledged")
            continue
        if provider not in configured_cache:
            configured_cache[provider] = credentials.configured(account_id, provider)
        if not configured_cache[provider]:
            skip(entry, "provider not configured (credential or platform flag missing)")
            continue
        info = model_entry(routes, provider, model)
        if not model or info is None:
            skip(entry, "unknown model (add it to the account's models with its capabilities)")
            continue
        if (
            provider == "bedrock"
            and model.startswith("global.")
            and not ((settings.get("provider_options") or {}).get("bedrock") or {}).get("allow_global_profiles")
        ):
            skip(entry, "global inference profiles not allowed (data may leave the US)")
            continue
        caps = info.get("capabilities") or {}
        if needs_structured and not caps.get("structured_output", False):
            skip(entry, "model has no native structured output")
            continue
        out_cap = int(info.get("max_output_tokens") or max_output_tokens)
        out_tokens = min(max_output_tokens, out_cap)
        window = info.get("context_window")
        if window and estimated_input_tokens + out_tokens > int(window):
            skip(entry, "context window too small for this request")
            continue
        price = price_entry(routes, provider, model, info)
        if price is None and provider in catalog.PAID_PROVIDERS:
            skip(entry, "no price configured (budget limits cannot be enforced)")
            continue
        candidates.append(Candidate(provider, model, info, price, out_tokens))
    if not candidates:
        if skipped and all(s["reason"].startswith("no price") for s in skipped):
            raise price_unknown(
                "The selected model has no configured price, so AI budget limits cannot be enforced. "
                "Add a price for it in AI routing settings."
            )
        if not chain:
            raise no_route("No AI provider is selected. Choose a default provider in AI settings.")
        detail = "; ".join(f"{s['provider']}: {s['reason']}" for s in skipped[:4])
        raise no_route(f"No usable AI model for route class '{route_class}' ({detail}).")
    if len(candidates) > 1:
        reason_parts.append(f"{len(candidates) - 1} fallback candidate(s)")
    return Route(route_class, candidates, "; ".join(reason_parts), skipped)
