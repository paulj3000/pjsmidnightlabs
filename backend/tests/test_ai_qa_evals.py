"""v0.7 AI QA Manager evaluation dataset (``qa_features``) against the simulated provider only: every QA feature,
grounded evidence (validated by the engine), empty data and prompt-injection canaries planted in defects, failure
messages, evidence notes, tester observations and CI logs. No network, no cost. Real-provider runs use the opt-in
runner (docs/ai/evaluation.md) and are never part of CI; simulated results are not proof of real model quality."""

from __future__ import annotations

import urllib.request

import pytest

from ai_engine import features
from ai_engine.evals import load_dataset, run_dataset


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network attempted during evaluation")

    monkeypatch.setattr(urllib.request, "urlopen", boom)


def test_qa_dataset_covers_every_feature_with_injection_cases():
    meta, cases = load_dataset("qa_features")
    assert meta["version"]
    qa_features = {f.name for f in features.list_features() if f.subsystem == "qa"}
    assert {c.feature for c in cases} == qa_features
    injected = {c.feature for c in cases if c.expect.get("must_not_contain")}
    assert injected == qa_features


def test_qa_dataset_passes_against_simulated_provider():
    report = run_dataset("qa_features")
    assert report["simulated"] is True and report["label"] == "Simulated" and report["cost_usd"] == "0"
    assert report["passed"] == report["total"], [r for r in report["results"] if not r["passed"]]
