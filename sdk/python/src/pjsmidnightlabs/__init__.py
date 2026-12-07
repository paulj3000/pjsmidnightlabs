"""Pjs Midnight Labs reporting SDK.

    from pjsmidnightlabs import Reporter

    reporter = Reporter(api_url="https://.../v1/report", api_key="pml_live_...")
    reporter.report("LAI-15", "Agent started", {"project": "LAI"}, status="running")

Reporting never raises into your code (unless ``raise_errors=True``).
"""

from .reporter import Reporter, ReportResult, get_default_reporter, report

__all__ = ["ReportResult", "Reporter", "get_default_reporter", "report"]
__version__ = "2.0.0"
