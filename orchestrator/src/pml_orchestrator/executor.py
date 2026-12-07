"""Start and supervise one agent process.

* argv list only (``shell=False``), built by a provider adapter from a fixed template;
* ``cwd`` is the validated job worktree; the environment is a minimal base (PATH, HOME, LANG) plus names
  allowed by *both* the job and the local configuration, minus the deny list;
* the process runs in its own process group (and, when available, its own systemd user scope = cgroup) so
  termination reaches the whole managed tree: SIGTERM, then SIGKILL after a grace period, sent to the process
  group, to every descendant seen while it ran (children that called ``setsid`` included), to every process
  that still carries this execution's random marker variable (``PML_JOB_MARK``, inherited by descendants even
  after their parent exited) and to the scope. Only processes started by this execution are ever signalled;
* resource limits are applied to the child only (systemd scope properties, or rlimits lowered between fork
  and exec); the Orchestrator itself is never limited and never needs root;
* agents never run as root: :func:`~pml_orchestrator.safety.refuse_root_execution` is checked again here;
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
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, TYPE_CHECKING

from pml_orchestrator.redact import redact_text
from pml_orchestrator.safety import (
    BASE_ENV,
    ENV_DENYLIST,
    ENV_NAME_RE,
    MAX_EVENT_MESSAGE,
    check_argv_safe,
    refuse_root_execution,
)
from pml_orchestrator.state import process_start_time

if TYPE_CHECKING:
    from pml_orchestrator.resources import Enforcement

MAX_LINE_BYTES = 256 * 1024
MARK_ENV = "PML_JOB_MARK"
TAIL_LINES = 64

OutputSink = Callable[[str, str], None]  # (stream, redacted text)


@dataclass
class CommandSpec:
    argv: list[str]
    prompt_via: str = "stdin"  # "stdin" or "file"
    # Complete agent environment built by the adapter (OpenCode lockdown). ``None``: the runner's generic
    # minimal environment (:func:`build_env`). Never logged or reported; only the variable names are shown.
    env: dict[str, str] | None = field(default=None, repr=False)
    # Literal values (credentials handed to the agent) that are masked in every output line, on top of the
    # pattern-based redaction. Never logged or reported.
    redact_values: tuple[str, ...] = field(default=(), repr=False)
    # Explanations reported as job events before the agent starts (lockdown, ignored repository files, ...).
    notices: list[str] = field(default_factory=list)


MIN_LITERAL_SECRET = 8


def redact_literals(text: str, values: tuple[str, ...]) -> str:
    """Mask exact occurrences of known secret values (longest first)."""
    for value in values:
        if value and len(value) >= MIN_LITERAL_SECRET and value in text:
            text = text.replace(value, "[REDACTED]")
    return text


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
        max_log_bytes: int = 0,
        enforcement: Enforcement | None = None,
        scope_unit: str | None = None,
    ) -> None:
        check_argv_safe(spec.argv)
        self._literals = tuple(sorted({v for v in spec.redact_values if v}, key=len, reverse=True))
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
        self.max_log_bytes = max_log_bytes
        self._log_bytes = 0
        self.enforcement = enforcement
        self.scope_unit = scope_unit if enforcement is not None and enforcement.isolation == "systemd_scope" else None
        self._tree: dict[int, str] = {}  # descendant pid -> kernel start time (managed processes only)
        self._tree_lock = threading.Lock()
        self._last_scan = 0.0
        self.mark = uuid.uuid4().hex  # identifies this execution's descendants (environment inheritance)

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc else None

    def start(self) -> int:
        refuse_root_execution()  # defence in depth: the runner checks first
        if self.log_path:
            Path(self.log_path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            self._log = os.fdopen(fd, "a", encoding="utf-8")
        stdin = subprocess.PIPE if self.spec.prompt_via == "stdin" else subprocess.DEVNULL
        self._started = time.monotonic()
        argv = list(self.spec.argv)
        env = {**self.env, MARK_ENV: self.mark}
        preexec = None
        if self.enforcement is not None:
            if self.scope_unit:
                argv = self.enforcement.wrap_argv(argv, self.scope_unit, self.max_duration + self.grace + 60)
                env = self.enforcement.scope_env(env)
            preexec = self.enforcement.preexec()
        self.proc = subprocess.Popen(
            argv,
            cwd=self.cwd,
            env=env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            close_fds=True,
            start_new_session=True,  # own process group: cancellation reaches child processes
            preexec_fn=preexec,  # only lowers rlimits in the child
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
        text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        text = redact_text(redact_literals(text, self._literals) if self._literals else text)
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
                self._write_log(f"[{stream}] {text}\n")
        for i in range(0, len(text), MAX_EVENT_MESSAGE):
            self._emit(stream, text[i : i + MAX_EVENT_MESSAGE])

    def _write_log(self, line: str) -> None:
        assert self._log is not None
        if self.max_log_bytes and self._log_bytes >= self.max_log_bytes:
            return
        size = len(line.encode("utf-8", errors="replace"))
        if self.max_log_bytes and self._log_bytes + size > self.max_log_bytes:
            line = f"[event] local log limit of {self.max_log_bytes} bytes reached; further output is not logged\n"
            size = self.max_log_bytes  # nothing more is written
        self._log_bytes += size
        with contextlib.suppress(OSError):
            self._log.write(line)
            self._log.flush()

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

    # ------------------------------------------------------------------ process tree

    def track_tree(self, *, force: bool = False) -> int:
        """Record descendants of the agent (pid + start time) so they can be stopped even after they left the
        process group or were re-parented. Cheap enough to call about once a second. Returns the tree size."""
        if not self.proc:
            return 0
        now = time.monotonic()
        if not force and now - self._last_scan < 0.5:
            return len(self._tree)
        self._last_scan = now
        children = _children_map()
        if children is None:
            return len(self._tree)
        marked = _marked_processes(self.mark) if force else []
        with self._tree_lock:
            for pid in marked:
                if pid != self.proc.pid and pid not in self._tree:
                    start = process_start_time(pid)
                    if start is not None:
                        self._tree[pid] = start
            roots = [self.proc.pid, *self._tree]
            seen = set()
            while roots:
                pid = roots.pop()
                if pid in seen:
                    continue
                seen.add(pid)
                for child in children.get(pid, ()):
                    if child not in self._tree:
                        start = process_start_time(child)
                        if start is not None:
                            self._tree[child] = start
                    roots.append(child)
            return len(self._tree)

    def _signal_group(self, sig: int) -> None:
        """Signal every managed process: the group, every recorded descendant (verified by start time against
        PID reuse) and the systemd scope. Never anything else."""
        if not self.proc:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.proc.pid, sig)
        with self._tree_lock:
            tree = list(self._tree.items())
        for pid, start in tree:
            if process_start_time(pid) != start:
                continue  # exited (or the PID was reused by an unrelated process): never signal it
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, sig)
        if self.scope_unit:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["systemctl", "--user", "kill", f"--signal={int(sig)}", f"{self.scope_unit}.scope"],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )

    def tree_alive(self) -> list[int]:
        """Recorded descendants that are still running (for tests and diagnostics)."""
        with self._tree_lock:
            tree = list(self._tree.items())
        return [pid for pid, start in tree if _running(pid, start)]

    def _terminate(self) -> None:
        assert self.proc
        self.track_tree(force=True)
        self._signal_group(signal.SIGTERM)
        deadline = time.monotonic() + self.grace
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(timeout=self.grace)
        while self.tree_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        # Make sure nothing of the managed tree survives the grace period.
        self.track_tree(force=True)
        self._signal_group(signal.SIGKILL)
        self.proc.wait()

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
            self.track_tree()
            if self._stop_event.is_set():
                self._terminate()
                break
            if time.monotonic() >= deadline:
                timed_out = True
                self._terminate()
                break
        exited_by_itself = not (self._stop_event.is_set() or timed_out)
        if exited_by_itself:
            # The agent exited by itself: stop anything it left behind in its tree (never other processes).
            self.track_tree(force=True)
            if self.tree_alive() or self.scope_unit:
                self._signal_group(signal.SIGTERM)
                end = time.monotonic() + min(self.grace, 5.0)
                while self.tree_alive() and time.monotonic() < end:
                    time.sleep(0.05)
                self._signal_group(signal.SIGKILL)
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


def _children_map() -> dict[int, list[int]] | None:
    """parent pid -> child pids, from /proc (None where /proc is not available)."""
    if not os.path.isdir("/proc"):
        return None
    out: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="ascii", errors="replace") as fh:
                fields = fh.read().rsplit(")", 1)[1].split()
            out.setdefault(int(fields[1]), []).append(int(entry))
        except (OSError, IndexError, ValueError):
            continue
    return out


def _running(pid: int, start: str) -> bool:
    if process_start_time(pid) != start:
        return False
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def _marked_processes(mark: str) -> list[int]:
    """Processes of this user whose environment carries ``PML_JOB_MARK=<mark>`` (descendants of one execution,
    including ones re-parented after their parent exited). Other users' processes are never inspected."""
    if not os.path.isdir("/proc") or not hasattr(os, "getuid"):
        return []
    needle = f"{MARK_ENV}={mark}".encode()
    uid, own = os.getuid(), os.getpid()
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == own:
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != uid:
                continue
            with open(f"/proc/{entry}/environ", "rb") as fh:
                if needle in fh.read(1 << 20).split(b"\0"):
                    found.append(int(entry))
        except OSError:
            continue
    return found
