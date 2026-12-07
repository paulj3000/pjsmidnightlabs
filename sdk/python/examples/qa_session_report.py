"""Report individual results from a custom test runner (smoke checks, scripts, agents).

    python sdk/python/examples/qa_session_report.py
"""

from __future__ import annotations

import time
import urllib.request

from pjsmidnightlabs import Reporter

CHECKS = {
    "homepage responds": "https://example.com/",
    "health endpoint responds": "https://example.com/health",
}


def main() -> None:
    reporter = Reporter()
    with reporter.qa_session("smoke", framework="custom", environment="prod", from_github_env=True) as session:
        for name, url in CHECKS.items():
            started = time.monotonic()
            try:
                with urllib.request.urlopen(url, timeout=10) as resp:  # noqa: S310 - fixed https URLs
                    status = "passed" if resp.status < 400 else "failed"
                    message = None if status == "passed" else f"HTTP {resp.status}"
            except Exception as exc:  # report any failure as a failed check
                status, message = "failed", f"{type(exc).__name__}: {exc}"
            session.add(name, status, file=url, duration_ms=int((time.monotonic() - started) * 1000), message=message)
    print("sent:", session.result)
    reporter.close()


if __name__ == "__main__":
    main()
