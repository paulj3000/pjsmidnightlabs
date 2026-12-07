from __future__ import annotations

import os
import stat

import pytest

from pml_orchestrator.config import ProviderConfig, parse_config
from pml_orchestrator.providers import CommandContext, adapter_for_job
from pml_orchestrator.providers.claude_code import ClaudeCodeAdapter
from pml_orchestrator.providers.codex import CodexAdapter
from pml_orchestrator.providers.copilot import CopilotAdapter
from pml_orchestrator.providers.simulated import SimulatedAdapter
from pml_orchestrator.safety import FORBIDDEN_ARG_FRAGMENTS, SafetyError, check_argv_safe

CTX = CommandContext(worktree="/work/wt/job-1", prompt_path="/state/prompts/p.txt")
AGENT = "agp_" + "a" * 26


@pytest.fixture
def fake_bin(tmp_path):
    def _make(name: str) -> str:
        path = tmp_path / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("#!/bin/sh\necho 1.2.3\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    return _make


def _no_bypass(argv: list[str]) -> None:
    joined = " ".join(argv).lower()
    for fragment in FORBIDDEN_ARG_FRAGMENTS:
        assert fragment not in joined


def test_claude_code_argv(fake_bin):
    cfg = ProviderConfig(
        name="claude_code",
        enabled=True,
        binary=fake_bin("claude"),
        allowed_models=["m-large"],
        allowed_tools=["Read", "Edit"],
    )
    adapter = ClaudeCodeAdapter(cfg)
    spec = adapter.build_command(
        "claude_code_print", {"model": "m-large", "max_turns": 5, "allowed_tools": ["Read"]}, CTX
    )
    expected = ["-p", "--output-format", "stream-json", "--verbose", "--max-turns", "5", "--model", "m-large"]
    assert spec.argv[1:] == [*expected, "--allowedTools", "Read"]
    assert spec.prompt_via == "stdin" and CTX.prompt_path not in spec.argv
    assert "--permission-mode" not in spec.argv
    _no_bypass(spec.argv)
    cfg.permission_mode = "acceptEdits"
    spec = adapter.build_command("claude_code_print", {}, CTX)
    assert spec.argv[-2:] == ["--permission-mode", "acceptEdits"]
    _no_bypass(spec.argv)
    assert adapter.version() == "1.2.3"


@pytest.mark.parametrize(
    "params",
    [
        {"allowed_tools": ["Bash"]},  # not allowed locally
        {"allowed_tools": ["Read,Bash"]},
        {"model": "other"},
        {"model": "m; rm -rf /"},
        {"max_turns": 10_000},
        {"sandbox": "workspace-write"},  # not a claude parameter
        {"command": "rm -rf /"},
        {"permission_mode": "bypassPermissions"},
    ],
)
def test_claude_code_rejects_unsafe_params(fake_bin, params):
    cfg = ProviderConfig(
        name="claude_code", enabled=True, binary=fake_bin("claude"), allowed_models=["m-large"], allowed_tools=["Read"]
    )
    with pytest.raises(SafetyError):
        ClaudeCodeAdapter(cfg).build_command("claude_code_print", params, CTX)


def test_codex_argv_and_sandbox(fake_bin):
    cfg = ProviderConfig(name="codex", enabled=True, binary=fake_bin("codex"), allowed_models=["m-code"])
    adapter = CodexAdapter(cfg)
    spec = adapter.build_command("codex_exec", {"model": "m-code"}, CTX)
    assert spec.argv[1:] == [
        "exec",
        "-",
        "--json",
        "--sandbox",
        "workspace-write",
        "-C",
        CTX.worktree,
        "--model",
        "m-code",
    ]
    _no_bypass(spec.argv)
    for bad in ("danger-full-access", "read-only"):  # read-only is not in the default local allowlist
        with pytest.raises(SafetyError):
            adapter.build_command("codex_exec", {"sandbox": bad}, CTX)
    with pytest.raises(SafetyError):
        adapter.build_command("claude_code_print", {}, CTX)


def test_codex_parse_output():
    lines = [
        '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}',
        '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}',
    ]
    assert CodexAdapter().parse_output(lines) == {
        "summary": "done",
        "usage": {"provider_reported": {"input_tokens": 10, "output_tokens": 5}},
    }


def test_disabled_or_missing_provider_refused(tmp_path):
    with pytest.raises(SafetyError, match="disabled"):
        ClaudeCodeAdapter(ProviderConfig(name="claude_code")).build_command("claude_code_print", {}, CTX)
    cfg = ProviderConfig(name="claude_code", enabled=True, binary=str(tmp_path / "nope"))
    with pytest.raises(SafetyError, match="not installed"):
        ClaudeCodeAdapter(cfg).build_command("claude_code_print", {}, CTX)


def test_copilot_unverified_requires_explicit_opt_in(fake_bin):
    with pytest.raises(SafetyError, match="unverified"):
        CopilotAdapter(ProviderConfig(name="copilot_cli", enabled=True)).build_command("copilot_prompt", {}, CTX)
    binary = fake_bin("copilot")
    cfg = ProviderConfig(
        name="copilot_cli",
        enabled=True,
        acknowledged_unverified=True,
        argv=[binary, "--prompt-file", "{prompt_file}"],
        prompt_via="file",
    )
    spec = CopilotAdapter(cfg).build_command("copilot_prompt", {}, CTX)
    assert spec.argv == [binary, "--prompt-file", CTX.prompt_path]
    assert CopilotAdapter(cfg).detect().verified is False


def test_custom_adapter_only_from_local_config(fake_bin):
    binary = fake_bin("myagent")
    cfg = parse_config(
        {
            "api_url": "https://x.example.com",
            "custom_adapters": {
                "mine": {"argv": [binary, "--file", "{prompt_file}", "--dir={worktree}"], "allowed_models": ["m1"]}
            },
            "agents": {AGENT: {"custom_adapter": "mine"}},
        }
    )
    adapter = adapter_for_job(cfg, "custom", AGENT)
    spec = adapter.build_command("custom_local", {"model": "m1"}, CTX)
    assert spec.argv == [binary, "--file", CTX.prompt_path, f"--dir={CTX.worktree}"]
    assert spec.prompt_via == "file"
    with pytest.raises(SafetyError):  # an agent without a local adapter
        adapter_for_job(cfg, "custom", "agp_" + "z" * 26)
    for params in ({"command": "/bin/sh -c id"}, {"argv": ["/bin/sh"]}, {"template": "x"}):
        with pytest.raises(SafetyError):
            adapter.build_command("custom_local", params, CTX)
    with pytest.raises(SafetyError):
        adapter.build_command("my_template_from_the_website", {}, CTX)


def test_check_argv_safe_blocks_bypass_flags():
    for argv in (
        ["claude", "--dangerously-skip-permissions"],
        ["claude", "--permission-mode", "bypassPermissions"],
        ["codex", "--dangerously-bypass-approvals-and-sandbox"],
        ["codex", "-s", "danger-full-access"],
    ):
        with pytest.raises(SafetyError):
            check_argv_safe(argv)


def test_simulated_adapter(tmp_path):
    adapter = SimulatedAdapter(ProviderConfig(name="simulated", enabled=True))
    spec = adapter.build_command("simulated_success", {}, CTX)
    assert spec.argv[1] == "-I" and os.path.isabs(spec.argv[2])
    assert adapter.detect().available
    with pytest.raises(SafetyError):
        SimulatedAdapter(ProviderConfig(name="simulated")).build_command("simulated_success", {}, CTX)
    out = adapter.parse_output(['{"type":"result","result":"ok","total_cost_usd":0.5,"usage":{"input_tokens":3}}'])
    assert out == {"summary": "ok", "usage": {"provider_reported": {"input_tokens": 3, "cost_usd": 0.5}}}


def test_reported_provider_version_is_a_token():
    from pml_orchestrator.providers.base import ProviderStatus, fact_version

    assert fact_version("2.1.0 (Claude Code)") == "2.1.0"
    assert fact_version("codex-cli 0.46.0") == "0.46.0"
    assert fact_version("simulated 0.5.0-dev.1") == "0.5.0-dev.1"
    assert fact_version("unknown") is None and fact_version(None) is None
    assert ProviderStatus("simulated", True, version="simulated 0.5.0").to_fact()["version"] == "0.5.0"
