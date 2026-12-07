"""Start and supervise one agent process.

* argv list only (``shell=False``), built by a provider adapter from a fixed template;
* ``cwd`` is the validated job worktree; the environment is a minimal base (PATH, HOME, LANG) plus names
  allowed by *both* the job and the local configuration, minus the deny list;
* the process runs in its own process group so cancellation reaches its children (SIGTERM, then SIGKILL
  after a grace period);
* stdout/stderr are streamed line by line, redacted, size-limited and forwarded as events;
* the prompt is passed on stdin or through a 0600 temporary file, never on the command line.
"""

from __future__ import annotations

import collections
import contextlib
import os
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from pml_orchestrator.redact import redact_text
from pml_orchestrator.safety import BASE_ENV, ENV_DENYLIST, ENV_NAME_RE, MAX_EVENT_MESSAGE, check_argv_safe

MAX_LINE_BYTES = 256 * 1024
TAIL_LINES = 64

OutputSink = Callable[[str, str], None]  # (stream, redacted text)


@dataclass
class CommandSpec:
    argv: list[str]
    prompt_via: str = "stdin"  # "stdin" or "file"


@dataclass
class ExecutionResult:
    outcome: str
    exit_code: int | None
    signal: int | None
    duration_seconds: float
    output_bytes: int
    truncated: bool
    side_effects_possible: bool
    reason: str | None = None
    stdout_tail: list[str] = field(default_factory=list)


def build_env(
    job_allowlist: list[str] | None,
    local_allowlist: list[str] | None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Minimal environment: base names + names allowed by both lists, never deny-listed names."""
    source = os.environ if environ is None else environ
    allowed = set(job_allowlist or []) & set(local_allowlist or [])
    env: dict[str, str] = {}
    for name in (*BASE_ENV, *sorted(allowed)):
        if name in ENV_DENYLIST or not ENV_NAME_RE.match(name):
            continue
        if name in source:
            env[name] = source[name]
    env.setdefault("LANG", "C.UTF-8")
    return env


def write_prompt_file(directory: str | os.PathLike[str], prompt: str) -> str:
    """Write the prompt to a private (0600) temporary file outside the worktree."""
    Path(directory).mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, path = tempfile.mkstemp(prefix="prompt-", suffix=".txt", dir=directory)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(prompt)
    os.chmod(path, 0o600)
    return path


class Execution:
    def __init__(
        self,
        spec: CommandSpec,
        *,
        cwd: str,
        env: dict[str, str],
        prompt_path: str,
        max_duration_seconds: float,
        max_output_bytes: int,
        on_output: OutputSink,
        grace_seconds: float = 15.0,
        log_path: str | None = None,
    ) -> None:
        check_argv_safe(spec.argv)
        self.spec = spec
        self.cwd = cwd
        self.env = env
        self.prompt_path = prompt_path
        self.max_duration = max_duration_seconds
        self.max_output_bytes = max_output_bytes
        self.on_output = on_output
        self.grace = grace_seconds
        self.log_path = log_path
        self.proc: subprocess.Popen[bytes] | None = None
        self._stop_reason: str | None = None  # "cancelled" | "interrupted"
        self._stop_event = threading.Event()
        self._bytes = 0
        self._truncated = False
        self._lock = threading.Lock()
        self._tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)
        self._log: IO[str] | None = None
        self._threads: list[threading.Thread] = []
        self._started = 0.0

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc else None

    def start(self) -> int:
        if self.log_path:
            Path(self.log_path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            self._log = os.fdopen(fd, "a", encoding="utf-8")
        stdin = subprocess.PIPE if self.spec.prompt_via == "stdin" else subprocess.DEVNULL
        self._started = time.monotonic()
        self.proc = subprocess.Popen(
            self.spec.argv,
            cwd=self.cwd,
            env=self.env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            close_fds=True,
            start_new_session=True,  # own process group: cancellation reaches child processes
        )
        if stdin == subprocess.PIPE:
            self._spawn(self._feed_prompt)
        self._spawn(self._reader, self.proc.stdout, "stdout")
        self._spawn(self._reader, self.proc.stderr, "stderr")
        return self.proc.pid

    def _spawn(self, target: Callable[..., None], *args: object) -> None:
        t = threading.Thread(target=target, args=args, daemon=True)
        t.start()
        self._threads.append(t)

    def _feed_prompt(self) -> None:
        assert self.proc and self.proc.stdin
        try:
            with open(self.prompt_path, "rb") as fh:
                while chunk := fh.read(65536):
                    self.proc.stdin.write(chunk)
        except (BrokenPipeError, OSError):
            pass
        finally:
            with contextlib.suppress(OSError):
                self.proc.stdin.close()

    def _reader(self, pipe: IO[bytes], stream: str) -> None:
        try:
            while True:
                raw = pipe.readline(MAX_LINE_BYTES)
                if not raw:
                    break
                self._handle_line(stream, raw)
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(OSError):
                pipe.close()

    def _handle_line(self, stream: str, raw: bytes) -> None:
        text = redact_text(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        with self._lock:
            if stream == "stdout":
                self._tail.append(text)
            if self._truncated:
                return
            self._bytes += len(raw)
            if self._bytes > self.max_output_bytes:
                self._truncated = True
                notice = f"output limit of {self.max_output_bytes} bytes reached; further output is not forwarded"
                self._emit("event", notice)
                return
            if self._log:
                with contextlib.suppress(OSError):
                    self._log.write(f"[{stream}] {text}\n")
                    self._log.flush()
        for i in range(0, len(text), MAX_EVENT_MESSAGE):
            self._emit(stream, text[i : i + MAX_EVENT_MESSAGE])

    def _emit(self, stream: str, text: str) -> None:
        # A broken sink must never kill the reader thread (the pipe would fill up and block the agent).
        with contextlib.suppress(Exception):
            self.on_output(stream, text)

    # ------------------------------------------------------------------ control

    def cancel(self) -> None:
        """User/emergency cancellation (reported as ``cancelled``)."""
        self._request_stop("cancelled")

    def interrupt(self) -> None:
        """Lease lost or service shutting down (reported as ``interrupted`` when reported at all)."""
        self._request_stop("interrupted")

    def _request_stop(self, reason: str) -> None:
        if self._stop_reason is None:
            self._stop_reason = reason
        self._stop_event.set()

    def _signal_group(self, sig: int) -> None:
        if not self.proc:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.proc.pid, sig)

    def _terminate(self) -> None:
        assert self.proc
        self._signal_group(signal.SIGTERM)
        try:
            self.proc.wait(timeout=self.grace)
        except subprocess.TimeoutExpired:
            self._signal_group(signal.SIGKILL)
            self.proc.wait()
        # Make sure nothing in the group survives the leader.
        self._signal_group(signal.SIGKILL)

    def wait(self) -> ExecutionResult:
        assert self.proc, "start() first"
        deadline = self._started + self.max_duration
        timed_out = False
        while True:
            try:
                self.proc.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                pass
            if self._stop_event.is_set():
                self._terminate()
                break
            if time.monotonic() >= deadline:
                timed_out = True
                self._terminate()
                break
        for t in self._threads:
            t.join(timeout=5)
        if self._log:
            with contextlib.suppress(OSError):
                self._log.close()
        rc = self.proc.returncode
        sig = -rc if rc is not None and rc < 0 else None
        exit_code = rc if rc is not None and rc >= 0 else None
        reason = None
        if timed_out:
            outcome, reason = "timed_out", f"maximum duration of {int(self.max_duration)} s exceeded"
        elif self._stop_reason == "cancelled":
            outcome, reason = "cancelled", "cancellation requested"
        elif self._stop_reason == "interrupted":
            outcome, reason = "interrupted", "execution stopped by the Orchestrator"
        elif rc == 0:
            outcome = "completed"
        elif sig is not None:
            # Killed by a signal we did not send: the agent crashed mid-run; side effects are possible.
            outcome, reason = "interrupted", f"agent process terminated by signal {sig}"
        else:
            outcome, reason = "failed", f"agent exited with code {rc}"
        return ExecutionResult(
            outcome=outcome,
            exit_code=exit_code,
            signal=sig,
            duration_seconds=round(time.monotonic() - self._started, 3),
            output_bytes=self._bytes,
            truncated=self._truncated,
            side_effects_possible=True,  # the agent was started
            reason=reason,
            stdout_tail=list(self._tail),
        )
