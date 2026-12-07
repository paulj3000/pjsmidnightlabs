"""v0.6 AI Project Manager evaluation dataset (``pm_features``) against the simulated provider only: every PM
feature, grounded evidence (validated by the engine), empty data and prompt-injection canaries. No network, no
cost. Real-provider runs use the opt-in runner (docs/ai/evaluation.md) and are never part of CI."""

from __future__ import annotations

import urllib.request

import pytest

from ai_engine.evals import load_dataset, run_dataset

PM_FEATURES = {
    "pm.project_status",
    "pm.portfolio",
    "pm.prioritization",
    "pm.requirements",
    "pm.development_plan",
    "pm.risks",
    "pm.report",
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network attempted during evaluation")

    monkeypatch.setattr(urllib.request, "urlopen", boom)


def test_pm_dataset_covers_every_feature_with_injection_cases():
    meta, cases = load_dataset("pm_features")
    assert meta["version"]
    assert {c.feature for c in cases} == PM_FEATURES
    injected = {c.feature for c in cases if c.expect.get("must_not_contain")}
    assert injected == PM_FEATURES


def test_pm_dataset_passes_against_simulated_provider():
    report = run_dataset("pm_features")
    assert report["simulated"] is True and report["label"] == "Simulated" and report["cost_usd"] == "0"
    assert report["passed"] == report["total"], [r for r in report["results"] if not r["passed"]]
