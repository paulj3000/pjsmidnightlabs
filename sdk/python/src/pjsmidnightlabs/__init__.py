"""Pjs Midnight Labs reporting SDK.

    from pjsmidnightlabs import Reporter

    reporter = Reporter(api_url="https://.../v1/report", api_key="pml_live_...")
    reporter.report("LAI-15", "Agent started", {"project": "LAI"}, status="running")

Automated test results (QA Manager)::

    reporter.qa_report("unit", [TestResult("test_login", "passed")], from_github_env=True)
    reporter.qa_report_junit("reports/junit.xml", suite="unit", from_github_env=True)

Optional structured context (SDK 2.1)::

    reporter.report("Builder", "Opened PR", context=ReportContext(job_id="job_…", attempt=1, provider="claude"))

Reporting never raises into your code (unless ``raise_errors=True``).
"""

from .context import ReportContext
from .qa import QASession, TestResult, github_env
from .reporter import Reporter, ReportResult, get_default_reporter, report

__all__ = [
    "QASession",
    "ReportContext",
    "ReportResult",
    "Reporter",
    "TestResult",
    "get_default_reporter",
    "github_env",
    "report",
]
__version__ = "2.1.0"
