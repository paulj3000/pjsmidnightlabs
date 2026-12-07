"""Stand-alone simulated agent process (stdlib only; run with ``python -I``). Not an AI: deterministic output."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time


def _print(obj: object) -> None:
    sys.stdout.write((json.dumps(obj) if not isinstance(obj, str) else obj) + "\n")
    sys.stdout.flush()


def _commit(prompt_digest: str) -> str | None:
    name = f"SIMULATED_{prompt_digest[:8]}.md"
    with open(name, "w", encoding="utf-8") as fh:
        fh.write("# Simulated change\n\nWritten by the simulated provider.\n")
    ident = ["-c", "user.name=PML Simulated Agent", "-c", "user.email=simulated-agent@example.invalid"]
    subprocess.run(["git", "add", "--", name], check=True, capture_output=True)
    subprocess.run(["git", *ident, "commit", "-q", "-m", "Simulated change"], check=True, capture_output=True)
    out = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return out.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--template", required=True)
    parser.add_argument("--slow-seconds", type=float, default=30.0)
    parser.add_argument("--write-commit", action="store_true")
    args = parser.parse_args()
    prompt = sys.stdin.read()
    digest = hashlib.sha256(prompt.encode()).hexdigest()
    _print({"type": "system", "subtype": "init", "simulated": True, "prompt_sha256": digest})
    _print(f"simulated agent working in a worktree ({len(prompt)} prompt characters)")
    # Echo the request's first line, as real agents echo what they were asked (exercises log redaction and
    # plain-text rendering of agent output; the host redacts every event before it leaves the machine).
    first_line = next((line.strip() for line in prompt.splitlines() if line.strip()), "")
    _print(f"request: {first_line[:200]}")
    if args.template == "simulated_failure":
        sys.stderr.write("simulated failure: the task could not be completed\n")
        _print({"type": "result", "subtype": "error", "is_error": True, "result": "Simulated failure"})
        return 1
    if args.template == "simulated_crash":
        _print("simulated agent about to crash")
        os.kill(os.getpid(), signal.SIGKILL)
    if args.template == "simulated_slow":
        end = time.monotonic() + args.slow_seconds
        i = 0
        while time.monotonic() < end:
            i += 1
            _print(f"working... step {i}")
            time.sleep(0.1)
    sha = _commit(digest) if args.write_commit else None
    if sha:
        _print(f"committed {sha}")
    _print(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "Simulated job completed",
            "num_turns": 1,
            "total_cost_usd": 0.0,
            "usage": {"input_tokens": len(prompt), "output_tokens": 42},
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
