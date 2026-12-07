"""Provider capability detection, official auth status probes and structured event parsing.

All provider output here is SYNTHETIC: it follows the documented/source schemas recorded in
docs/orchestrator/provider-cli-verification.md. Nothing in this file runs a real provider CLI.
"""

from __future__ import annotations

import json
import stat

import pytest

from pml_orchestrator import cli
from pml_orchestrator.config import ConfigError, ProviderConfig, parse_config
from pml_orchestrator.providers import CommandContext, provider_statuses
from pml_orchestrator.providers import base as provider_base
from pml_orchestrator.providers.claude_code import ClaudeCodeAdapter
from pml_orchestrator.providers.codex import CodexAdapter
from pml_orchestrator.providers.copilot import CopilotAdapter
from pml_orchestrator.providers.simulated import SimulatedAdapter
from pml_orchestrator.safety import SafetyError

CTX = CommandContext(worktree="/work/wt/job-1", prompt_path="/state/prompts/p.txt")


@pytest.fixture(autouse=True)
def _clear_auth_cache():
    provider_base._AUTH_CACHE.clear()
    yield
    provider_base._AUTH_CACHE.clear()


@pytest.fixture
def fake_cli(tmp_path):
    """A fake CLI: prints a version, answers ``auth status`` / ``login status`` and records every argv.

    Any other invocation (a prompt or a job) writes PROMPT-EXECUTED to the record file, so tests can assert that
    diagnostics never start one.
    """

    def _make(name: str, *, version: str, auth_rc: int = 0, auth_out: str = "", auth_err: str = "") -> tuple:
        record = tmp_path / f"{name}.calls"
        path = tmp_path / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(
            "#!/bin/sh\n"
            f'echo "$@" >> "{record}"\n'
            'if [ "$1" = "--version" ]; then echo "' + version + '"; exit 0; fi\n'
            'if [ "$1 $2" = "auth status" ] || [ "$1 $2" = "login status" ]; then\n'
            f"  printf '%s' '{auth_out}'\n"
            f"  printf '%s\\n' '{auth_err}' >&2\n"
            f"  exit {auth_rc}\n"
            "fi\n"
            f'echo PROMPT-EXECUTED >> "{record}"\n'
            "exit 0\n"
        )
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path), record

    return _make


# ---------------------------------------------------------------- Claude Code: auth status (documented)


def test_claude_auth_status_uses_documented_command_and_exit_codes(fake_cli):
    binary, record = fake_cli(
        "claude", version="2.1.300 (Claude Code)", auth_out='{"loggedIn": true, "authMethod": "claude.ai"}'
    )
    adapter = ClaudeCodeAdapter(ProviderConfig(name="claude_code", enabled=True, binary=binary))
    status = adapter.detect(check_auth=True)
    assert status.auth_status == "authenticated" and status.authenticated is True
    caps = status.capabilities
    assert caps["cost_enforcement"] == "subscription"  # claude.ai login: subscription usage
    assert caps["usage_reporting"] == "tokens_and_cost" and caps["live_usage"] is True
    assert caps["installed"] and caps["execution_available"] and caps["version"] == "2.1.300"
    calls = record.read_text().splitlines()
    assert calls == ["--version", "auth status"] and "PROMPT-EXECUTED" not in record.read_text()
    assert status.to_fact()["capabilities"]["auth_status"] == "authenticated"


def test_claude_auth_status_not_logged_in_and_unparseable(fake_cli):
    binary, _ = fake_cli("claude", version="2.1.300", auth_rc=1, auth_out='{"loggedIn": false, "authMethod": "none"}')
    adapter = ClaudeCodeAdapter(ProviderConfig(name="claude_code", enabled=True, binary=binary))
    status = adapter.detect(check_auth=True)
    assert status.auth_status == "unauthenticated" and status.authenticated is False
    assert status.capabilities["cost_enforcement"] == "provider_reported"
    # exit 1 without the documented JSON is not trusted
    binary, _ = fake_cli("claude2", version="2.1.300", auth_rc=1, auth_out="error: unknown command")
    adapter = ClaudeCodeAdapter(ProviderConfig(name="claude_code", enabled=True, binary=binary))
    assert adapter.detect(check_auth=True).auth_status == "unknown"


def test_claude_auth_status_not_run_on_old_versions_or_by_default(fake_cli):
    binary, record = fake_cli("claude", version="2.0.10 (Claude Code)", auth_out='{"authMethod": "api_key"}')
    adapter = ClaudeCodeAdapter(ProviderConfig(name="claude_code", enabled=True, binary=binary))
    status = adapter.detect(check_auth=True)
    assert status.auth_status == "unknown" and "2.1.41" in (status.auth_detail or "")
    assert record.read_text().splitlines() == ["--version"]  # 'auth status' predates 2.1.41: never invoked
    binary, record = fake_cli("claude-new", version="2.1.300", auth_out='{"authMethod": "api_key"}')
    status = ClaudeCodeAdapter(ProviderConfig(name="claude_code", enabled=True, binary=binary)).detect()
    assert status.auth_status == "unknown" and record.read_text().splitlines() == ["--version"]


def test_auth_results_are_cached_for_heartbeats(fake_cli):
    binary, record = fake_cli("claude", version="2.1.300", auth_out='{"authMethod": "api_key"}')
    cfg = ProviderConfig(name="claude_code", enabled=True, binary=binary, check_auth=True)
    for _ in range(3):
        assert ClaudeCodeAdapter(cfg).detect().auth_status == "authenticated"
    assert record.read_text().splitlines().count("auth status") == 1
    ClaudeCodeAdapter(cfg).detect(check_auth=True, fresh_auth=True)
    assert record.read_text().splitlines().count("auth status") == 2


# ---------------------------------------------------------------- Claude Code: stream-json events (documented)

CLAUDE_STREAM = [
    {"type": "system", "subtype": "init", "session_id": "s", "model": "m", "tools": [], "permissionMode": "default"},
    {
        "type": "system",
        "subtype": "api_retry",
        "attempt": 1,
        "max_retries": 10,
        "retry_delay_ms": 500,
        "error_status": 529,
        "error": "overloaded",
    },
    {
        "type": "assistant",
        "message": {"id": "msg_1", "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 50}},
        "parent_tool_use_id": None,
    },
    # a second assistant message of the same API call (same message.id) must not double-count
    {
        "type": "assistant",
        "message": {"id": "msg_1", "usage": {"input_tokens": 100, "output_tokens": 25, "cache_read_input_tokens": 50}},
        "parent_tool_use_id": None,
    },
    {"type": "system", "subtype": "permission_denied", "tool_name": "Bash", "tool_use_id": "t1", "message": "no"},
    {"type": "assistant", "message": {"id": "msg_2", "usage": {"input_tokens": 200, "output_tokens": 5}}},
    {"type": "system", "subtype": "informational", "content": "settings skipped", "level": "warning"},
    {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning"}},
    {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "num_turns": 2,
        "result": "Done",
        "total_cost_usd": 0.0123,
        "usage": {"input_tokens": 300, "output_tokens": 30},
        "modelUsage": {
            "model-a": {
                "inputTokens": 300,
                "outputTokens": 30,
                "cacheReadInputTokens": 50,
                "cacheCreationInputTokens": 0,
                "webSearchRequests": 0,
                "costUSD": 0.0123,
                "contextWindow": 1,
                "maxOutputTokens": 1,
            },
            "model-b": {"inputTokens": 20, "outputTokens": 2, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0},
        },
    },
]


def test_claude_parse_event_kinds_and_usage_callback():
    adapter = ClaudeCodeAdapter()
    seen: list[dict] = []
    adapter.usage_callback = seen.append
    events = [adapter.parse_event(json.dumps(e)) for e in CLAUDE_STREAM]
    kinds = [e["kind"] for e in events]
    assert kinds == ["progress", "warning", "usage", "usage", "warning", "usage", "warning", "warning", "completion"]
    assert "overloaded" in events[1]["message"] and "Bash" in events[4]["message"]
    assert events[3]["usage"] == {
        "input_tokens": 100,
        "output_tokens": 25,
        "cache_read_input_tokens": 50,
        "total_tokens": 175,
    }
    assert events[5]["usage"]["input_tokens"] == 300 and events[5]["usage"]["output_tokens"] == 30
    assert "cost_usd" not in events[5]["usage"]  # Claude Code reports cost only with the result
    final = events[-1]
    assert final["is_error"] is False
    assert final["usage"] == {
        "input_tokens": 320,
        "output_tokens": 32,
        "cache_read_input_tokens": 50,
        "cache_creation_input_tokens": 0,
        "cost_usd": 0.0123,
        "total_tokens": 402,
    }
    assert seen[-1] == final["usage"] and len(seen) == 4  # called only when the cumulative usage changed
    assert adapter.usage == final["usage"]
    assert adapter.parse_event("") is None and adapter.parse_event("plain text line") == {"kind": "progress"}
    assert adapter.parse_event("{not json") == {"kind": "progress"}


def test_claude_error_events():
    adapter = ClaudeCodeAdapter()
    err = adapter.parse_event(json.dumps({"type": "assistant", "message": {"id": "m"}, "error": "billing_error"}))
    assert err["kind"] == "error" and "billing_error" in err["message"]
    rejected = adapter.parse_event(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}))
    assert rejected["kind"] == "error"
    result = adapter.parse_event(
        json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 5.01})
    )
    assert result["kind"] == "completion" and result["is_error"] and "error_max_budget_usd" in result["message"]
    assert result["usage"] == {"cost_usd": 5.01}
    # a broken callback never breaks parsing
    adapter.usage_callback = lambda _u: 1 / 0
    adapter.parse_event(json.dumps({"type": "assistant", "message": {"id": "x", "usage": {"output_tokens": 1}}}))


def test_claude_budget_flag_from_job_limits(fake_cli):
    binary, _ = fake_cli("claude", version="2.1.300")
    cfg = ProviderConfig(name="claude_code", enabled=True, binary=binary)
    adapter = ClaudeCodeAdapter(cfg)
    spec = adapter.build_command("claude_code_print", {}, CommandContext("/w", "/p", max_cost_usd=2.5))
    assert spec.argv[-2:] == ["--max-budget-usd", "2.50"]
    assert "--verbose" in spec.argv and spec.argv[spec.argv.index("--output-format") + 1] == "stream-json"
    for bad in (None, 0, -1, True, "5"):
        spec = adapter.build_command("claude_code_print", {}, CommandContext("/w", "/p", max_cost_usd=bad))
        assert "--max-budget-usd" not in spec.argv
    cfg.pass_budget_limit = False
    spec = adapter.build_command("claude_code_print", {}, CommandContext("/w", "/p", max_cost_usd=2.5))
    assert "--max-budget-usd" not in spec.argv


# ---------------------------------------------------------------- Codex: --json events (open-source CLI schema)

CODEX_STREAM = [
    {"type": "thread.started", "thread_id": "th_1"},
    {"type": "turn.started"},
    {
        "type": "item.started",
        "item": {"id": "i0", "type": "command_execution", "command": "ls", "status": "in_progress"},
    },
    {"type": "item.updated", "item": {"id": "i1", "type": "todo_list", "items": [{"text": "a", "completed": False}]}},
    {"type": "item.completed", "item": {"id": "i2", "type": "error", "message": "model rerouted: a -> b"}},
    {"type": "item.completed", "item": {"id": "i3", "type": "reasoning", "text": "thinking"}},
    {"type": "item.completed", "item": {"id": "i4", "type": "file_change", "changes": [], "status": "completed"}},
    {
        "type": "item.completed",
        "item": {"id": "i5", "type": "command_execution", "command": "rm", "status": "declined", "exit_code": None},
    },
    {"type": "error", "message": "stream disconnected; retrying"},
    {"type": "item.completed", "item": {"id": "i6", "type": "agent_message", "text": "All done"}},
    {
        "type": "turn.completed",
        "usage": {
            "input_tokens": 1200,
            "cached_input_tokens": 200,
            "cache_write_input_tokens": 0,
            "output_tokens": 300,
            "reasoning_output_tokens": 100,
        },
    },
]


def test_codex_parse_event_kinds_and_usage():
    adapter = CodexAdapter()
    seen: list[dict] = []
    adapter.usage_callback = seen.append
    events = [adapter.parse_event(json.dumps(e)) for e in CODEX_STREAM]
    kinds = [e["kind"] for e in events]
    assert kinds == [
        "progress",
        "progress",
        "progress",
        "progress",
        "warning",
        "progress",
        "progress",
        "warning",
        "error",
        "progress",
        "completion",
    ]
    assert "rerouted" in events[4]["message"] and "retrying" in events[8]["message"]
    usage = events[-1]["usage"]
    assert usage == {
        "input_tokens": 1200,
        "cached_input_tokens": 200,
        "cache_write_input_tokens": 0,
        "output_tokens": 300,
        "reasoning_output_tokens": 100,
        "total_tokens": 1500,
    }
    assert seen == [usage] and "cost_usd" not in usage  # Codex reports tokens, never cost
    failed = adapter.parse_event(json.dumps({"type": "turn.failed", "error": {"message": "quota exceeded"}}))
    assert failed == {"kind": "error", "final": True, "message": "quota exceeded"}


def test_codex_parse_output_takes_last_cumulative_usage():
    lines = [
        '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}',
        '{"type":"turn.completed","usage":{"input_tokens":25,"output_tokens":9}}',
    ]
    assert CodexAdapter().parse_output(lines)["usage"] == {
        "provider_reported": {"input_tokens": 25, "output_tokens": 9}
    }


@pytest.mark.parametrize(
    ("rc", "err", "expected", "cost"),
    [
        (0, "Logged in using ChatGPT", "authenticated", "subscription"),
        (0, "API key configured - sk-***abcd", "authenticated", "unknown"),
        (1, "Not logged in", "unauthenticated", "unknown"),
        (1, "Error checking login status: boom", "unknown", "unknown"),
    ],
)
def test_codex_login_status(fake_cli, rc, err, expected, cost):
    binary, record = fake_cli("codex", version="codex-cli 0.130.0", auth_rc=rc, auth_err=err)
    status = CodexAdapter(ProviderConfig(name="codex", enabled=True, binary=binary)).detect(check_auth=True)
    assert status.auth_status == expected and status.capabilities["cost_enforcement"] == cost
    assert status.capabilities["resource_isolation"] == "provider_sandbox"
    assert "sk-" not in json.dumps(status.to_fact()) and "sk-" not in (status.auth_detail or "")
    assert record.read_text().splitlines() == ["--version", "login status"]


# ---------------------------------------------------------------- Copilot CLI: unverified, never bypass


@pytest.mark.parametrize("flag", ["--allow-all", "--allow-all-tools", "--allow-all-urls", "--yolo", "--ALLOW-ALL"])
def test_copilot_bypass_options_refused_in_config(flag):
    data = {
        "api_url": "https://x.example.com",
        "providers": {
            "copilot_cli": {
                "enabled": True,
                "acknowledged_unverified": True,
                "argv": ["/usr/bin/copilot", "-p", "{prompt_file}", flag],
            }
        },
    }
    with pytest.raises(ConfigError):
        parse_config(data)


def test_copilot_capabilities_and_build_refusal(fake_cli):
    binary, _ = fake_cli("copilot", version="1.0.122")
    status = CopilotAdapter(ProviderConfig(name="copilot_cli")).detect(check_auth=True)
    assert status.capabilities["execution_available"] is False and status.capabilities["verified"] is False
    cfg = ProviderConfig(
        name="copilot_cli", enabled=True, acknowledged_unverified=True, argv=[binary, "-p", "x", "--allow-all-urls"]
    )
    with pytest.raises(SafetyError):
        CopilotAdapter(cfg).build_command("copilot_prompt", {}, CTX)
    cfg.argv = [binary, "--prompt-file", "{prompt_file}"]
    status = CopilotAdapter(cfg).detect(check_auth=True)
    assert status.auth_status == "unknown" and status.capabilities["execution_available"] is True
    assert CopilotAdapter(cfg).parse_event('{"type":"session.warning"}')["kind"] == "warning"
    assert CopilotAdapter(cfg).parse_event('{"type":"session.error"}')["kind"] == "error"


# ---------------------------------------------------------------- simulated + registry


def test_simulated_stream_is_parsed_with_usage():
    adapter = SimulatedAdapter()
    final = adapter.parse_event(
        json.dumps({"type": "result", "subtype": "success", "total_cost_usd": 0.0, "usage": {"input_tokens": 3}})
    )
    assert final["kind"] == "completion" and adapter.usage == {"input_tokens": 3, "cost_usd": 0.0, "total_tokens": 3}


def test_provider_statuses_only_and_facts():
    cfg = parse_config({"api_url": "https://x.example.com"})
    statuses = provider_statuses(cfg)
    assert {s.provider for s in statuses} >= {"claude_code", "codex", "copilot_cli", "simulated"}
    for s in statuses:
        fact = s.to_fact()
        assert set(fact) == {"provider", "available", "version", "authenticated", "capabilities"}
        assert fact["capabilities"]["auth_status"] in provider_base.AUTH_STATES
        assert fact["capabilities"]["cost_enforcement"] in provider_base.COST_ENFORCEMENT_KINDS
    assert [s.provider for s in provider_statuses(cfg, only="simulated")] == ["simulated"]


# ---------------------------------------------------------------- CLI: doctor / providers / config validate


@pytest.fixture
def cfg_with_fake_claude(tmp_path, fake_cli):
    binary, record = fake_cli("claude", version="2.1.300 (Claude Code)", auth_out='{"authMethod": "api_key"}')
    path = tmp_path / "config.toml"
    path.write_text(
        f'api_url = "http://127.0.0.1:9"\n'
        f'[state]\ndir = "{tmp_path}/state"\ndata_dir = "{tmp_path}/data"\n'
        f'[providers.claude_code]\nenabled = true\nbinary = "{binary}"\n'
    )
    path.chmod(0o600)
    return path, record


def test_doctor_provider_check_auth_never_runs_a_prompt(cfg_with_fake_claude, capsys):
    path, record = cfg_with_fake_claude
    cli.main(["--config", str(path), "--json", "doctor", "--provider", "claude_code", "--check-auth"])
    checks = {c["check"]: c for c in json.loads(capsys.readouterr().out)}
    assert checks["provider claude_code"]["status"] == "ok"
    assert "authenticated" in checks["provider claude_code"]["detail"]
    assert "provider codex" not in checks and "git" not in checks  # --provider limits the report
    assert "execution available: yes" in checks["provider claude_code capabilities"]["detail"]
    calls = record.read_text()
    assert "PROMPT-EXECUTED" not in calls and "-p" not in calls.split()
    assert set(calls.splitlines()) == {"--version", "auth status"}
    # without --check-auth no auth command runs
    record.write_text("")
    cli.main(["--config", str(path), "--json", "doctor", "--provider", "claude_code"])
    capsys.readouterr()
    assert record.read_text().splitlines() == ["--version"]


def test_providers_and_config_validate_commands(cfg_with_fake_claude, capsys):
    path, _ = cfg_with_fake_claude
    assert cli.main(["--config", str(path), "--json", "providers"]) == 0
    rows = {r["provider"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["claude_code"]["installed"] is True and rows["claude_code"]["auth_status"] == "unknown"
    assert rows["copilot_cli"]["execution_available"] is False
    assert cli.main(["--config", str(path), "config", "validate"]) == 0
    assert "configuration is valid" in capsys.readouterr().out
    path.write_text('api_url = "http://example.com"\n')
    assert cli.main(["--config", str(path), "config", "validate"]) == 2


@pytest.mark.parametrize(
    ("server", "status"),
    [
        ({"min_orchestrator_version": "0.0.1"}, "ok"),
        ({"min_orchestrator_version": "99.0.0"}, "fail"),
        ({}, "warn"),
        (None, "warn"),
    ],
)
def test_version_compatibility_check(server, status):
    assert cli.version_compatibility_check(server)["status"] == status
