"""v0.5.1 integration: one usage path (provider ``parse_event`` → watchdog → lease renewal), completion
``cost_kind``, registration fallback for older servers and resource status in ``doctor``."""

from __future__ import annotations

import json
import os

import pytest

from fake_api import make_job
from pml_orchestrator import __version__, cli
from pml_orchestrator.providers.base import CommandContext
from pml_orchestrator.providers.simulated import SimulatedAdapter
from pml_orchestrator.runner import JobRunner, _command_context, _cost_kind
from pmlo_helpers import config_dict, write_toml


@pytest.fixture
def cfg_file(tmp_path, fake_api, git_repo):
    path = tmp_path / "config.toml"
    write_toml(path, config_dict(tmp_path, fake_api.url, git_repo))
    return path


def _token(tmp_path, fake_api):
    token = tmp_path / "token"
    token.write_text(fake_api.add_enrollment_token())
    os.chmod(token, 0o600)
    return token


def _assistant(msg_id: str, tokens_in: int, tokens_out: int) -> str:
    usage = {"input_tokens": tokens_in, "output_tokens": tokens_out}
    return json.dumps({"type": "assistant", "message": {"id": msg_id, "usage": usage}})


def test_version_is_0_5_1():
    assert __version__ == "0.5.1"


def test_provider_parsed_usage_is_the_single_usage_path(make_config, git_repo, state):
    class StubClient:
        def renew_lease(self, *args, **kwargs):
            return {"status": "running"}

    job = make_job(attempt=1, fence=1, lease_id="lse_usage", limits={"max_tokens": 1000})
    runner = JobRunner(job, config=make_config(repo=git_repo), client=StubClient(), state=state, worktrees=None)  # type: ignore[arg-type]
    runner.limits = {"max_tokens": 1000, "max_cost_usd": None}
    adapter = SimulatedAdapter()
    calls: list[dict] = []
    original = runner.report_usage
    runner.report_usage = lambda usage: (calls.append(usage), original(usage))  # type: ignore[method-assign]
    line = _assistant("m1", 300, 50)
    runner._on_output(adapter, "stdout", line)
    runner._on_output(adapter, "stderr", line)  # stderr is never parsed for usage
    assert adapter.usage_callback is None  # the runner does not use the callback: no double counting
    assert len(calls) == 1
    assert runner._usage["input_tokens"] == 300 and runner._usage["output_tokens"] == 50
    assert runner._cancel_reason is None
    big = _assistant("m2", 700, 10)
    runner._on_output(adapter, "stdout", big)
    assert runner._cancel_reason and "token limit reached locally" in runner._cancel_reason


def test_parser_errors_never_stop_output_handling(make_config, git_repo, state):
    class Broken:
        def parse_event(self, line):
            raise ValueError("bad parser")

    job = make_job(attempt=1, fence=1, lease_id="lse_broken")
    runner = JobRunner(job, config=make_config(repo=git_repo), client=None, state=state, worktrees=None)  # type: ignore[arg-type]
    runner._on_output(Broken(), "stdout", "anything")
    assert runner._usage == {}


def test_command_context_carries_the_cost_cap():
    ctx = _command_context("/w", "/p", 2.5)
    assert isinstance(ctx, CommandContext) and ctx.max_cost_usd == 2.5


def test_completion_cost_kind():
    assert _cost_kind({}, {"cost_enforcement": "subscription"}) == "subscription"
    assert _cost_kind({"provider_reported": {"cost_usd": 0.0}}, {}) == "provider_reported"
    assert _cost_kind({"provider_reported": {"total_tokens": 5}}, {"cost_enforcement": "bogus"}) is None
    assert _cost_kind({}, None) is None


def test_register_falls_back_to_v050_facts_for_an_old_server(cfg_file, fake_api, tmp_path, monkeypatch, capsys):
    import fake_api as fake_module

    monkeypatch.setattr(fake_module, "FACT_FIELDS", fake_module.FACT_FIELDS - {"resource_enforcement", "isolation"})
    assert cli.main(["--config", str(cfg_file), "register", "--token-file", str(_token(tmp_path, fake_api))]) == 0
    bodies = [r for r in fake_api.requests if r["kind"] == "register"]
    assert len(bodies) == 2
    assert "resource_enforcement" in bodies[0]["body"] and "isolation" in bodies[0]["body"]
    assert "resource_enforcement" not in bodies[1]["body"] and "isolation" not in bodies[1]["body"]
    assert "v0.5.0 shape" in capsys.readouterr().out


def test_register_sends_v051_facts_to_a_current_server(cfg_file, fake_api, tmp_path):
    assert cli.main(["--config", str(cfg_file), "register", "--token-file", str(_token(tmp_path, fake_api))]) == 0
    bodies = [r["body"] for r in fake_api.requests if r["kind"] == "register"]
    assert len(bodies) == 1 and bodies[0]["isolation"] in ("systemd_scope", "rlimit", "none")
    assert isinstance(bodies[0]["resource_enforcement"], dict)


def test_register_does_not_retry_other_errors(cfg_file, fake_api, tmp_path):
    token = tmp_path / "token"
    token.write_text("pmle_enr_00000000000000000000000000_" + "a" * 43)
    os.chmod(token, 0o600)
    assert cli.main(["--config", str(cfg_file), "register", "--token-file", str(token)]) == 1
    assert len([r for r in fake_api.requests if r["kind"] == "register"]) == 1


def test_doctor_reports_resource_enforcement_and_isolation(cfg_file, capsys):
    cli.main(["--config", str(cfg_file), "--json", "doctor"])
    checks = {c["check"]: c for c in json.loads(capsys.readouterr().out)}
    assert "isolation" in checks
    assert any(name.startswith("resource ") for name in checks)
