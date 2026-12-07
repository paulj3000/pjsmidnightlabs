"""Context builder and simulated output shared by the review features (``review.code``, ``review.security``,
``review.architecture``).

The builder reads ONE review of the authenticated account (``ContextRequest.account_id``; the review id comes from
the run input but is only ever looked up inside that account's partition) and turns its stored snapshot into
untrusted data items:

=====================================  ============================================================================
ref                                    data
=====================================  ============================================================================
``review:<review_id>``                 repository, target, exact head/base SHA, source verification, file list
``tool:tNN``                           supplied static-analysis / dependency-audit results (security reviews)
``prior:<finding_id>``                 unresolved findings of earlier reviews in changed files (incremental reviews)
``file:fNNN``                          one snapshot file with numbered new-side lines (``12+|`` marks added lines)
``hunk:fNNN.<start>-<end>``            one changed range (citable evidence)
=====================================  ============================================================================

Items are dropped from the end when the context budget is exceeded (hunks, then files), and the run records the
truncation; a finding citing a file the model was not given is rejected at materialization.
"""

from __future__ import annotations

import re
from typing import Any

from ai_engine.errors import context_unavailable
from ai_engine.features import ContextItem, ContextRequest, SimulationInput
from ai_features._review import common as rc

SOURCE = "ai_features.review.snapshot"
MAX_FILE_CHARS = 12_000
MAX_ITEMS = 195
HUNK_REF_RE = re.compile(r"^hunk:(f\d{3})\.(\d+)-(\d+)$")


def _review(req: ContextRequest) -> dict[str, Any]:
    from ai_features._review import store
    from shared.errors import ApiError

    try:
        item = store.get_review_item(req.account_id, req.input.get("review_id"))
    except ApiError as exc:
        raise context_unavailable("The review of this run was not found in your account.") from exc
    if item.get("project_id") != req.project_id or item.get("feature") != req.feature:
        raise context_unavailable("The review does not belong to this project or feature.")
    return item


def build(req: ContextRequest) -> list[ContextItem]:
    from ai_features._review import store

    item = store.plain(_review(req))
    review_id = item["review_id"]
    pid = req.project_id
    files = store.snapshot_files(req.account_id, review_id)
    out: list[ContextItem] = [
        ContextItem(
            f"review:{review_id}",
            "review",
            SOURCE,
            {
                "repository": item.get("repository"),
                "review_kind": item.get("kind"),
                "target": item.get("target"),
                "focus": item.get("focus"),
                "pull_number": item.get("pull_number"),
                "reviewed_head_sha": item.get("head_sha"),
                "base_sha": item.get("base_sha"),
                "incremental": bool(item.get("incremental")),
                "snapshot_source": (item.get("source") or {}).get("type"),
                "verified_against_github": (item.get("source") or {}).get("verified_against_github"),
                "snapshot_complete": (item.get("source") or {}).get("complete"),
                "snapshot_notes": (item.get("source") or {}).get("notes") or [],
                "files": [f"{rc.file_ref(int(f['index']))} {f['path']} ({f.get('status')})" for f in files][:100],
                "note": "Only the files listed here were given to you; review only them.",
            },
            pid,
        )
    ]
    for idx, tool in enumerate(item.get("tool_findings") or []):
        out.append(ContextItem(f"tool:t{idx:02d}", "tool_findings", "supplied.static_analysis", dict(tool), pid))
    if item.get("incremental"):
        changed = {f["path"] for f in files} | {f["previous_path"] for f in files if f.get("previous_path")}
        thread = str(item.get("thread_id") or review_id)
        for f in store.thread_findings(req.account_id, thread):
            f = store.plain(f)
            if f.get("status") not in rc.UNRESOLVED_STATUSES or f.get("file_path") not in changed:
                continue
            out.append(
                ContextItem(
                    f"prior:{f['finding_id']}",
                    "prior_findings",
                    "ai_features.review.findings",
                    {
                        "title": f.get("title"),
                        "category": f.get("category"),
                        "severity": f.get("severity"),
                        "file_path": f.get("file_path"),
                        "line_start": f.get("line_start"),
                        "line_end": f.get("line_end"),
                        "reported_at_sha": f.get("reviewed_sha"),
                        "status": f.get("status"),
                    },
                    pid,
                )
            )
            if len(out) >= 60:
                break
    hunk_items: list[ContextItem] = []
    for f in files:
        ref = rc.file_ref(int(f["index"]))
        lines = store.file_lines(f)
        numbered, cut = lines.numbered(MAX_FILE_CHARS)
        out.append(
            ContextItem(
                ref,
                "source_files",
                SOURCE,
                {
                    "path": f["path"],
                    "status": f.get("status"),
                    "previous_path": f.get("previous_path"),
                    "binary": bool(f.get("binary")),
                    "partial": bool(f.get("truncated") or f.get("patch_unavailable") or cut),
                    "visible_line_ranges": lines.ranges[:50],
                    "numbered_lines": numbered,
                },
                pid,
            )
        )
        for start, length in f.get("hunks") or []:
            if int(length) <= 0:
                continue
            end = int(start) + int(length) - 1
            hunk_items.append(
                ContextItem(
                    f"hunk:f{int(f['index']):03d}.{int(start)}-{end}",
                    "changed_ranges",
                    SOURCE,
                    {"file_ref": ref, "path": f["path"], "new_start": int(start), "new_end": end},
                    pid,
                )
            )
    return (out + hunk_items)[:MAX_ITEMS]


def _hunks(refs: tuple[str, ...]) -> list[tuple[str, int, int, str]]:
    out = []
    for ref in refs:
        m = HUNK_REF_RE.match(ref)
        if m:
            out.append((f"file:{m.group(1)}", int(m.group(2)), int(m.group(3)), ref))
    return out


def simulate(sim: SimulationInput, category: str, title: str, *, extra: dict[str, Any] | None = None) -> dict:
    """Deterministic, schema-valid output that cites only the run's refs (no data text is echoed)."""
    refs = tuple(sim.refs)
    files = [r for r in refs if rc.file_index(r) is not None]
    hunks = _hunks(refs)
    findings = []
    if hunks:
        file_ref, start, end, hunk = hunks[0]
        findings.append(
            {
                "file_ref": file_ref,
                "line_start": start,
                "line_end": min(end, start + 1),
                "category": category,
                "severity": "medium",
                "title": title,
                "explanation": "Simulated: the changed lines are flagged for a human look. This is not a real review.",
                "impact": "Simulated impact.",
                "recommended_correction": "Simulated: review the changed lines.",
                "recommended_tests": ["Add a unit test covering the changed lines."],
                "limitations": rc.SIMULATED_NOTE,
                "standard": "general_recommendation",
                "evidence_refs": [hunk, file_ref],
            }
        )
    elif files:
        findings.append(
            {
                "file_ref": files[0],
                "line_start": None,
                "line_end": None,
                "category": category,
                "severity": "low",
                "title": title,
                "explanation": "Simulated: file-level observation. This is not a real review.",
                "impact": "Simulated impact.",
                "recommended_correction": "Simulated: no specific correction.",
                "recommended_tests": [],
                "limitations": rc.SIMULATED_NOTE,
                "standard": "general_recommendation",
                "evidence_refs": [files[0]],
            }
        )
    tools = [r for r in refs if r.startswith("tool:")]
    if tools and files:
        findings.append(
            {
                "file_ref": None,
                "line_start": None,
                "line_end": None,
                "category": category,
                "severity": "low",
                "title": "Simulated: a supplied tool result needs triage",
                "explanation": "Simulated: a static-analysis result was supplied; it is not confirmed.",
                "impact": "Unknown until verified.",
                "recommended_correction": "Triage the tool result.",
                "recommended_tests": [],
                "limitations": rc.SIMULATED_NOTE,
                "standard": "general_recommendation",
                "evidence_refs": tools[:3],
            }
        )
    prior = [r for r in refs if r.startswith("prior:")]
    return {
        "summary": f"Simulated review of {len(files)} file(s) with {len(findings)} finding(s).",
        "findings": findings,
        "prior_findings": [{"prior_ref": p, "assessment": "unclear", "note": None} for p in prior][:40],
        "reevaluation_areas": [],
        "missing_information": [] if files else ["No reviewable files were available."],
        "limitations": rc.SIMULATED_NOTE,
        **(extra or {}),
    }
