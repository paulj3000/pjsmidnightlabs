"""AI QA settings of an account (PML04, v0.7): the visual QA data-handling policy.

Visual QA reads QA evidence (screenshots, logs) the account has already uploaded to the private evidence bucket. The
spec (section 30) requires project-level authorization and data-handling controls, so visual QA is **off three
times by default**:

* ``visual_qa_enabled`` (default false) -- the account owner must turn visual QA on;
* ``visual_qa_project_ids`` (default empty) -- and name every project whose evidence may be analysed;
* ``visual_qa_allow_external_providers`` (default false) -- while false, a visual QA run is refused unless every
  model the run could be routed to (primary and fallbacks) is the Simulated provider or a provider the owner marked
  ``local`` (an ``openai_compatible`` endpoint on the owner's own machine). Sensitive QA evidence is therefore never
  sent to an external AI provider automatically.

Redaction and limits: evidence descriptions (tester notes) are only included with ``visual_qa_include_notes``
(default false) -- by visual QA and by every other QA feature that reads evidence (defect analysis, manual QA
assistant); every included string is redacted again by the engine; ``visual_qa_max_evidence`` (default 5, at
most 10) and ``visual_qa_max_bytes`` (default 5 MB) bound what one run may reference; larger evidence is skipped and
reported. Evidence retention stays the QA project's ``evidence_retention_days``; the run's prompt/response body
follows the account's AI ``prompt_retention_days``. No image bytes are sent to any provider in v0.7: the engine
contract (v1) has no image channel, so visual QA works on evidence metadata, tester notes (when allowed) and the
linked test case and defect (docs/ai/qa-visual.md).

Storage: platform table ``pk = ACCT#<account_id>#AI`` (the engine's settings partition), ``sk = QASETTINGS``
(versioned, audited). Account from the verified token only.
"""

from __future__ import annotations

import re
from typing import Any

from ai_engine import settings as engine_settings
from shared.errors import validation_error

SK = "QASETTINGS"
PROJECT_RE = re.compile(r"^prj_[0-9a-z]{26}$")
MAX_PROJECTS = 50
DEFAULTS: dict[str, Any] = {
    "visual_qa_enabled": False,
    "visual_qa_project_ids": [],
    "visual_qa_allow_external_providers": False,
    "visual_qa_include_notes": False,
    "visual_qa_max_evidence": 5,
    "visual_qa_max_bytes": 5 * 1024 * 1024,
}
BOOLEANS = ("visual_qa_enabled", "visual_qa_allow_external_providers", "visual_qa_include_notes")
LIMITS = {"visual_qa_max_evidence": (1, 10), "visual_qa_max_bytes": (1024, 20 * 1024 * 1024)}
NOTE = (
    "Visual QA analyses evidence you already uploaded, only for the projects listed here. While external providers "
    "are not allowed, runs are refused unless every routed model is Simulated or a local endpoint. Image bytes are "
    "never sent to a provider in this version: only evidence metadata (and tester notes when allowed)."
)


def get_settings(account_id: str) -> dict[str, Any]:
    item = engine_settings._load(account_id, SK)
    out = engine_settings._merged(DEFAULTS, item)
    return engine_settings.plain(out)


def public(account_id: str) -> dict[str, Any]:
    return {**get_settings(account_id), "note": NOTE}


def update(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    payload = engine_settings._require_object(payload)
    current = get_settings(account_id)
    engine_settings._check_version(payload, int(current.get("version") or 0))
    issues: list[dict[str, str]] = []
    for key in payload:
        if key not in DEFAULTS and key != "version":
            issues.append({"field": str(key)[:64], "issue": "unknown field"})
    values = {k: current[k] for k in DEFAULTS}
    for name in BOOLEANS:
        if name in payload:
            if not isinstance(payload[name], bool):
                issues.append({"field": name, "issue": "must be true or false"})
            else:
                values[name] = payload[name]
    for name, (low, high) in LIMITS.items():
        if name in payload:
            value = payload[name]
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                issues.append({"field": name, "issue": f"must be an integer {low}..{high}"})
            else:
                values[name] = value
    if "visual_qa_project_ids" in payload:
        ids = payload["visual_qa_project_ids"]
        if (
            not isinstance(ids, list)
            or len(ids) > MAX_PROJECTS
            or not all(isinstance(i, str) and PROJECT_RE.match(i) for i in ids)
        ):
            issues.append({"field": "visual_qa_project_ids", "issue": f"must be at most {MAX_PROJECTS} project ids"})
        else:
            from projects.service import get_project
            from shared.errors import ApiError

            for pid in ids:
                try:
                    get_project(account_id, pid)  # only this account's projects (404 otherwise)
                except ApiError:
                    issues.append({"field": "visual_qa_project_ids", "issue": "unknown project"})
                    break
            values["visual_qa_project_ids"] = list(dict.fromkeys(ids))
    if issues:
        raise validation_error(issues)
    engine_settings._save(account_id, SK, values, int(current.get("version") or 0), actor)
    engine_settings._audit(
        account_id,
        actor,
        "ai.qa_settings.updated",
        SK,
        {k: values[k] for k in BOOLEANS} | {"visual_qa_projects": len(values["visual_qa_project_ids"])},
    )
    return public(account_id)


def include_tester_notes(account_id: str) -> bool:
    """Whether evidence descriptions (tester notes) may be put into an AI context: only with
    ``visual_qa_include_notes`` (default false). Every QA feature that reads evidence honours it, not only visual QA."""
    return bool(get_settings(account_id).get("visual_qa_include_notes"))


def visual_allowed(account_id: str, project_id: str | None) -> tuple[bool, str | None]:
    """Whether visual QA may analyse this project's evidence at all (the routing check is separate)."""
    current = get_settings(account_id)
    if not current["visual_qa_enabled"]:
        return False, "Visual QA is disabled for this account (AI QA settings)."
    if project_id not in (current.get("visual_qa_project_ids") or []):
        return False, "Visual QA is not authorized for this project (AI QA settings)."
    return True, None
