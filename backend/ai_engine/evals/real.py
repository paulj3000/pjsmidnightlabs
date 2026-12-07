"""Opt-in real-provider evaluation runner. NEVER runs in CI and is never called by tests.

Usage (operator workstation or a dedicated, budgeted environment)::

    PML_AI_EVAL_REAL=1 PML_AI_EVAL_MAX_USD=0.50 PML_AI_EVAL_API_KEY=... \\
        python -m ai_engine.evals.real --dataset engine_core --provider openai --model <model id from the catalog>

* Refuses to start unless ``PML_AI_EVAL_REAL=1`` and a positive ``PML_AI_EVAL_MAX_USD`` (at most 5) are set, and
  refuses when ``CI`` is set.
* Before every case the conservative reservation (input estimate + full output allowance x catalog price) is added
  to the running total; the run stops before a case that could exceed the cap. Models without a catalog price are
  refused.
* Bedrock uses the caller's AWS credentials; key-based providers read ``PML_AI_EVAL_API_KEY`` (never logged).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from decimal import Decimal

from ai_engine import catalog, features, pricing
from ai_engine.evals.runner import load_dataset, run_case
from ai_engine.providers.base import ProviderCredential

HARD_CAP_USD = Decimal("5")


def guard(env: dict[str, str]) -> Decimal:
    if env.get("CI"):
        raise SystemExit("refusing to call a real AI provider in CI")
    if env.get("PML_AI_EVAL_REAL") != "1":
        raise SystemExit("set PML_AI_EVAL_REAL=1 to run real-provider evaluations")
    try:
        cap = Decimal(env.get("PML_AI_EVAL_MAX_USD") or "0")
    except ArithmeticError as exc:
        raise SystemExit("PML_AI_EVAL_MAX_USD must be a number") from exc
    if not Decimal(0) < cap <= HARD_CAP_USD:
        raise SystemExit(f"PML_AI_EVAL_MAX_USD must be between 0 and {HARD_CAP_USD}")
    return cap


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ if env is None else env)
    cap = guard(env)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="engine_core")
    parser.add_argument("--provider", required=True, choices=[p for p in catalog.PROVIDERS if p != "simulated"])
    parser.add_argument("--model", required=True)
    args = parser.parse_args(argv)
    price = catalog.price(args.provider, args.model)
    if price is None:
        raise SystemExit("no catalog price for this model; refusing (the cost cap cannot be enforced)")
    credential = ProviderCredential(env.get("PML_AI_EVAL_API_KEY") or None, {})
    meta, cases = load_dataset(args.dataset)
    committed, rows = Decimal(0), []
    for case in cases:
        spec = features.get_feature(case.feature)
        ceiling = pricing.reservation_amount(price, 30_000, spec.max_output_tokens if spec else 2000)
        if committed + ceiling > cap:
            rows.append({"case": case.id, "skipped": "cost cap"})
            break
        result = run_case(case, provider=args.provider, model=args.model, credential=credential, price=price)
        committed += max(result.cost_usd, Decimal(0))
        rows.append(
            {"case": case.id, "passed": result.passed, "failures": result.failures, "cost": str(result.cost_usd)}
        )
    report = {
        "dataset": meta["dataset"],
        "version": meta["version"],
        "provider": args.provider,
        "model": args.model,
        "estimated_cost_usd": str(committed),
        "cost_note": "estimate from catalog prices",
        "results": rows,
    }
    print(json.dumps(report, indent=2))
    return 0 if all(r.get("passed") for r in rows) else 1


if __name__ == "__main__":  # pragma: no cover - manual tool
    sys.exit(main())
