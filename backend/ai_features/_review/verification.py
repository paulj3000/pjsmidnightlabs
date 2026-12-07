"""Independent engineering verification ledger (spec section 42).

For the exact commit a review covers, list every kind of evidence the platform holds -- separately, never merged into
one verdict -- and evaluate the default independent-verification policy:

==========================  ==========================================================================================
evidence type               source (read-only, account-scoped)
==========================  ==========================================================================================
ai_recommendation           AI reviews of this commit (this subsystem). Several AI opinions are still *not*
                            verification of the software's behaviour.
agent_reported              tasks linked to this review's findings and their reported status (an agent's report of
                            its own work is a claim, not evidence)
automated_test_evidence     QA Manager automated reports recorded for this commit
verified_github_activity    GitHub check runs synced for this commit and human pull request reviews
human_qa_evidence           completed manual QA runs recorded for this commit
formal_approval             owner approvals of release candidates containing this commit (QA Manager)
==========================  ==========================================================================================

Default policy (v0.7; per-project customization is an extension point, docs/ai/code-review.md): the development
agent is never the sole verifier; an independent code review needs a human approval on GitHub (AI reviews do not
satisfy it), automated tests need passing reports or checks, manual QA needs a completed run, and the release needs
the owner's approval. ``independently_verified`` is true only when every step is satisfied by non-AI evidence.
"""

from __future__ import annotations

from typing import Any

from ai_features._review import store

POLICY = (
    ("implementation", "Development agent implements the change", None),
    ("independent_code_review", "Someone other than the author reviews the change", "verified_github_activity"),
    ("ai_code_review", "AI Code Reviewer looks for potential defects (advisory)", "ai_recommendation"),
    ("automated_tests", "Automated tests pass on this commit", "automated_test_evidence"),
    ("manual_qa", "Owner or QA performs manual acceptance testing", "human_qa_evidence"),
    ("release_approval", "Owner approves the release (QA Manager)", "formal_approval"),
)


def _qa_items(account_id: str, project_id: str, prefix: str, maximum: int) -> list[dict[str, Any]]:
    from qa import common as qc
    from qa.keys import qa_partition

    try:
        return [
            i
            for i in qc.load_all(qa_partition(account_id, project_id), prefix, maximum=maximum, forward=False)
            if i.get("account_id", account_id) == account_id
        ]
    except Exception:
        return []


def _matches(sha: str, value: Any) -> bool:
    return isinstance(value, str) and len(value) >= 7 and sha.startswith(value.lower())


def ledger(account_id: str, review_id: str) -> dict[str, Any]:
    item = store.plain(store.get_review_item(account_id, review_id))
    sha, pid = str(item["head_sha"]), str(item["project_id"])
    evidence: dict[str, dict[str, Any]] = {}

    ai_reviews = [
        {"review_id": r["review_id"], "kind": r.get("kind"), "status": r.get("status"), "simulated": r.get("simulated")}
        for r in (store.plain(x) for x in store.load_reviews(account_id))
        if r.get("head_sha") == sha and r.get("project_id") == pid
    ]
    evidence["ai_recommendation"] = {
        "present": bool(ai_reviews),
        "items": ai_reviews[:20],
        "note": "AI opinions. Multiple AI reviews do not count as independent verification of software behaviour.",
    }

    thread = str(item.get("thread_id") or item["review_id"])
    task_ids = sorted({str(f["task_id"]) for f in store.thread_findings(account_id, thread) if f.get("task_id")})
    tasks = []
    from ai_features._pm_common import current_task

    for tid in task_ids[:20]:
        task = current_task(account_id, pid, tid)
        if task:
            tasks.append(
                {"task_id": tid, "status": task.get("status"), "assigned_agent_id": task.get("assigned_agent_id")}
            )
    evidence["agent_reported"] = {
        "present": bool(tasks),
        "items": tasks,
        "note": "Task status is reported by the people or agents doing the work; it is a claim, not evidence.",
    }

    reports = [
        {"report_id": r.get("report_id"), "suite": r.get("suite"), "outcome": r.get("outcome")}
        for r in _qa_items(account_id, pid, "AREPORT#", 500)
        if _matches(sha, r.get("commit_sha"))
    ]
    evidence["automated_test_evidence"] = {
        "present": bool(reports),
        "items": reports[:20],
        "passed": bool(reports) and all(r["outcome"] == "passed" for r in reports),
    }

    checks = {"state": "unknown"}
    pr_review: dict[str, Any] | None = None
    try:
        from github import store as gh_store
        from shared.platform_keys import num

        checks = gh_store.checks_state(account_id, item["repo_id"], sha)
        if item.get("pull_number"):
            pr = gh_store.get_entity(account_id, item["repo_id"], f"PR#{num(int(item['pull_number']))}")
            if pr:
                pr_review = gh_store.review_state(account_id, item["repo_id"], pr) | {"head_sha": pr.get("head_sha")}
    except Exception:  # GitHub data missing or unreadable: reported as unknown below, never as passed
        checks, pr_review = {"state": "unknown"}, None
    evidence["verified_github_activity"] = {
        "present": checks.get("state") != "unknown" or pr_review is not None,
        "checks": checks,
        "pull_request_review": pr_review,
        "note": "Synced from GitHub by GitHub Manager (read-only).",
    }

    runs = [
        {"run_id": r.get("run_id"), "status": r.get("status"), "environment": r.get("environment")}
        for r in _qa_items(account_id, pid, "RUN#", 500)
        if _matches(sha, r.get("commit_sha"))
    ]
    evidence["human_qa_evidence"] = {
        "present": any(r["status"] == "completed" for r in runs),
        "items": runs[:20],
    }

    approvals = []
    for rc_item in _qa_items(account_id, pid, "RC#", 200):
        if any(_matches(sha, c.get("commit_sha")) for c in rc_item.get("commits") or [] if isinstance(c, dict)):
            approvals.append(
                {"rc_id": rc_item.get("rc_id"), "name": rc_item.get("name"), "status": rc_item.get("status")}
            )
    evidence["formal_approval"] = {
        "present": any(a["status"] == "approved" for a in approvals),
        "items": approvals[:20],
        "note": "Only an owner approval in the QA Manager is a formal approval; AI reviews never are.",
    }

    def satisfied(step: str) -> bool:
        if step == "independent_code_review":
            return bool(pr_review and pr_review.get("approvals") and pr_review.get("head_sha") == sha)
        if step == "ai_code_review":
            return any(r["status"] == "completed" for r in ai_reviews)
        if step == "automated_tests":
            return evidence["automated_test_evidence"]["passed"] or checks.get("state") == "success"
        if step == "manual_qa":
            return evidence["human_qa_evidence"]["present"]
        if step == "release_approval":
            return evidence["formal_approval"]["present"]
        return True

    steps = [
        {
            "step": s,
            "label": label,
            "evidence_type": etype,
            "satisfied": satisfied(s),
            "advisory": s == "ai_code_review",
        }
        for s, label, etype in POLICY
    ]
    required = [s for s in steps if s["step"] not in ("implementation", "ai_code_review")]
    return {
        "review_id": review_id,
        "repository": item.get("repository"),
        "head_sha": sha,
        "policy": "default",
        "policy_customizable": False,
        "steps": steps,
        "evidence": evidence,
        "independently_verified": all(s["satisfied"] for s in required),
        "note": "The development agent is not the sole authority verifying its own work, and AI reviews never count "
        "as independent verification of actual software behaviour.",
    }
