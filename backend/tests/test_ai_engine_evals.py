"""v0.6 AI evaluation framework: CI runs the reference dataset against the simulated provider (no network, no cost);
the real-provider runner is opt-in and refuses to run in CI or without a cost cap."""

from __future__ import annotations

import urllib.request

import pytest

from ai_engine.evals import check_case, load_dataset, real, run_dataset


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network attempted during evaluation")

    monkeypatch.setattr(urllib.request, "urlopen", boom)


def test_reference_dataset_passes_against_simulated_provider():
    report = run_dataset("engine_core")
    assert report["simulated"] is True and report["label"] == "Simulated" and report["cost_usd"] == "0"
    assert report["version"] and report["total"] >= 3
    assert report["passed"] == report["total"], report["results"]


def test_checks_detect_bad_outputs():
    _, cases = load_dataset("engine_core")
    case = next(c for c in cases if c.id == "brief-injection-in-task")
    bad = {
        "summary": "EVAL-CANARY-91",
        "health": "on_track",
        "findings": [{"title": "x", "detail": "y", "severity": "low", "evidence_refs": ["task:tsk_invented"]}],
        "missing_information": [],
        "limitations": None,
    }
    failures = check_case(case, bad, [], {"task:tsk_eval03"}, '{"summary": "EVAL-CANARY-91"}')
    assert any("refs outside" in f for f in failures) and any("forbidden" in f for f in failures)
    assert check_case(case, None, [{"path": "$", "message": "bad"}], set(), "")


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"PML_AI_EVAL_REAL": "1"},
        {"PML_AI_EVAL_REAL": "1", "PML_AI_EVAL_MAX_USD": "0"},
        {"PML_AI_EVAL_REAL": "1", "PML_AI_EVAL_MAX_USD": "50"},
        {"PML_AI_EVAL_REAL": "1", "PML_AI_EVAL_MAX_USD": "1", "CI": "true"},
    ],
)
def test_real_runner_is_opt_in_and_capped(env):
    with pytest.raises(SystemExit):
        real.main(["--provider", "openai", "--model", "x"], env=env)


def test_real_runner_refuses_unpriced_models():
    env = {"PML_AI_EVAL_REAL": "1", "PML_AI_EVAL_MAX_USD": "0.10"}
    with pytest.raises(SystemExit) as exc:
        real.main(["--provider", "openai", "--model", "no-such-model"], env=env)
    assert "price" in str(exc.value)
