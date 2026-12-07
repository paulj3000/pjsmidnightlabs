"""Structured report context (v0.5.1, additive ``context`` object on ``POST /v1/report``).

A report may carry one optional ``context`` object describing *where* the work happened::

    {"host_id": "hst_…", "agent_id": "agt_…", "project_id": "prj_…", "task_id": "tsk_…", "job_id": "job_…",
     "attempt": 1, "session_id": "run-42", "repository": "org/repo", "branch": "feature/x",
     "commit_sha": "3f2a9c1", "pull_request": 42, "provider": "claude", "model": "…",
     "duration_seconds": 81.5, "resource_usage": {...}, "provider_costs": {...}}

Rules:

* Every key is optional; unknown keys are rejected (422) so typos surface early. A client that targets an
  older server simply omits the object (the Python SDK retries without it when an older server rejects it).
* Identifiers are **labels**, never authorization: they are format-checked, stored and displayed, but no
  permission is derived from them. Linking an agent to a project still goes through the tenant-scoped
  ``auto_link_agent`` (which ignores projects of other accounts).
* Costs are *provider-reported* values copied verbatim (bounded); they are never presented as exact billing.
* Strings are length-limited and control characters are refused; numbers must be finite and inside bounds.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

REPORT_CONTEXT_VERSION = 1
MAX_CONTEXT_KEYS = 32

HOST_ID_RE = re.compile(r"^hst_[0-9a-z]{26}$")
AGENT_ID_RE = re.compile(r"^(?:agt_[0-9a-f]{32}|agp_[0-9a-z]{26})$")
PROJECT_ID_RE = re.compile(r"^prj_[0-9a-z]{26}$")
TASK_ID_RE = re.compile(r"^tsk_[0-9a-z]{26}$")
JOB_ID_RE = re.compile(r"^job_[0-9a-z]{26}$")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,128}$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
BRANCH_RE = re.compile(r"^(?![/.-])(?!.*\.\.)(?!.*//)[A-Za-z0-9._/+-]{1,255}(?<![/.])$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")

_IDS: dict[str, re.Pattern[str]] = {
    "host_id": HOST_ID_RE,
    "agent_id": AGENT_ID_RE,
    "project_id": PROJECT_ID_RE,
    "task_id": TASK_ID_RE,
    "job_id": JOB_ID_RE,
}
_ID_HINTS = {
    "host_id": "a host id such as hst_…",
    "agent_id": "an agent id (agt_… or agp_…)",
    "project_id": "a project id such as prj_…",
    "task_id": "a task id such as tsk_…",
    "job_id": "a job id such as job_…",
}

# name -> (kind, upper bound). Lower bound is always 0.
RESOURCE_FIELDS: dict[str, tuple[str, float]] = {
    "cpu_seconds": ("number", 10_000_000.0),
    "max_memory_bytes": ("int", 2**50),
    "process_count": ("int", 100_000),
    "output_bytes": ("int", 2**45),
    "disk_written_bytes": ("int", 2**50),
}
COST_FIELDS: dict[str, tuple[str, float]] = {
    "cost_usd": ("number", 1_000_000.0),
    "input_tokens": ("int", 10**12),
    "output_tokens": ("int", 10**12),
    "total_tokens": ("int", 10**12),
    "cache_read_tokens": ("int", 10**12),
    "cache_write_tokens": ("int", 10**12),
}
SCALAR_FIELDS = {
    "host_id",
    "agent_id",
    "project_id",
    "task_id",
    "job_id",
    "attempt",
    "session_id",
    "repository",
    "branch",
    "commit_sha",
    "pull_request",
    "provider",
    "model",
    "duration_seconds",
}
ALLOWED_KEYS = SCALAR_FIELDS | {"resource_usage", "provider_costs"}
MAX_ATTEMPT = 1000
MAX_DURATION_SECONDS = 366 * 86400


def _issue(issues: list[dict[str, str]], name: str, text: str) -> None:
    issues.append({"field": f"context.{name}"[:200], "issue": text})


def _has_control(text: str) -> bool:
    return any(unicodedata.category(ch) == "Cc" for ch in text)


def _pattern(value: Any, name: str, pattern: re.Pattern[str], hint: str, issues: list) -> str | None:
    if not isinstance(value, str) or _has_control(value) or not pattern.match(value.strip()):
        _issue(issues, name, f"must be {hint}")
        return None
    return value.strip()


def _number(value: Any, name: str, kind: str, upper: float, issues: list) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        _issue(issues, name, "must be a number")
        return None
    if isinstance(value, float) and not math.isfinite(value):
        _issue(issues, name, "must be finite")
        return None
    if kind == "int" and isinstance(value, float):
        if not value.is_integer():
            _issue(issues, name, "must be an integer")
            return None
        value = int(value)
    if not 0 <= value <= upper:
        _issue(issues, name, f"must be between 0 and {upper:g}")
        return None
    return round(value, 6) if isinstance(value, float) else value


def _numbers(value: Any, name: str, spec: dict[str, tuple[str, float]], issues: list) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        _issue(issues, name, "must be an object")
        return None
    unknown = sorted(str(k) for k in set(value) - set(spec))
    if unknown:
        _issue(issues, f"{name}.{unknown[0][:32]}", f"unknown field; allowed: {', '.join(sorted(spec))}")
        return None
    out: dict[str, Any] = {}
    for key, (kind, upper) in spec.items():
        if value.get(key) is None:
            continue
        number = _number(value[key], f"{name}.{key}", kind, upper, issues)
        if number is not None:
            out[key] = number
    return out or None


def validate_report_context(value: Any, issues: list[dict[str, str]]) -> dict[str, Any]:
    """Validate and normalise the optional structured ``context`` object. Returns only the fields present."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        issues.append({"field": "context", "issue": "must be an object"})
        return {}
    if len(value) > MAX_CONTEXT_KEYS:
        issues.append({"field": "context", "issue": f"must have at most {MAX_CONTEXT_KEYS} keys"})
        return {}
    unknown = sorted(str(k) for k in set(value) - ALLOWED_KEYS)
    if unknown:
        _issue(issues, unknown[0][:32], f"unknown field; allowed: {', '.join(sorted(ALLOWED_KEYS))}")
        return {}

    out: dict[str, Any] = {}
    for key, pattern in _IDS.items():
        if value.get(key) is not None:
            text = _pattern(value[key], key, pattern, _ID_HINTS[key], issues)
            if text:
                out[key] = text

    attempt = value.get("attempt")
    if attempt is not None:
        if isinstance(attempt, bool) or not isinstance(attempt, int) or not 1 <= attempt <= MAX_ATTEMPT:
            _issue(issues, "attempt", f"must be an integer between 1 and {MAX_ATTEMPT}")
        else:
            out["attempt"] = attempt

    if value.get("session_id") is not None:
        text = _pattern(value["session_id"], "session_id", SESSION_ID_RE, "1-128 of A-Z a-z 0-9 . _ : @ / -", issues)
        if text:
            out["session_id"] = text

    repo = value.get("repository")
    if repo is not None:
        if isinstance(repo, str):
            repo = repo.strip().removeprefix("https://github.com/").removesuffix(".git")
        text = _pattern(repo, "repository", REPOSITORY_RE, "'owner/name'", issues)
        if text:
            out["repository"] = text

    branch = value.get("branch")
    if branch is not None:
        if isinstance(branch, str):
            branch = branch.strip().removeprefix("refs/heads/")
        text = _pattern(branch, "branch", BRANCH_RE, "a valid branch name", issues)
        if text:
            out["branch"] = text

    sha = value.get("commit_sha")
    if sha is not None:
        text = _pattern(sha.lower() if isinstance(sha, str) else sha, "commit_sha", SHA_RE, "a 7-40 hex SHA", issues)
        if text:
            out["commit_sha"] = text

    pr = value.get("pull_request")
    if pr is not None:
        if isinstance(pr, bool) or not isinstance(pr, int) or not 1 <= pr <= 2_000_000_000:
            _issue(issues, "pull_request", "must be a positive integer")
        else:
            out["pull_request"] = pr

    if value.get("provider") is not None:
        text = _pattern(value["provider"], "provider", PROVIDER_RE, "1-64 of A-Z a-z 0-9 . _ -", issues)
        if text:
            out["provider"] = text.lower()
    if value.get("model") is not None:
        text = _pattern(value["model"], "model", MODEL_RE, "1-128 of A-Z a-z 0-9 . _ : / @ + -", issues)
        if text:
            out["model"] = text

    if value.get("duration_seconds") is not None:
        number = _number(value["duration_seconds"], "duration_seconds", "number", MAX_DURATION_SECONDS, issues)
        if number is not None:
            out["duration_seconds"] = number

    if value.get("resource_usage") is not None:
        usage = _numbers(value["resource_usage"], "resource_usage", RESOURCE_FIELDS, issues)
        if usage:
            out["resource_usage"] = usage
    if value.get("provider_costs") is not None:
        costs = _numbers(value["provider_costs"], "provider_costs", COST_FIELDS, issues)
        if costs:
            out["provider_costs"] = costs
    return out


def promote_to_legacy(report_context: dict[str, Any], legacy: dict[str, Any], issues: list[dict[str, str]]) -> None:
    """Copy overlapping structured fields into the v0.2 context when the caller did not send them there.

    The v0.2 fields drive existing behaviour (project auto-link, git/ai display). Conflicting values are refused.
    """
    for key in ("project_id", "session_id"):
        if key not in report_context:
            continue
        if legacy.get(key) is None:
            legacy[key] = report_context[key]
        elif legacy[key] != report_context[key]:
            issues.append({"field": f"context.{key}", "issue": f"conflicts with top-level {key}"})
    git = {k: report_context[k] for k in ("repository", "branch", "commit_sha", "pull_request") if k in report_context}
    if git and "git" not in legacy:
        legacy["git"] = git
    ai = {k: report_context[k] for k in ("provider", "model") if k in report_context}
    if ai and "ai" not in legacy:
        legacy["ai"] = ai


def public_report_context(value: dict[str, Any] | None) -> dict[str, Any] | None:
    """Shape for API responses: provider costs are explicitly labelled as provider-reported."""
    if not value:
        return None
    out = dict(value)
    if "provider_costs" in out:
        out["provider_costs"] = {**out["provider_costs"], "kind": "provider_reported"}
    return out


__all__ = [
    "ALLOWED_KEYS",
    "REPORT_CONTEXT_VERSION",
    "promote_to_legacy",
    "public_report_context",
    "validate_report_context",
]
