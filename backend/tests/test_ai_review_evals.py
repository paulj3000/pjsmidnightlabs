"""v0.7 AI Code Review Manager evaluation dataset (``review_features``) against the simulated provider only: every
review feature, grounded evidence (validated by the engine), empty snapshots and prompt-injection canaries in diffs,
source files, prior findings, tool output and release data. No network, no cost."""

from __future__ import annotations

import urllib.request

import pytest

from ai_engine.evals import load_dataset, run_dataset

REVIEW_FEATURES = {"review.code", "review.security", "review.architecture", "review.release_readiness"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network attempted during evaluation")

    monkeypatch.setattr(urllib.request, "urlopen", boom)


def test_review_dataset_covers_every_feature_with_injection_cases():
    meta, cases = load_dataset("review_features")
    assert meta["version"]
    assert {c.feature for c in cases} == REVIEW_FEATURES
    injected = {c.feature for c in cases if c.expect.get("must_not_contain")}
    assert injected == REVIEW_FEATURES


def test_review_dataset_passes_against_simulated_provider():
    report = run_dataset("review_features")
    assert report["simulated"] is True and report["label"] == "Simulated" and report["cost_usd"] == "0"
    assert report["passed"] == report["total"], [r for r in report["results"] if not r["passed"]]
