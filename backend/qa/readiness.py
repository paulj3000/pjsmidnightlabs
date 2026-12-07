"""QA Manager: release candidates, readiness assessment and owner approval.

A release candidate (``RC#<rc_id>``) names the exact commits being released
(``{repository, commit_sha (40 hex), pull_number?}``, at most 20) and a list of
quality gates (copied from the project's ``default_gates`` when not given).

``POST .../assess`` evaluates every gate STRICTLY against the candidate's
commits and environment. Results recorded for any other commit never count,
and missing or unknown evidence never passes a gate:

* ``manual_plans`` – for each configured plan, the latest *completed* run of
  that plan on one of the release commits (full SHA or a prefix of at least 7
  characters, same repository when the run names one) in the release
  environment. Passed only when every execution is finalized and passed
  (``not_applicable`` is ignored, but at least one case must have passed);
  failed/blocked → failed, skipped/not_run/unfinalized → incomplete. No plans
  configured → incomplete.
* ``automated_suites`` – automated reports (``AREPORT#``) for the release
  commits; each configured suite (or, with none configured, every suite
  reported) must have its latest report outcome ``passed``. No reports → unknown.
* ``github_checks`` – synced check runs on each release commit of a tracked
  repository; every check (or every configured check name, latest run per
  name) must be completed with ``success`` (named checks) or
  success/neutral/skipped (all-checks mode). No data → unknown.
* ``code_review`` – each release commit needs a ``pull_number`` whose synced
  pull request has at least ``min_approvals`` approvals and no changes
  requested (and is merged or has the release commit as its head). Missing → unknown.
* ``defect_threshold`` – open defects by severity in the project must not
  exceed ``max_critical``/``max_high`` (default 0) and optional
  ``max_medium``/``max_low``.
* ``regression`` – the configured recommendation (or the latest approved one
  for a release commit) must be approved, have complete coverage and its plan
  must pass under the ``manual_plans`` rules. None → incomplete.
* ``security`` / ``performance`` – configured ``plan_ids`` and ``suites`` under
  the manual/automated rules; nothing configured → incomplete.
* ``owner_approval`` – always incomplete in an assessment; satisfied only by an
  approval decision on that assessment.

Status: any required gate failed → ``blocked``; every required gate other
than ``owner_approval`` passed (or not applicable) → ``ready_for_approval``;
otherwise ``in_progress``. A new assessment (or a change of commits, gates or
environment) replaces any earlier approval. Approval is allowed only when the
latest assessment is ``ready_for_approval``. Nothing here deploys, merges or
writes to GitHub.
"""

from __future__ import annotations

import re
from typing import Any

from activity.service import record_activity, record_audit
from shared import db
from shared.errors import bad_request, conflict
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .defects import find_tracked_repo, plain, qa_settings
from .keys import APPROVAL, AREPORT, ASSESS, DEFECT, EXEC, PLAN, RC, RREC, RUN

FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MAX_COMMITS = 20
SEVERITY_LIMITS = (
    ("critical", "max_critical", 0),
    ("high", "max_high", 0),
    ("medium", "max_medium", None),
    ("low", "max_low", None),
)
RANK = {"failed": 0, "incomplete": 1, "unknown": 2, "passed": 3, "not_applicable": 4}


def _result(result: str, summary: str, details: list[str] | None = None, evidence: list[dict] | None = None) -> dict:
    return {"result": result, "summary": summary, "details": (details or [])[:50], "evidence": (evidence or [])[:50]}


def combine(parts: list[dict[str, Any]], empty_summary: str) -> dict[str, Any]:
    """Worst result wins: failed > incomplete > unknown > passed."""
    if not parts:
        return _result("incomplete", empty_summary)
    worst = min(parts, key=lambda p: RANK[p["result"]])["result"]
    if worst == "not_applicable":
        worst = "passed"
    details = [d for p in parts for d in p["details"]]
    evidence = [e for p in parts for e in p["evidence"]]
    summaries = [p["summary"] for p in parts if p["result"] == worst] or [parts[0]["summary"]]
    return _result(worst, "; ".join(summaries)[:500], details, evidence)


# ---------------------------------------------------------------- validation


def _commits(value: Any, issues: c.Issues) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or len(value) > MAX_COMMITS:
        issues.add("commits", f"must be a list of at most {MAX_COMMITS} commits")
        return None
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(value):
        field = f"commits[{idx}]"
        if not isinstance(entry, dict) or set(entry) - {"repository", "commit_sha", "pull_number"}:
            issues.add(field, "must be {repository, commit_sha, pull_number?}")
            continue
        repo = entry.get("repository")
        if not isinstance(repo, str) or not c.REPO_FULL_NAME_RE.match(repo.strip()):
            issues.add(f"{field}.repository", "must be a repository full name (owner/name)")
            continue
        sha = entry.get("commit_sha")
        if not isinstance(sha, str) or not FULL_SHA_RE.match(sha.strip().lower()):
            issues.add(f"{field}.commit_sha", "must be a full 40-character commit SHA")
            continue
        commit: dict[str, Any] = {"repository": repo.strip(), "commit_sha": sha.strip().lower()}
        pr = entry.get("pull_number")
        if pr is not None:
            if isinstance(pr, bool) or not isinstance(pr, int) or not 1 <= pr <= 10**9:
                issues.add(f"{field}.pull_number", "must be a positive integer")
                continue
            commit["pull_number"] = pr
        if any(
            o["repository"].lower() == commit["repository"].lower() and o["commit_sha"] == commit["commit_sha"]
            for o in out
        ):
            continue
        out.append(commit)
    return out


def _gates(value: Any, issues: c.Issues) -> list[dict[str, Any]] | None:
    from .settings import validate_gates

    if isinstance(value, list):
        value = [
            {**g, "gate_id": g.get("gate_id") or f"g{idx + 1}"} if isinstance(g, dict) else g
            for idx, g in enumerate(value)
        ]
    return validate_gates(value, issues, "gates")


def _validate(payload: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    issues = c.Issues()
    allowed = {"name", "version_label", "environment", "commits", "gates", "notes", "expected_version"}
    for key in payload:
        if key not in allowed:
            issues.add(key, "unknown field")
    out: dict[str, Any] = {}
    if creating or "name" in payload:
        out["name"] = c.text(payload, "name", 120, issues, required=True)
    for name, limit in (("version_label", 64), ("notes", 5000)):
        if name in payload:
            out[name] = c.text(payload, name, limit, issues, multiline=name == "notes")
    if creating or "environment" in payload:
        out["environment"] = c.choice(payload, "environment", c.ENVIRONMENTS, issues, required=creating, default=None)
        if not creating and out["environment"] is None:
            out.pop("environment")
    if "commits" in payload:
        out["commits"] = _commits(payload["commits"], issues)
    if "gates" in payload:
        out["gates"] = _gates(payload["gates"], issues)
    c.expected_version(payload, issues)
    issues.raise_if_any()
    return out


def public_rc(item: dict[str, Any]) -> dict[str, Any]:
    out = plain(c.clean(item))
    out["commits"] = list(out.get("commits") or [])
    out["gates"] = list(out.get("gates") or [])
    return out


def _get_rc(pk: str, rc_id: str, *, consistent: bool = False) -> dict[str, Any]:
    c.check_id("release", rc_id, "Release candidate")
    return c.must_get(pk, f"{RC}{rc_id}", "Release candidate", consistent=consistent)


# ---------------------------------------------------------------- CRUD


def create_release(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    fields = _validate(c.body_object(payload), creating=True)
    if "gates" not in fields:
        fields["gates"] = [
            {**g, "gate_id": f"g{idx + 1}"}
            for idx, g in enumerate(qa_settings(account_id, project_id).get("default_gates") or [])
        ]
    ts = now_iso()
    rc_id = c.new_id("release")
    item = {
        **{k: v for k, v in fields.items() if v is not None},
        "pk": pk,
        "sk": f"{RC}{rc_id}",
        "account_id": account_id,
        "project_id": project_id,
        "rc_id": rc_id,
        "commits": fields.get("commits") or [],
        "status": "not_assessed",
        "version": 1,
        "created_at": ts,
        "updated_at": ts,
        "created_by": actor[:200],
    }
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    record_audit(
        account_id, actor, "qa.release_created", "release", rc_id, {"project_id": project_id, "name": item["name"]}
    )
    return public_rc(item)


def update_release(account_id: str, project_id: str, rc_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    payload = c.body_object(payload)
    item = _get_rc(pk, rc_id, consistent=True)
    fields = _validate(payload, creating=False)
    version = c.check_expected(item, payload.get("expected_version"), "release candidate")
    sets = {k: v for k, v in fields.items() if v is not None}
    removes = [k for k, v in fields.items() if v is None and k in ("version_label", "notes")]
    if any(k in sets and plain(item.get(k)) != sets[k] for k in ("commits", "gates", "environment")):
        # The evidence the last assessment/approval was based on no longer applies.
        sets["status"] = "not_assessed"
        removes.append("latest_assessment_id")
    sets["updated_at"] = now_iso()
    c.versioned_update(
        pk, item["sk"], current_version=version, sets=sets, removes=removes or None, label="release candidate"
    )
    record_audit(account_id, actor, "qa.release_updated", "release", rc_id, {"fields": sorted(fields)})
    return public_rc(_get_rc(pk, rc_id, consistent=True))


def list_releases(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    pk = c.project_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=25, maximum=100)
    items = c.load_all(pk, RC, maximum=1000, forward=False)
    if params.get("status"):
        if params["status"] not in c.READINESS_STATUSES:
            raise bad_request("Unknown status filter.", "invalid_filter")
        items = [i for i in items if i.get("status") == params["status"]]
    items.sort(key=lambda i: i.get("updated_at") or "", reverse=True)
    offset = decode_offset_cursor(params.get("cursor"), c.MAX_ITEMS_LOADED)
    page = items[offset : offset + limit]
    nxt = offset + limit
    return [public_rc(i) for i in page], {
        "limit": limit,
        "next_cursor": encode_cursor("off", nxt) if nxt < len(items) else None,
    }


def public_assessment(item: dict[str, Any]) -> dict[str, Any]:
    out = plain(c.clean(item))
    out.pop("project_id", None)
    return out


def public_approval(item: dict[str, Any]) -> dict[str, Any]:
    return {
        k: item[k] for k in ("approval_id", "rc_id", "assessment_id", "decision", "notes", "actor", "at") if k in item
    }


def release_detail(account_id: str, project_id: str, rc_id: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    item = _get_rc(pk, rc_id)
    out = public_rc(item)
    if item.get("latest_assessment_id"):
        assessment = c.get_item(pk, f"{ASSESS}{rc_id}#{item['latest_assessment_id']}")
        if assessment:
            out["latest_assessment"] = public_assessment(assessment)
    approvals = c.load_all(pk, f"{APPROVAL}{rc_id}#", maximum=100, forward=False)
    out["approvals"] = [public_approval(a) for a in approvals]
    return out


def list_assessments(account_id: str, project_id: str, rc_id: str) -> list[dict[str, Any]]:
    pk = c.project_pk(account_id, project_id)
    _get_rc(pk, rc_id)
    return [public_assessment(a) for a in c.load_all(pk, f"{ASSESS}{rc_id}#", maximum=50, forward=False)]


# ---------------------------------------------------------------- gate evaluation


class Evidence:
    """Lazily loaded, bounded project data used by one assessment."""

    def __init__(self, account_id: str, pk: str, rc: dict[str, Any]) -> None:
        self.account_id = account_id
        self.pk = pk
        self.commits = plain(rc.get("commits") or [])
        self.environment = rc.get("environment")
        self._runs: list[dict[str, Any]] | None = None
        self._reports: list[dict[str, Any]] | None = None
        self._repos: dict[str, dict[str, Any] | None] = {}

    def commit_match(self, sha: Any, repository: Any = None) -> dict[str, Any] | None:
        """The release commit ``sha`` refers to (prefix ≥ 7), or None. Other commits never count."""
        if not isinstance(sha, str) or not c.SHA_RE.match(sha.lower()):
            return None
        sha = sha.lower()
        for commit in self.commits:
            if commit["commit_sha"].startswith(sha):
                if repository and str(repository).lower() != commit["repository"].lower():
                    continue
                return commit
        return None

    @property
    def runs(self) -> list[dict[str, Any]]:
        if self._runs is None:
            self._runs = c.load_all(self.pk, RUN)
        return self._runs

    @property
    def reports(self) -> list[dict[str, Any]]:
        if self._reports is None:
            self._reports = [
                r
                for r in c.load_all(self.pk, AREPORT, maximum=2000, forward=False)
                if self.commit_match(r.get("commit_sha"), r.get("repository"))
            ]
        return self._reports

    def repo(self, full_name: str) -> dict[str, Any] | None:
        key = full_name.lower()
        if key not in self._repos:
            self._repos[key] = find_tracked_repo(self.account_id, full_name)
        return self._repos[key]


def eval_plan(ev: Evidence, plan_id: str) -> dict[str, Any]:
    plan = c.get_item(ev.pk, f"{PLAN}{plan_id}")
    if not plan:
        return _result("incomplete", f"Plan {plan_id} not found", [f"Plan {plan_id} does not exist in this project."])
    name = str(plan.get("name") or plan_id)
    candidates = [
        r
        for r in ev.runs
        if r.get("plan_id") == plan_id
        and r.get("status") == "completed"
        and r.get("environment") == ev.environment
        and ev.commit_match(r.get("commit_sha"), r.get("repository"))
    ]
    if not candidates:
        return _result(
            "incomplete",
            f"No completed run of plan {name} on the release commits in {ev.environment}",
            [f"Plan {name}: runs on other commits or environments do not count."],
        )
    run = max(candidates, key=lambda r: (r.get("completed_at") or "", r.get("run_id") or ""))
    evidence = [{"label": f"Run of {name}", "ref": run.get("run_id")}]
    executions = c.load_all(ev.pk, f"{EXEC}{run['run_id']}#", maximum=2000)
    failed: list[str] = []
    pending: list[str] = []
    passed = 0
    for ex in executions:
        title = str((ex.get("case_snapshot") or {}).get("title") or ex.get("title") or ex.get("case_id"))
        result = ex.get("result")
        if not ex.get("finalized"):
            pending.append(f"{title}: not finalized")
        elif result in ("failed", "blocked"):
            failed.append(f"{title}: {result}")
        elif result == "passed":
            passed += 1
        elif result == "not_applicable":
            continue
        else:
            pending.append(f"{title}: {result or 'not_run'}")
    if failed:
        return _result("failed", f"Plan {name}: {len(failed)} case(s) failed or blocked", failed + pending, evidence)
    if pending:
        return _result("incomplete", f"Plan {name}: {len(pending)} case(s) not passed", pending, evidence)
    if not passed:
        return _result("incomplete", f"Plan {name}: no case passed in the run", [], evidence)
    return _result("passed", f"Plan {name}: all {passed} case(s) passed", [], evidence)


def eval_plans(ev: Evidence, plan_ids: list[str]) -> dict[str, Any]:
    return combine([eval_plan(ev, pid) for pid in plan_ids], "No plans configured")


def eval_suites(ev: Evidence, suites: list[str], *, all_reported: bool) -> dict[str, Any]:
    latest: dict[str, dict[str, Any]] = {}
    for report in sorted(ev.reports, key=lambda r: r.get("received_at") or ""):
        latest[str(report.get("suite"))] = report
    names = suites or (sorted(latest) if all_reported else [])
    if not names:
        return _result("unknown", "No automated reports for the release commits")
    parts = []
    for suite in names:
        report = latest.get(suite)
        if not report:
            parts.append(
                _result("unknown", f"No report for suite {suite} on the release commits", [f"{suite}: missing"])
            )
            continue
        outcome = report.get("outcome")
        evidence = [{"label": f"Suite {suite}", "ref": report.get("report_id")}]
        if outcome == "passed":
            parts.append(_result("passed", f"Suite {suite} passed", [], evidence))
        elif outcome == "failed":
            parts.append(_result("failed", f"Suite {suite} failed", [f"{suite}: failed"], evidence))
        else:
            parts.append(
                _result("incomplete", f"Suite {suite} ran no tests", [f"{suite}: {outcome or 'unknown'}"], evidence)
            )
    return combine(parts, "No automated reports")


def eval_checks(ev: Evidence, names: list[str]) -> dict[str, Any]:
    from github import store

    if not ev.commits:
        return _result("unknown", "The release candidate has no commits")
    parts = []
    for commit in ev.commits:
        label = f"{commit['repository']}@{commit['commit_sha'][:12]}"
        repo = ev.repo(commit["repository"])
        if not repo:
            parts.append(
                _result("unknown", f"{commit['repository']} is not tracked", [f"{label}: repository not tracked"])
            )
            continue
        checks = store.query_prefix(ev.account_id, int(repo["repo_id"]), f"CHECK#{commit['commit_sha']}#", cap=200)
        latest: dict[str, dict[str, Any]] = {}
        for check in sorted(
            checks, key=lambda ch: (ch.get("completed_at") or ch.get("started_at") or "", int(ch.get("check_id") or 0))
        ):
            latest[str(check.get("name"))] = check
        if not latest:
            parts.append(_result("unknown", f"No check runs reported for {label}", [f"{label}: no checks"]))
            continue
        ok_conclusions = {"success"} if names else {"success", "neutral", "skipped"}
        wanted = names or sorted(latest)
        failed, pending, missing = [], [], []
        for name in wanted:
            check = latest.get(name)
            if not check:
                missing.append(f"{label}: check {name} not reported")
            elif check.get("status") != "completed":
                pending.append(f"{label}: {name} {check.get('status')}")
            elif check.get("conclusion") not in ok_conclusions:
                failed.append(f"{label}: {name} {check.get('conclusion')}")
        evidence = [{"label": f"Checks on {label}", "ref": commit["commit_sha"]}]
        if failed:
            parts.append(
                _result(
                    "failed", f"{len(failed)} check(s) not successful on {label}", failed + pending + missing, evidence
                )
            )
        elif missing:
            parts.append(_result("unknown", f"Required checks missing on {label}", missing + pending, evidence))
        elif pending:
            parts.append(_result("incomplete", f"Checks still running on {label}", pending, evidence))
        else:
            parts.append(_result("passed", f"All {len(wanted)} check(s) succeeded on {label}", [], evidence))
    return combine(parts, "No commits")


def eval_review(ev: Evidence, min_approvals: int) -> dict[str, Any]:
    from github import store
    from shared.platform_keys import num

    if not ev.commits:
        return _result("unknown", "The release candidate has no commits")
    parts = []
    for commit in ev.commits:
        label = f"{commit['repository']}@{commit['commit_sha'][:12]}"
        if not commit.get("pull_number"):
            parts.append(_result("unknown", f"No pull request recorded for {label}", [f"{label}: no pull_number"]))
            continue
        repo = ev.repo(commit["repository"])
        if not repo:
            parts.append(
                _result("unknown", f"{commit['repository']} is not tracked", [f"{label}: repository not tracked"])
            )
            continue
        rid = int(repo["repo_id"])
        pr = store.get_entity(ev.account_id, rid, f"PR#{num(int(commit['pull_number']))}")
        ref = f"{commit['repository']}#{commit['pull_number']}"
        if not pr:
            parts.append(_result("unknown", f"Pull request {ref} has not been synced", [f"{ref}: not synced"]))
            continue
        evidence = [{"label": f"Pull request {ref}", "ref": ref, "url": pr.get("html_url")}]
        if not pr.get("merged") and pr.get("head_sha") != commit["commit_sha"]:
            parts.append(
                _result(
                    "incomplete",
                    f"{ref} was reviewed at a different head commit",
                    [f"{ref}: head is not the release commit"],
                    evidence,
                )
            )
            continue
        review = store.review_state(ev.account_id, rid, pr)
        if review["changes_requested"]:
            parts.append(
                _result(
                    "failed",
                    f"Changes requested on {ref}",
                    [f"{ref}: {review['changes_requested']} change request(s)"],
                    evidence,
                )
            )
        elif review["approvals"] < min_approvals:
            parts.append(
                _result(
                    "incomplete",
                    f"{ref} has {review['approvals']} of {min_approvals} approval(s)",
                    [f"{ref}: needs approvals"],
                    evidence,
                )
            )
        else:
            parts.append(_result("passed", f"{ref} approved ({review['approvals']})", [], evidence))
    return combine(parts, "No commits")


def eval_defects(ev: Evidence, config: dict[str, Any]) -> dict[str, Any]:
    open_defects = [d for d in c.load_all(ev.pk, DEFECT) if d.get("status") in c.DEFECT_OPEN_STATUSES]
    details = []
    summary = []
    for severity, key, default in SEVERITY_LIMITS:
        limit = config.get(key, default)
        hits = [d for d in open_defects if d.get("severity") == severity]
        summary.append(f"{len(hits)} {severity}")
        if limit is not None and len(hits) > int(limit):
            keys = ", ".join(
                sorted(
                    (str(d.get("key")) for d in hits),
                    key=lambda k: int(k.split("-")[-1]) if k.split("-")[-1].isdigit() else 0,
                )
            )
            details.append(f"{len(hits)} open {severity} defect(s) exceed the limit of {int(limit)}: {keys}"[:500])
    text = "Open defects: " + ", ".join(summary)
    return _result("failed" if details else "passed", text, details)


def eval_regression(ev: Evidence, config: dict[str, Any]) -> dict[str, Any]:
    rec_id = config.get("recommendation_id")
    if rec_id:
        rec = c.get_item(ev.pk, f"{RREC}{rec_id}")
        if not rec:
            return _result("incomplete", "Configured regression recommendation not found")
    else:
        candidates = [
            r
            for r in c.load_all(ev.pk, RREC, maximum=500, forward=False)
            if r.get("status") == "approved" and ev.commit_match(r.get("commit_sha"), r.get("repository"))
        ]
        if not candidates:
            return _result("incomplete", "No approved regression recommendation for the release commits")
        rec = max(candidates, key=lambda r: r.get("created_at") or "")
    evidence = [{"label": "Regression recommendation", "ref": rec.get("recommendation_id")}]
    if rec.get("status") != "approved":
        return _result("incomplete", f"Regression recommendation is {rec.get('status')}, not approved", [], evidence)
    if rec.get("coverage_complete") is False:
        return _result(
            "incomplete",
            "Regression coverage is incomplete: changed-file data was missing or partial",
            [str(x) for x in (rec.get("explanation") or [])][:10],
            evidence,
        )
    if not rec.get("plan_id"):
        return _result("incomplete", "The regression recommendation has no plan", [], evidence)
    result = eval_plan(ev, rec["plan_id"])
    result["evidence"] = evidence + result["evidence"]
    return result


def eval_typed(ev: Evidence, config: dict[str, Any], kind: str) -> dict[str, Any]:
    plan_ids = list(config.get("plan_ids") or [])
    suites = list(config.get("suites") or [])
    if not plan_ids and not suites:
        return _result("incomplete", f"No {kind} plans or suites configured")
    parts = []
    if plan_ids:
        parts.append(eval_plans(ev, plan_ids))
    if suites:
        parts.append(eval_suites(ev, suites, all_reported=False))
    return combine(parts, f"No {kind} evidence")


def evaluate_gate(ev: Evidence, gate: dict[str, Any]) -> dict[str, Any]:
    kind = gate["type"]
    config = plain(gate.get("config") or {})
    if kind == "manual_plans":
        out = eval_plans(ev, list(config.get("plan_ids") or []))
    elif kind == "automated_suites":
        out = eval_suites(ev, list(config.get("suites") or []), all_reported=True)
    elif kind == "github_checks":
        out = eval_checks(ev, list(config.get("check_names") or []))
    elif kind == "code_review":
        out = eval_review(ev, int(config.get("min_approvals", 1)))
    elif kind == "defect_threshold":
        out = eval_defects(ev, config)
    elif kind == "regression":
        out = eval_regression(ev, config)
    elif kind in ("security", "performance"):
        out = eval_typed(ev, config, kind)
    else:
        out = _result("incomplete", "Awaiting owner approval of this assessment")
    return {
        "gate_id": gate["gate_id"],
        "type": kind,
        "label": gate.get("label") or kind,
        "required": bool(gate.get("required", True)),
        **out,
    }


def readiness_status(results: list[dict[str, Any]]) -> str:
    required = [r for r in results if r["required"]]
    if any(r["result"] == "failed" for r in required):
        return "blocked"
    if all(r["result"] in ("passed", "not_applicable") for r in required if r["type"] != "owner_approval"):
        return "ready_for_approval"
    return "in_progress"


def assess_release(account_id: str, project_id: str, rc_id: str, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    rc = _get_rc(pk, rc_id, consistent=True)
    ev = Evidence(account_id, pk, rc)
    results = [evaluate_gate(ev, g) for g in plain(rc.get("gates") or [])]
    status = readiness_status(results) if results else "in_progress"
    assessment_id = c.new_id("assessment")
    ts = now_iso()
    item = {
        "pk": pk,
        "sk": f"{ASSESS}{rc_id}#{assessment_id}",
        "account_id": account_id,
        "project_id": project_id,
        "assessment_id": assessment_id,
        "rc_id": rc_id,
        "status": status,
        "results": [{k: v for k, v in r.items()} for r in results],
        "assessed_at": ts,
        "assessed_by": actor[:200],
        "commits": ev.commits,
    }
    item["results"] = [
        {**r, "evidence": [{k: v for k, v in e.items() if v is not None} for e in r["evidence"]]} for r in results
    ]
    db.platform_table().put_item(Item=item)
    c.versioned_update(
        pk,
        rc["sk"],
        current_version=int(rc.get("version", 1)),
        sets={"status": status, "latest_assessment_id": assessment_id, "updated_at": ts},
        label="release candidate",
    )
    record_activity(
        account_id,
        type="qa.readiness_assessed",
        title=f"Release {rc.get('name')} assessed: {status.replace('_', ' ')}",
        severity={"blocked": "warning", "ready_for_approval": "success"}.get(status, "info"),
        project_ids=[project_id],
        actor=actor,
        details={"rc_id": rc_id, "assessment_id": assessment_id, "status": status},
    )
    return public_assessment(item)


def decide_release(account_id: str, project_id: str, rc_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    payload = c.body_object(payload)
    issues = c.Issues()
    for key in payload:
        if key not in ("decision", "notes"):
            issues.add(key, "unknown field")
    decision = c.choice(payload, "decision", ("approve", "reject"), issues, required=True)
    notes = c.text(payload, "notes", 2000, issues, multiline=True)
    issues.raise_if_any()
    rc = _get_rc(pk, rc_id, consistent=True)
    assessment_id = rc.get("latest_assessment_id")
    assessment = c.get_item(pk, f"{ASSESS}{rc_id}#{assessment_id}", consistent=True) if assessment_id else None
    if decision == "approve":
        if (
            not assessment
            or assessment.get("status") != "ready_for_approval"
            or rc.get("status") != "ready_for_approval"
        ):
            raise conflict(
                "The release can only be approved when its latest assessment is ready for approval.", "not_ready"
            )
        if plain(assessment.get("commits") or []) != plain(rc.get("commits") or []):
            raise conflict("The release commits changed since the assessment. Assess again.", "not_ready")
    approval_id = c.new_id("approval")
    ts = now_iso()
    outcome = "approved" if decision == "approve" else "rejected"
    item = {
        "pk": pk,
        "sk": f"{APPROVAL}{rc_id}#{approval_id}",
        "account_id": account_id,
        "project_id": project_id,
        "approval_id": approval_id,
        "rc_id": rc_id,
        "assessment_id": assessment_id or "none",
        "decision": outcome,
        "actor": actor[:200],
        "at": ts,
    }
    if notes:
        item["notes"] = notes
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    c.versioned_update(
        pk,
        rc["sk"],
        current_version=int(rc.get("version", 1)),
        sets={"status": outcome, "updated_at": ts},
        label="release candidate",
    )
    record_audit(
        account_id,
        actor,
        f"qa.release_{outcome}",
        "release",
        rc_id,
        {"assessment_id": assessment_id, "project_id": project_id},
    )
    record_activity(
        account_id,
        type="qa.release_approved",
        title=f"Release {rc.get('name')} {outcome}",
        severity="success" if outcome == "approved" else "warning",
        project_ids=[project_id],
        actor=actor,
        details={"rc_id": rc_id, "assessment_id": assessment_id, "decision": outcome},
    )
    return public_approval(item)


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_releases(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_route(ctx):
    ctx.require_active()
    return ok(create_release(ctx.account_id, ctx.path("projectId"), ctx.json_body(65536), ctx.actor), status=201)


def get_route(ctx):
    return ok(release_detail(ctx.account_id, ctx.path("projectId"), ctx.path("rcId")))


def patch_route(ctx):
    ctx.require_active()
    return ok(update_release(ctx.account_id, ctx.path("projectId"), ctx.path("rcId"), ctx.json_body(65536), ctx.actor))


def assess_route(ctx):
    ctx.require_active()
    return ok(assess_release(ctx.account_id, ctx.path("projectId"), ctx.path("rcId"), ctx.actor))


def assessments_route(ctx):
    return ok({"items": list_assessments(ctx.account_id, ctx.path("projectId"), ctx.path("rcId"))})


def decision_route(ctx):
    ctx.require_active()
    return ok(decide_release(ctx.account_id, ctx.path("projectId"), ctx.path("rcId"), ctx.json_body(), ctx.actor))


ROUTES = {
    "GET /v1/qa/projects/{projectId}/releases": list_route,
    "POST /v1/qa/projects/{projectId}/releases": create_route,
    "GET /v1/qa/projects/{projectId}/releases/{rcId}": get_route,
    "PATCH /v1/qa/projects/{projectId}/releases/{rcId}": patch_route,
    "POST /v1/qa/projects/{projectId}/releases/{rcId}/assess": assess_route,
    "GET /v1/qa/projects/{projectId}/releases/{rcId}/assessments": assessments_route,
    "POST /v1/qa/projects/{projectId}/releases/{rcId}/decision": decision_route,
}
