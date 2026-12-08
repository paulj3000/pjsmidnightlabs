"""Code review, security review and architecture review reports (spec section 46), generated on demand.

A report separates **current facts** (what was reviewed: repository, exact SHAs, snapshot source and its
verification, files, the people's status decisions) from **AI recommendations** (findings and analysis, labelled as
advisory and, when applicable, Simulated). Markdown export escapes nothing into links or HTML of its own; AI text is
quoted as data. JSON export is the same structure. Reports are never committed to a repository or posted anywhere.
Versioning: each report states the review version and generation time; stored report version history is an
extension point (docs/ai/code-review-reports.md).
"""

from __future__ import annotations

import re
from typing import Any

from ai_features._review import common as rc
from ai_features._review import store
from shared.timeutil import now_iso

MD_SPECIAL = re.compile(r"([\\`*_{}\[\]<>()#+!|])")


def _md(text: Any) -> str:
    """Neutralize Markdown/HTML control characters in untrusted text (it stays readable)."""
    return MD_SPECIAL.sub(r"\\\1", str(text or "")).replace("\n", " ")


def build(account_id: str, review_id: str) -> dict[str, Any]:
    review = store.get_review(account_id, review_id)
    findings = review.pop("findings")
    facts = {
        "repository": review["repository"],
        "pull_number": review.get("pull_number"),
        "reviewed_head_sha": review["head_sha"],
        "base_sha": review.get("base_sha"),
        "incremental": review.get("incremental"),
        "source": review["source"],
        "files": review.get("files"),
        "status": review["status"],
        "staleness": review["staleness"],
        "references": review.get("references"),
        "context_truncated": review.get("context_truncated"),
    }
    decisions = [
        {"finding_id": f["finding_id"], "title": f["title"], **entry}
        for f in findings
        for entry in f.get("history") or []
        if entry.get("actor") != "ai"
    ]
    return {
        "report_type": f"{review['kind']}_review",
        "generated_at": now_iso(),
        "review_id": review_id,
        "review_version": review.get("version"),
        "simulated": review["simulated"],
        "label": review["label"],
        "advisory_notice": review["notice"],
        "current_facts": facts,
        "historical_information": {
            "earlier_reviews_in_thread": review.get("base_review_id"),
            "carried_forward": (review.get("counts") or {}).get("carried_forward", 0),
            "decision_history": decisions[:200],
        },
        "ai_recommendations": {
            "summary": review.get("summary"),
            "findings": [
                {
                    k: f.get(k)
                    for k in (
                        "finding_id",
                        "severity",
                        "category",
                        "title",
                        "status",
                        "file_path",
                        "line_start",
                        "line_end",
                        "reference",
                        "reviewed_sha",
                        "reevaluation",
                        "explanation",
                        "impact",
                        "recommended_correction",
                        "recommended_tests",
                        "limitations",
                        "confirmation",
                    )
                }
                for f in findings
            ],
            "artifacts": review.get("artifacts"),
            "missing_information": review.get("missing_information"),
            "limitations": review.get("limitations"),
        },
    }


def markdown(report: dict[str, Any]) -> str:
    facts = report["current_facts"]
    ai = report["ai_recommendations"]
    lines = [
        f"# {report['report_type'].replace('_', ' ').title()} report",
        "",
        f"Generated {report['generated_at']} for review {report['review_id']} (version {report['review_version']}).",
    ]
    if report.get("simulated"):
        lines += ["", "**Simulated** -- produced by the Simulated provider for development and tests."]
    lines += [
        "",
        f"> {report['advisory_notice']}",
        "",
        "## Current facts",
        "",
        f"- Repository: {_md(facts['repository'])}"
        + (f" (pull request #{facts['pull_number']})" if facts.get("pull_number") else ""),
        f"- Reviewed commit: `{facts['reviewed_head_sha']}`"
        + (f" (base `{facts['base_sha']}`)" if facts.get("base_sha") else ""),
        f"- Snapshot source: {facts['source'].get('type')}; verified against GitHub: "
        f"{'yes' if facts['source'].get('verified_against_github') else 'no (supplied by the user)'}; "
        f"complete: {'yes' if facts['source'].get('complete') else 'no'}",
        f"- Files reviewed: {len(facts.get('files') or [])}",
        f"- Status: {facts['status']}"
        + (f" -- stale: {_md(facts['staleness'].get('reason'))}" if facts["staleness"].get("stale") else ""),
        "",
        "## AI recommendations (advisory)",
        "",
        _md(ai.get("summary")) or "No summary.",
        "",
    ]
    for f in ai["findings"]:
        ref = f.get("reference") or {}
        where = rc.code_span(f["file_path"]) if f.get("file_path") else "no verified file"
        if f.get("line_start"):
            where += f" lines {f['line_start']}-{f['line_end']}"
        if ref.get("status") in ("invalid_lines", "unknown_file"):
            where += f" (reference rejected: {_md(ref.get('reason'))})"
        lines += [
            f"### [{f['severity']}] {_md(f['title'])}",
            "",
            f"- Category: {f['category']}; status: {f['status']}"
            + (f"; {f['confirmation']}" if f.get("confirmation") else "")
            + (f"; re-evaluation: {f['reevaluation']}" if f.get("reevaluation") else ""),
            f"- Location: {where} at `{f.get('reviewed_sha')}`",
            f"- Explanation: {_md(f.get('explanation'))}",
            f"- Impact: {_md(f.get('impact'))}",
            f"- Recommended correction: {_md(f.get('recommended_correction'))}",
        ]
        if f.get("recommended_tests"):
            lines.append("- Recommended tests: " + "; ".join(_md(t) for t in f["recommended_tests"]))
        if f.get("limitations"):
            lines.append(f"- Limitations: {_md(f['limitations'])}")
        lines.append("")
    history = report["historical_information"]["decision_history"]
    lines += ["## Decision history (people)", ""]
    lines += [
        f"- {h.get('at')}: {_md(h.get('actor'))} set {_md(h.get('title'))} to {h.get('status')}"
        + (f" -- {_md(h.get('reason'))}" if h.get("reason") else "")
        for h in history
    ] or ["- No decisions recorded."]
    if ai.get("limitations") or ai.get("missing_information"):
        lines += ["", "## Limitations", ""]
        lines += [f"- {_md(x)}" for x in (ai.get("missing_information") or [])]
        if ai.get("limitations"):
            lines.append(f"- {_md(ai['limitations'])}")
    return "\n".join(lines) + "\n"
