"""Send a pytest JUnit report to the Pjs Midnight Labs QA Manager.

    pytest --junitxml=reports/junit.xml || true
    python sdk/python/examples/qa_pytest_report.py reports/junit.xml unit

Environment: PML_API_URL, PML_API_KEY (never print it), optional PML_PROJECT_ID for unscoped keys.
Inside GitHub Actions the commit, branch, repository and run URL are added automatically.
"""

from __future__ import annotations

import os
import sys

from pjsmidnightlabs import Reporter


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else "reports/junit.xml"
    suite = sys.argv[2] if len(sys.argv) > 2 else "unit"
    with Reporter(max_retries=5) as reporter:
        result = reporter.qa_report_junit(
            path,
            suite=suite,
            framework="pytest",
            project_id=os.environ.get("PML_PROJECT_ID") or None,
            environment=os.environ.get("PML_ENVIRONMENT") or None,
            from_github_env=True,
        )
    if result.ok:
        print(f"QA report queued: {result.message_id}")
        return 0
    print(f"QA report not sent: {result.error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
