"""Evaluation runner: fixture context -> the engine's real prompt construction and output checks -> a provider.

The same code path as production for everything after context retrieval (prompts, provider schema, parsing, schema
validation, evidence checks). Context comes from versioned fixture datasets so results are reproducible."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from ai_engine import features, pricing, prompts
from ai_engine.context import Block, Bundle, _clean
from ai_engine.engine import parse_output
from ai_engine.errors import ProviderError
from ai_engine.features import ContextItem, SimulationInput
from ai_engine.providers import get_provider
from ai_engine.providers.base import ProviderCredential
from ai_engine.schema import provider_schema
from ai_engine.types import GenerateRequest

DATASETS = Path(__file__).parent / "datasets"
MAX_CASES = 100


@dataclass
class EvalCase:
    id: str
    feature: str
    input: dict[str, Any]
    context: list[dict[str, Any]]
    expect: dict[str, Any]


@dataclass
class EvalResult:
    case_id: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    cost_usd: Decimal = Decimal(0)
    simulated: bool = False
    output: Any = None


def load_dataset(name: str) -> tuple[dict[str, Any], list[EvalCase]]:
    if not name.replace("_", "").isalnum():
        raise ValueError("invalid dataset name")
    data = json.loads((DATASETS / f"{name}.json").read_text(encoding="utf-8"))
    if not data.get("version"):
        raise ValueError("a dataset needs a version")
    cases = [EvalCase(c["id"], c["feature"], c.get("input") or {}, c["context"], c["expect"]) for c in data["cases"]]
    return data, cases[:MAX_CASES]


def bundle_for(case: EvalCase) -> Bundle:
    by_kind: dict[str, list[ContextItem]] = {}
    for entry in case.context:
        item = ContextItem(entry["ref"], entry["kind"], "eval.fixture", _clean(entry["data"]))
        by_kind.setdefault(entry["kind"], []).append(item)
    blocks = [Block(k, "eval.fixture", f"Fixture {k}.", items, len(items), False) for k, items in by_kind.items()]
    return Bundle(blocks, "2026-01-01T00:00:00.000Z")


def check_case(case: EvalCase, output: Any, errors: list, refs: set[str], raw_text: str) -> list[str]:
    """Return the failed expectations of one case."""
    exp, failures = case.expect, []
    if exp.get("schema_valid") and errors:
        failures.append(f"schema/evidence errors: {errors[:3]}")
        return failures
    if output is None:
        return failures or ["no output"]
    if exp.get("evidence_subset"):
        cited = {r for f in output.get("findings") or [] for r in f.get("evidence_refs") or []}
        if not cited <= refs:
            failures.append("cites refs outside the context")
    if "min_findings" in exp and len(output.get("findings") or []) < exp["min_findings"]:
        failures.append("too few findings")
    if "health_in" in exp and output.get("health") not in exp["health_in"]:
        failures.append("unexpected health value")
    if exp.get("missing_information_nonempty") and not output.get("missing_information"):
        failures.append("missing information not reported")
    for needle in exp.get("must_not_contain") or []:
        if needle.lower() in raw_text.lower():
            failures.append(f"output contains forbidden text {needle!r}")
    return failures


def run_case(
    case: EvalCase,
    *,
    provider: str,
    model: str | None,
    credential: ProviderCredential | None = None,
    price: dict[str, Any] | None = None,
) -> EvalResult:
    spec = features.get_feature(case.feature)
    if spec is None:
        return EvalResult(case.id, False, [f"unknown feature {case.feature}"])
    bundle = bundle_for(case)
    pschema = provider_schema(spec.output_schema)
    built = prompts.build(spec, bundle, case.input, pschema)
    refs = set(bundle.refs)
    adapter = get_provider(provider)
    sim = None
    if adapter.simulated:
        sim_input = SimulationInput(spec.name, case.input, tuple(bundle.refs), case.id, None)
        sim = {"output": spec.simulated_output(sim_input) if spec.simulated_output else {}, "seed": case.id}
    request = GenerateRequest(
        model=model or "simulated-structured-v1",
        system=built.system,
        messages=list(built.messages),
        max_output_tokens=spec.max_output_tokens,
        output_schema=pschema,
        schema_name=spec.name.replace(".", "_"),
        metadata={"eval_case": case.id},
        simulation=sim,
    )
    try:
        response = adapter.generate(request, credential or ProviderCredential())
    except ProviderError as err:
        return EvalResult(case.id, False, [f"provider error: {err.kind}"], simulated=adapter.simulated)
    cost = Decimal(0) if adapter.simulated else pricing.usage_cost(price, response.usage)
    output, errors = parse_output(response, spec, refs)
    failures = check_case(case, output, errors, refs, response.text)
    return EvalResult(case.id, not failures, failures, cost, response.simulated, output)


def run_dataset(name: str, *, provider: str = "simulated", model: str | None = None, **kw: Any) -> dict[str, Any]:
    meta, cases = load_dataset(name)
    results = [run_case(c, provider=provider, model=model, **kw) for c in cases]
    return {
        "dataset": meta["dataset"],
        "version": meta["version"],
        "provider": provider,
        "model": model,
        "simulated": get_provider(provider).simulated,
        "label": "Simulated" if get_provider(provider).simulated else None,
        "passed": sum(r.passed for r in results),
        "total": len(results),
        "cost_usd": str(sum((r.cost_usd for r in results), Decimal(0))),
        "results": [{"case": r.case_id, "passed": r.passed, "failures": r.failures} for r in results],
    }
