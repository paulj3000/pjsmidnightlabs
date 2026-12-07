"""AI evaluation framework (v0.6). See docs/ai/evaluation.md.

* ``run_dataset(name, provider="simulated")`` — CI path: simulated provider, no network, no cost.
* ``python -m ai_engine.evals.real`` — opt-in real-provider runner (``PML_AI_EVAL_REAL=1`` plus a cost cap); refuses to
  run in CI. Never invoked by tests.
"""

from ai_engine.evals.runner import EvalCase, check_case, load_dataset, run_dataset

__all__ = ["EvalCase", "check_case", "load_dataset", "run_dataset"]
