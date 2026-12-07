# ruff: noqa: E501
"""Fake ``opencode`` binaries (1.x and 2.x) for the adapter tests. No AI, no network, no credentials.

``--version`` and ``run --help`` print what the real CLIs printed during the research (``fixtures/opencode``:
``opencode-ai@1.19.6`` prints ``1.19.6``; ``@opencode/cli@2.4.5`` prints ``opencode v2.4.5``; the help texts are
the raw captures). ``run`` prints a JSON event stream shaped like the one the real CLIs emit (types and fields
from the 1.19.6 bundle and the 2.4.5 source: ``step_start``, ``text``, ``tool_use``, ``step_finish`` with
``tokens``/``cost``, ``error``, ``retry``) and records its argv, cwd, environment, stdin and generated config in a
JSON file so tests can check exactly what the adapter launched.

The scenario comes from the prompt (stdin): ``SCENARIO:<name>``. With ``--standalone`` (2.x) the fake starts a
child "private server" process first, like the real 2.x CLI, so process-group termination can be tested.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "opencode"

_SCRIPT = r"""
import json, os, signal, subprocess, sys, time

FLAVOR = {flavor!r}
VERSION = {version!r}
RECORD = {record!r}
FIXTURES = {fixtures!r}
SECRET_VARS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY")


def emit(kind, sid="ses_fake123", **payload):
    sys.stdout.write(json.dumps({{"type": kind, "timestamp": int(time.time() * 1000), "sessionID": sid, **payload}}) + "\n")
    sys.stdout.flush()


def step(n, cost=0.0015, inp=1200, out=300, reasoning=0, read=100, write=0):
    emit("step_start", part={{"id": f"prt_s{{n}}", "type": "step-start"}})
    emit("step_finish", part={{"id": f"prt_f{{n}}", "type": "step-finish", "reason": "stop", "cost": cost,
         "tokens": {{"input": inp, "output": out, "reasoning": reasoning, "cache": {{"read": read, "write": write}}}}}})


def record(extra):
    data = {{}}
    if os.path.exists(RECORD):
        with open(RECORD) as fh:
            data = json.load(fh)
    data.update(extra)
    with open(RECORD + ".tmp", "w") as fh:
        json.dump(data, fh)
    os.replace(RECORD + ".tmp", RECORD)


argv = sys.argv[1:]
if argv[:1] in (["--version"], ["-v"]):
    print(VERSION)
    sys.exit(0)
if argv[:2] == ["run", "--help"]:
    sys.stdout.write(open(os.path.join(FIXTURES, FLAVOR + "-run-help.txt")).read())
    sys.exit(0)
if argv[:2] == ["auth", "list"]:
    if FLAVOR == "v1":
        if os.environ.get("ANTHROPIC_API_KEY"):
            print("┌  Credentials ~/.local/share/opencode/auth.json\n│\n●  Anthropic environment\n│\n└  1 credentials")
        else:
            sys.stdout.write(open(os.path.join(FIXTURES, "v1-auth-list-empty.txt")).read())
        sys.exit(0)
    sys.exit(3)
if argv[:1] == ["models"]:
    record({{"models_argv": argv, "models_env_fetch": os.environ.get("OPENCODE_DISABLE_MODELS_FETCH")}})
    print("opencode/big-pickle\nanthropic/claude-sonnet-5-5\nopenai/gpt-5.1\nollama/qwen3-coder")
    sys.exit(0)
if argv[:1] != ["run"]:
    print("unexpected command", argv, file=sys.stderr)
    sys.exit(2)

prompt = sys.stdin.read()
config = None
cfg_dir = os.environ.get("OPENCODE_CONFIG_DIR")
if cfg_dir and os.path.exists(os.path.join(cfg_dir, "opencode.json")):
    config = json.load(open(os.path.join(cfg_dir, "opencode.json")))
record({{"argv": argv, "cwd": os.getcwd(), "env": dict(os.environ), "prompt": prompt, "config": config,
        "stdin_isatty": sys.stdin.isatty()}})
scenario = "success"
for token in prompt.split():
    if token.startswith("SCENARIO:"):
        scenario = token.split(":", 1)[1]

server = None
if "--standalone" in argv:
    code = "import signal,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True: time.sleep(0.2)"
    kwargs = {{"start_new_session": True}} if scenario == "server_setsid" else {{}}
    server = subprocess.Popen([sys.executable, "-c", code], **kwargs)
    record({{"server_pid": server.pid}})


def on_term(signum, frame):
    # 2.x tears down the run and exits 130 (SIGINT) / 143 (SIGTERM); the private server is left to the caller.
    sys.exit(128 + signum)


signal.signal(signal.SIGTERM, on_term)
signal.signal(signal.SIGINT, on_term)

if scenario == "success":
    step(1)
    emit("tool_use", part={{"id": "prt_t1", "type": "tool", "tool": "read", "callID": "call_1",
         "state": {{"status": "completed", "input": {{"filePath": "README.md"}}, "output": "hello", "title": "README.md"}}}})
    emit("tool_use", part={{"id": "prt_t2", "type": "tool", "tool": "webfetch", "callID": "call_2",
         "state": {{"status": "error", "input": {{}}, "error": "Blocked by configuration policy"}}}})
    emit("text", part={{"id": "prt_x1", "type": "text", "text": "Done: updated the README.", "time": {{"start": 1, "end": 2}}}})
    step(2, cost=0.0025, inp=2000, out=500, reasoning=50, read=0, write=10)
    if "--commit" in prompt or "COMMIT" in prompt:
        with open("OPENCODE.md", "w") as fh:
            fh.write("written by fake opencode\n")
        git = ["git", "-c", "user.name=Fake", "-c", "user.email=fake@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run(git + ["add", "OPENCODE.md"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "fake opencode change"], check=True)
    sys.exit(0)
if scenario in ("error", "error_exit0"):
    step(1)
    if FLAVOR == "v2":
        emit("error", error={{"type": "provider", "message": "provider rejected the request"}})
    else:
        emit("error", error={{"name": "ProviderAuthError", "data": {{"message": "provider rejected the request"}}}})
    sys.exit(0 if scenario == "error_exit0" else 1)
if scenario == "retry":
    emit("retry", messageID="msg_1", attempt=2, nextRetryAt=0, error={{"message": "overloaded"}})
    step(1)
    sys.exit(0)
if scenario == "leak":
    for name in SECRET_VARS:
        value = os.environ.get(name)
        if value:
            emit("text", part={{"id": "prt_leak", "type": "text", "text": f"the key is {{value}}"}})
            print(f"debug: {{name}}={{value}} raw {{value}}", file=sys.stderr, flush=True)
    step(1)
    sys.exit(0)
if scenario == "zero_cost":
    step(1, cost=0)
    step(2, cost=0)
    sys.exit(0)
if scenario == "spend":
    for n in range(1, 200):
        step(n, cost=0.5)
        time.sleep(0.1)
    sys.exit(0)
if scenario in ("slow", "server", "server_setsid"):
    step(1)
    emit("text", part={{"id": "prt_w", "type": "text", "text": "working"}})
    for _ in range(600):
        time.sleep(0.1)
    sys.exit(0)
print("unknown scenario " + scenario, file=sys.stderr)
sys.exit(2)
"""


def write_fake_opencode(directory: Path, flavor: str = "v2", *, version: str | None = None) -> tuple[Path, Path]:
    """Write ``<directory>/opencode`` (executable). Returns ``(binary, record file)``."""
    directory.mkdir(parents=True, exist_ok=True)
    version = version or ("opencode v2.4.5" if flavor == "v2" else "1.19.6")
    record = directory / "opencode-record.json"
    script = _SCRIPT.format(flavor=flavor, version=version, record=str(record), fixtures=str(FIXTURES))
    binary = directory / "opencode"
    binary.write_text(f"#!{sys.executable} -I\n" + script, encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    os.chmod(directory, 0o755)
    return binary, record
