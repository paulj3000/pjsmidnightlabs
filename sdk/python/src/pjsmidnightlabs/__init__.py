"""Pjs Midnight Labs reporting SDK.

    from pjsmidnightlabs import Reporter

    reporter = Reporter(api_url="https://.../v1/report", api_key="pml_live_...")
    reporter.report("LAI-15", "Agent started", {"project": "LAI"}, status="running")

Automated test results (QA Manager)::

    reporter.qa_report("unit", [TestResult("test_login", "passed")], from_github_env=True)
    reporter.qa_report_junit("reports/junit.xml", suite="unit", from_github_env=True)

Reporting never raises into your code (unless ``raise_errors=True``).
"""

from .qa import QASession, TestResult, github_env
from .reporter import Reporter, ReportResult, get_default_reporter, report

__all__ = ["QASession", "ReportResult", "Reporter", "TestResult", "get_default_reporter", "github_env", "report"]
__version__ = "2.0.0"
