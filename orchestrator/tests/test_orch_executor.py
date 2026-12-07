from __future__ import annotations

import sys
import threading
import time

import pytest

from pml_orchestrator.executor import CommandSpec, Execution, build_env, write_prompt_file


def _run(tmp_path, code: str, *, max_duration=30.0, max_output=1_000_000, env=None, cancel_after=None, prompt="hello"):
    prompt_path = write_prompt_file(tmp_path / "prompts", prompt)
    events: list[tuple[str, str]] = []
    ex = Execution(
        CommandSpec([sys.executable, "-c", code], prompt_via="stdin"),
        cwd=str(tmp_path),
        env=env or build_env([], [], {"PATH": "/usr/bin:/bin"}),
        prompt_path=prompt_path,
        max_duration_seconds=max_duration,
        max_output_bytes=max_output,
        on_output=lambda s, t: events.append((s, t)),
        grace_seconds=1,
        log_path=str(tmp_path / "logs" / "job.log"),
    )
    ex.start()
    if cancel_after is not None:
        threading.Timer(cancel_after, ex.cancel).start()
    return ex.wait(), events


def test_env_allowlist_and_denylist():
    environ = {
        "PATH": "/usr/bin",
        "HOME": "/home/u",
        "LANG": "C.UTF-8",
        "GIT_AUTHOR_NAME": "x",
        "SECRET_THING": "s",
        "AWS_SECRET_ACCESS_KEY": "k",
        "PML_HOST_CREDENTIAL": "c",
        "OPENAI_API_KEY": "o",
    }
    env = build_env(
        ["GIT_AUTHOR_NAME", "AWS_SECRET_ACCESS_KEY", "PML_HOST_CREDENTIAL", "OPENAI_API_KEY"],
        ["GIT_AUTHOR_NAME", "AWS_SECRET_ACCESS_KEY", "PML_HOST_CREDENTIAL"],
        environ,
    )
    assert env == {"PATH": "/usr/bin", "HOME": "/home/u", "LANG": "C.UTF-8", "GIT_AUTHOR_NAME": "x"}


@pytest.mark.usefixtures("requires_non_root")
def test_prompt_on_stdin_and_private_file(tmp_path):
    code = "import sys,os; d=sys.stdin.read(); print('got', len(d)); print(sorted(os.environ))"
    result, events = _run(tmp_path, code, prompt="secret plan")
    assert result.outcome == "completed" and result.exit_code == 0
    assert ("stdout", "got 11") in events
    assert "AWS" not in events[1][1]
    prompt_file = next((tmp_path / "prompts").iterdir())
    assert oct(prompt_file.stat().st_mode & 0o777) == "0o600"


@pytest.mark.usefixtures("requires_non_root")
def test_output_is_redacted_and_logged(tmp_path):
    result, events = _run(
        tmp_path,
        "print('token ghp_' + 'A'*36); import sys; print('Authorization: Bearer abcdefghijklmnopqrs', file=sys.stderr)",
    )
    text = " ".join(t for _, t in events)
    assert "ghp_" not in text and "abcdefghijklmnopqrs" not in text
    log = (tmp_path / "logs" / "job.log").read_text()
    assert "ghp_" not in log and "[REDACTED]" in log
    assert result.outcome == "completed"


@pytest.mark.usefixtures("requires_non_root")
def test_output_limit(tmp_path):
    result, events = _run(tmp_path, "for i in range(2000): print('x'*100)", max_output=10_000)
    assert result.truncated
    assert sum(len(t) for s, t in events if s == "stdout") <= 10_000
    assert any("output limit" in t for s, t in events if s == "event")


@pytest.mark.usefixtures("requires_non_root")
def test_timeout(tmp_path):
    start = time.monotonic()
    result, _ = _run(tmp_path, "import time; time.sleep(30)", max_duration=0.5)
    assert result.outcome == "timed_out"
    assert time.monotonic() - start < 10


@pytest.mark.usefixtures("requires_non_root")
def test_cancel_sigterm_then_sigkill(tmp_path):
    code = (
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); time.sleep(30)"
    )
    start = time.monotonic()
    result, _ = _run(tmp_path, code, cancel_after=0.5)
    assert result.outcome == "cancelled"
    assert result.side_effects_possible
    assert time.monotonic() - start < 10  # killed after the 1 s grace period


@pytest.mark.usefixtures("requires_non_root")
def test_failure_and_crash(tmp_path):
    result, _ = _run(tmp_path, "import sys; sys.exit(3)")
    assert result.outcome == "failed" and result.exit_code == 3
    result, _ = _run(tmp_path, "import os,signal; os.kill(os.getpid(), signal.SIGKILL)")
    assert result.outcome == "interrupted" and result.signal == 9 and result.side_effects_possible
