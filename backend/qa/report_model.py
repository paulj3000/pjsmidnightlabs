"""Validation and normalization of automated QA reports (shared by ``qa.ingest`` and ``qa.processor``).

The CI workflow conclusion is stored as reported (``workflow_conclusion``) but is
NEVER used to derive the test outcome: the outcome comes only from test results
(or, for a totals-only report, from the totals).
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from shared.timeutil import iso, parse_iso

from .common import ENVIRONMENTS, REPO_FULL_NAME_RE, Issues, branch, choice, integer, metadata, percentage, sha, text
from .junit import MAX_FILE, MAX_MESSAGE, MAX_NAME, one_line, plain_text

STATUSES = ("passed", "failed", "skipped", "error")
FORMATS = ("json", "junit")
TOTAL_KEYS = ("total", "passed", "failed", "skipped", "errors")
MAX_SUITES = 1000
MAX_ARTIFACTS = 50
MAX_PARSED_RESULTS = 500_000
CONCLUSION_RE = re.compile(r"^[a-z_]{1,50}$")

META_FIELDS = {
    "schema_version",
    "project_id",
    "repository",
    "branch",
    "commit_sha",
    "build_id",
    "build_url",
    "environment",
    "framework",
    "suite",
    "started_at",
    "timestamp",
    "duration_ms",
    "workflow",
    "totals",
    "artifacts",
    "metadata",
}
CONTENT_FIELDS = {"suites", "results"}
REQUEST_FIELDS = META_FIELDS | CONTENT_FIELDS | {"format", "junit_xml", "upload_id"}


class ReportInvalid(ValueError):
    """A report that can never be accepted. ``issues`` holds field-level details."""

    def __init__(self, issues: list[dict[str, str]]) -> None:
        super().__init__("; ".join(f"{i['field']}: {i['issue']}" for i in issues[:5]))
        self.issues = issues


def _https(value: Any, name: str, issues: Issues) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 2048 or not re.match(r"^https://[^\s/$.?#][^\s]*$", value.strip()):
        issues.add(name, "must be an https URL")
        return None
    return value.strip()


def validate_meta(payload: dict[str, Any], issues: Issues, *, require_suite: bool = True) -> dict[str, Any]:
    """Validate report metadata (everything except the individual results). Returns stored field names."""
    out: dict[str, Any] = {}
    version = payload.get("schema_version")
    if version not in (None, "1", 1):
        issues.add("schema_version", 'must be "1"')
    repo = payload.get("repository")
    if repo not in (None, ""):
        if not isinstance(repo, str) or not REPO_FULL_NAME_RE.match(repo.strip()):
            issues.add("repository", "must be owner/name")
        else:
            out["repository"] = repo.strip()
    out["branch"] = branch(payload, "branch", issues)
    out["commit_sha"] = sha(payload, "commit_sha", issues)
    out["build_id"] = text(payload, "build_id", 200, issues)
    out["build_url"] = _https(payload.get("build_url"), "build_url", issues)
    out["environment"] = choice(payload, "environment", ENVIRONMENTS, issues)
    out["framework"] = text(payload, "framework", 50, issues)
    out["suite"] = text(payload, "suite", 200, issues, required=require_suite)
    started = payload.get("started_at", payload.get("timestamp"))
    if started not in (None, ""):
        try:
            out["started_at"] = iso(parse_iso(started))
        except (ValueError, TypeError):
            issues.add("started_at", "must be an ISO-8601 timestamp")
    out["duration_ms"] = integer(payload, "duration_ms", issues, maximum=10**10)
    workflow = payload.get("workflow")
    if workflow is not None:
        if not isinstance(workflow, dict) or set(workflow) - {"run_id", "run_url", "conclusion"}:
            issues.add("workflow", "must be an object with run_id, run_url, conclusion")
        else:
            run_id = workflow.get("run_id")
            if run_id not in (None, ""):
                if isinstance(run_id, bool) or not isinstance(run_id, str | int) or len(str(run_id)) > 100:
                    issues.add("workflow.run_id", "must be a string or number")
                else:
                    out["workflow_run_id"] = str(run_id)
            out["workflow_run_url"] = _https(workflow.get("run_url"), "workflow.run_url", issues)
            conclusion = workflow.get("conclusion")
            if conclusion not in (None, ""):
                if not isinstance(conclusion, str) or not CONCLUSION_RE.match(conclusion.strip().lower()):
                    issues.add("workflow.conclusion", "must be a short lowercase word (e.g. success)")
                else:
                    out["workflow_conclusion"] = conclusion.strip().lower()
    totals = payload.get("totals")
    if totals is not None:
        out["client_totals"] = _totals(totals, issues)
    artifacts = payload.get("artifacts")
    if artifacts is not None:
        if not isinstance(artifacts, list) or len(artifacts) > MAX_ARTIFACTS:
            issues.add("artifacts", f"must be a list of at most {MAX_ARTIFACTS} items")
        else:
            clean_artifacts = []
            for idx, art in enumerate(artifacts):
                if not isinstance(art, dict) or set(art) - {"name", "url"}:
                    issues.add(f"artifacts[{idx}]", "must be {name, url}")
                    continue
                name = text(art, "name", 200, issues, required=True)
                link = _https(art.get("url"), f"artifacts[{idx}].url", issues)
                if name and link:
                    clean_artifacts.append({"name": name, "url": link})
                elif name and not link and art.get("url") in (None, ""):
                    issues.add(f"artifacts[{idx}].url", "required")
            out["artifacts"] = clean_artifacts
    out["metadata"] = metadata(payload.get("metadata"), issues)
    return {k: v for k, v in out.items() if v is not None}


def _totals(value: Any, issues: Issues) -> dict[str, int] | None:
    if not isinstance(value, dict) or set(value) - set(TOTAL_KEYS):
        issues.add("totals", "must be an object with total, passed, failed, skipped, errors")
        return None
    out: dict[str, int] = {}
    for key in TOTAL_KEYS:
        raw = value.get(key, 0)
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0 or raw > 10**8:
            issues.add(f"totals.{key}", "must be a non-negative integer")
            return None
        out[key] = raw
    if "total" not in value:
        out["total"] = out["passed"] + out["failed"] + out["skipped"] + out["errors"]
    elif out["passed"] + out["failed"] + out["skipped"] + out["errors"] > out["total"]:
        issues.add("totals", "passed + failed + skipped + errors must not exceed total")
        return None
    return out


def _result(raw: Any, field: str, issues: Issues) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        issues.add(field, "must be an object")
        return None
    unknown = set(raw) - {"name", "classname", "file", "status", "duration_ms", "message"}
    if unknown:
        issues.add(field, "unknown fields: " + ", ".join(sorted(map(str, unknown)))[:200])
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        issues.add(f"{field}.name", "required")
        return None
    status = raw.get("status")
    if status not in STATUSES:
        issues.add(f"{field}.status", "must be one of: " + ", ".join(STATUSES))
        return None
    out: dict[str, Any] = {"name": one_line(name, MAX_NAME) or "(unnamed test)", "status": status}
    for key, limit in (("classname", MAX_NAME), ("file", MAX_FILE)):
        val = raw.get(key)
        if val is not None:
            if not isinstance(val, str):
                issues.add(f"{field}.{key}", "must be a string")
                return None
            cleaned = one_line(val, limit)
            if cleaned:
                out[key] = cleaned
    duration = raw.get("duration_ms")
    if duration is not None:
        if isinstance(duration, bool) or not isinstance(duration, int | float) or not 0 <= duration <= 10**10:
            issues.add(f"{field}.duration_ms", "must be a non-negative number")
            return None
        out["duration_ms"] = int(duration)
    message = raw.get("message")
    if message is not None:
        if not isinstance(message, str):
            issues.add(f"{field}.message", "must be a string")
            return None
        cleaned = plain_text(message, MAX_MESSAGE)
        if cleaned:
            out["message"] = cleaned
    return out


def validate_json_content(payload: dict[str, Any], issues: Issues, default_suite: str | None) -> list[dict[str, Any]]:
    """Validate ``suites`` / ``results`` of a JSON report and return normalized suites."""
    suites_raw = payload.get("suites")
    results_raw = payload.get("results")
    if suites_raw is not None and results_raw is not None:
        issues.add("results", "send either suites or results, not both")
        return []
    suites: list[dict[str, Any]] = []
    count = 0
    if results_raw is not None:
        suites_raw = [{"name": default_suite or "tests", "results": results_raw}]
        prefix = None
    else:
        prefix = "suites"
    if suites_raw is None:
        return []
    if not isinstance(suites_raw, list) or len(suites_raw) > MAX_SUITES:
        issues.add("suites", f"must be a list of at most {MAX_SUITES} suites")
        return []
    for sidx, suite in enumerate(suites_raw):
        sfield = f"suites[{sidx}]" if prefix else "results"
        if not isinstance(suite, dict) or set(suite) - {"name", "duration_ms", "results"}:
            issues.add(sfield, "must be {name, duration_ms, results}")
            continue
        name = suite.get("name")
        if not isinstance(name, str) or not name.strip():
            issues.add(f"{sfield}.name", "required")
            continue
        results = suite.get("results", [])
        if not isinstance(results, list):
            issues.add(f"{sfield}.results" if prefix else "results", "must be a list")
            continue
        normalized: dict[str, Any] = {"name": one_line(name, 200) or "tests", "results": []}
        duration = suite.get("duration_ms")
        if duration is not None:
            if isinstance(duration, bool) or not isinstance(duration, int | float) or not 0 <= duration <= 10**10:
                issues.add(f"{sfield}.duration_ms", "must be a non-negative number")
            else:
                normalized["duration_ms"] = int(duration)
        for ridx, raw in enumerate(results):
            count += 1
            if count > MAX_PARSED_RESULTS:
                issues.add("results", f"at most {MAX_PARSED_RESULTS} results per report")
                return suites
            rfield = f"{sfield}.results[{ridx}]" if prefix else f"results[{ridx}]"
            result = _result(raw, rfield, issues)
            if result:
                normalized["results"].append(result)
            if len(issues) >= 50:
                return suites
        suites.append(normalized)
    return suites


def count(results: list[dict[str, Any]]) -> dict[str, int]:
    totals = {"total": len(results), "passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for r in results:
        key = {"passed": "passed", "failed": "failed", "skipped": "skipped", "error": "errors"}[r["status"]]
        totals[key] += 1
    return totals


def outcome(totals: dict[str, int]) -> str:
    """Test outcome from test counts only. Skipped tests never count as passing."""
    if totals["total"] == 0 or totals["passed"] + totals["failed"] + totals["errors"] == 0:
        return "no_tests"
    if totals["failed"] + totals["errors"] > 0:
        return "failed"
    return "passed"


def to_plain(value: Any) -> Any:
    """Convert DynamoDB values (Decimal, sets) to plain JSON types, recursively."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: to_plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_plain(v) for v in value]
    if isinstance(value, set):
        return sorted(to_plain(v) for v in value)
    return value


def pass_rate(totals: dict[str, int]) -> float | None:
    return percentage(totals["passed"], totals["total"] - totals["skipped"])


__all__ = [
    "CONTENT_FIELDS",
    "FORMATS",
    "META_FIELDS",
    "REQUEST_FIELDS",
    "STATUSES",
    "ReportInvalid",
    "count",
    "outcome",
    "pass_rate",
    "to_plain",
    "validate_json_content",
    "validate_meta",
]
