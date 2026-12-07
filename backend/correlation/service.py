"""Agent ↔ GitHub correlation, warnings and the development dashboard.

Correlation only uses explicit identifiers an agent reported (``git.repository``,
``git.branch``, ``git.commit_sha``, ``git.pull_request``, ``git.issue``) and
exact matches in synchronised GitHub data. Agent *names* are never used to
guess a relationship. Every link states how it was established:

* ``explicit`` – the agent reported the identifier and it exists on GitHub;
* ``derived`` – found through another explicit identifier (e.g. the open pull
  request whose head branch is the reported branch);
* ``not_found`` – reported, but not (yet) present in synchronised data;
* ``not_connected`` – the repository is not connected/tracked;
* ``not_reported`` – the agent did not report enough to decide.

Unknown is always shown as unknown: missing check data is ``unknown``, never
"passing".
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from activity.service import query_activity
from dashboard.queries import load_agents
from github import store
from github.service import _repo_items, public_pr, public_repo
from projects.service import DEFAULT_PROJECT_SETTINGS, INACTIVE_STATUSES, load_projects
from shared.agent_status import ACTIVE_STATUSES, connectivity, effective_status
from shared.platform_keys import num
from shared.timeutil import now, parse_iso

MAX_ENRICHED_PRS = 100
BUILD_WINDOW_DAYS = 30


def _age_hours(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return (now() - parse_iso(value)).total_seconds() / 3600
    except ValueError:
        return None


def _warning(code: str, severity: str, message: str, **context: Any) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        **{k: v for k, v in context.items() if v is not None},
    }


class Workspace:
    """Account-scoped data loaded once per request."""

    def __init__(self, account_id: str, prefs: dict[str, Any]) -> None:
        self.account_id = account_id
        self.prefs = prefs
        self.projects = load_projects(account_id)
        self.repos = [public_repo(r) for r in _repo_items(account_id)]
        self.tracked = [r for r in self.repos if r["tracked"] and r["access"] == "active"]
        self.by_name = {(r["full_name"] or "").lower(): r for r in self.tracked}
        self.by_id = {r["repo_id"]: r for r in self.repos}
        self._prs: dict[str, list[dict[str, Any]]] = {}
        self._enriched = 0

    def agents(self) -> list[dict[str, Any]]:
        return load_agents(self.account_id, self.prefs)

    def prs(self, repo_id: str) -> list[dict[str, Any]]:
        if repo_id not in self._prs:
            items = store.query_prefix(self.account_id, repo_id, "PR#", cap=500)
            out = []
            for item in items:
                enrich = item.get("state") == "open" and self._enriched < MAX_ENRICHED_PRS
                self._enriched += 1 if enrich else 0
                out.append({**public_pr(self.account_id, repo_id, item, enrich=enrich), "repo_id": repo_id})
            self._prs[repo_id] = out
        return self._prs[repo_id]

    def project_settings(self, project: dict[str, Any] | None) -> dict[str, int]:
        base = dict(DEFAULT_PROJECT_SETTINGS)
        base["heartbeat_warning_minutes"] = int(self.prefs.get("heartbeat_warning_minutes", 5))
        base["heartbeat_offline_minutes"] = int(self.prefs.get("heartbeat_offline_minutes", 15))
        if project:
            base.update(project.get("settings") or {})
        return base

    def settings_for_agent(self, agent: dict[str, Any]) -> dict[str, int]:
        """Thresholds for an agent: its reported project's settings, else its first related project's."""
        by_id = {p["project_id"]: p for p in self.projects}
        ids = self.projects_for_agent(agent)
        chosen = agent.get("project_id") if agent.get("project_id") in by_id else (ids[0] if ids else None)
        return self.project_settings(by_id.get(chosen) if chosen else None)

    def projects_for_agent(self, agent: dict[str, Any]) -> list[str]:
        ids = {p["project_id"] for p in self.projects if agent["agent_id"] in p["agent_ids"]}
        if agent.get("project_id") in {p["project_id"] for p in self.projects}:
            ids.add(agent["project_id"])
        repo = self.by_name.get(((agent.get("git") or {}).get("repository") or "").lower())
        if repo:
            ids |= {p["project_id"] for p in self.projects if repo["repo_id"] in p["repository_ids"]}
        return sorted(ids)


# ---------------------------------------------------------------- agent correlation


def correlate_agent(ws: Workspace, agent: dict[str, Any], include_runs: bool = True) -> dict[str, Any]:
    git = agent.get("git") or {}
    status = agent.get("agent_status")
    result: dict[str, Any] = {
        "repository": None,
        "branch": None,
        "commit": None,
        "pull_request": None,
        "issue": None,
        "workflow_runs": [],
        "match": {k: "not_reported" for k in ("repository", "branch", "commit", "pull_request", "issue")},
        "warnings": [],
        "project_ids": ws.projects_for_agent(agent),
    }
    warnings = result["warnings"]
    name = agent.get("agent_name")

    if agent.get("connectivity") == "offline" and status in ACTIVE_STATUSES:
        warnings.append(
            _warning(
                "heartbeat_lost",
                "warning",
                f"{name} reported '{status}' but has stopped sending heartbeats.",
                agent_id=agent["agent_id"],
            )
        )
    if status == "blocked":
        warnings.append(
            _warning(
                "agent_blocked",
                "warning",
                f"{name} reports a blocked assignment"
                + (f": {agent['assignment']}" if agent.get("assignment") else "."),
                agent_id=agent["agent_id"],
            )
        )
    if status == "failed":
        warnings.append(_warning("agent_failed", "error", f"{name} reports a failure.", agent_id=agent["agent_id"]))

    repo_name = (git.get("repository") or "").lower()
    if not repo_name:
        if status in ACTIVE_STATUSES | {"completed"}:
            warnings.append(
                _warning(
                    "insufficient_information",
                    "info",
                    f"{name} did not report a repository, so its work cannot be matched to GitHub.",
                    agent_id=agent["agent_id"],
                )
            )
        return result
    repo = ws.by_name.get(repo_name)
    if not repo:
        result["match"]["repository"] = "not_connected"
        warnings.append(
            _warning(
                "repository_not_connected",
                "info",
                f"{git['repository']} is not a connected repository; GitHub activity cannot be correlated.",
                agent_id=agent["agent_id"],
            )
        )
        return result
    rid = repo["repo_id"]
    result["repository"] = repo
    result["match"]["repository"] = "explicit"

    branch_item = None
    if git.get("branch"):
        branch_item = store.get_entity(ws.account_id, rid, f"BRANCH#{git['branch']}")
        if branch_item and not branch_item.get("deleted"):
            result["branch"] = {
                k: branch_item.get(k)
                for k in ("name", "head_sha", "last_commit_at", "last_commit_message", "protected")
            }
            result["match"]["branch"] = "explicit"
        else:
            result["match"]["branch"] = "not_found"
            branch_item = None

    if git.get("commit_sha"):
        sha = git["commit_sha"]
        commit = store.get_entity(ws.account_id, rid, f"COMMIT#{sha}") if len(sha) == 40 else None
        if commit is None and len(sha) < 40:
            commit = next((c for c in store.query_prefix(ws.account_id, rid, f"COMMIT#{sha}", cap=2)), None)
        if commit:
            result["commit"] = {
                k: commit.get(k)
                for k in ("sha", "message", "author_login", "author_name", "committed_at", "html_url", "branch")
            }
            result["match"]["commit"] = "explicit"
        else:
            result["match"]["commit"] = "not_found"

    prs = ws.prs(rid)
    pr = None
    if git.get("pull_request"):
        pr = next((p for p in prs if p["number"] == int(git["pull_request"])), None)
        result["match"]["pull_request"] = "explicit" if pr else "not_found"
    elif git.get("branch"):
        pr = next((p for p in prs if p["head_ref"] == git["branch"] and p["state"] == "open"), None)
        if pr:
            result["match"]["pull_request"] = "derived"
    if pr:
        if pr.get("checks") is None:
            pr = {
                **pr,
                **public_pr(
                    ws.account_id, rid, store.get_entity(ws.account_id, rid, f"PR#{num(pr['number'])}") or {}, True
                ),
            }
        result["pull_request"] = pr

    if git.get("issue"):
        issue = store.get_entity(ws.account_id, rid, f"ISSUE#{num(int(git['issue']))}")
        result["issue"] = (
            {k: issue.get(k) for k in ("number", "title", "state", "html_url", "updated_at")} if issue else None
        )
        result["match"]["issue"] = "explicit" if issue else "not_found"

    if include_runs:
        head = (result["commit"] or {}).get("sha") or git.get("commit_sha")
        runs = store.query_prefix(ws.account_id, rid, "RUN#", cap=100)
        related = [
            r
            for r in runs
            if (head and (r.get("head_sha") or "").startswith(head))
            or (git.get("branch") and r.get("head_branch") == git["branch"])
        ]
        result["workflow_runs"] = [
            {
                k: r.get(k)
                for k in (
                    "run_id",
                    "name",
                    "status",
                    "conclusion",
                    "head_branch",
                    "head_sha",
                    "html_url",
                    "updated_at",
                    "run_number",
                )
            }
            for r in related[:10]
        ]

    # ---- warnings that need GitHub data
    if status == "completed":
        started = (agent.get("execution") or {}).get("started_at")
        if git.get("commit_sha") and result["match"]["commit"] == "not_found":
            warnings.append(
                _warning(
                    "completed_without_push",
                    "warning",
                    f"{name} reports completion, but commit {git['commit_sha'][:7]} "
                    f"has not been pushed to {repo['full_name']}.",
                    agent_id=agent["agent_id"],
                    repo_id=rid,
                )
            )
        elif git.get("branch") and result["match"]["branch"] == "not_found":
            warnings.append(
                _warning(
                    "completed_without_push",
                    "warning",
                    f"{name} reports completion, but branch {git['branch']} does not exist on GitHub.",
                    agent_id=agent["agent_id"],
                    repo_id=rid,
                )
            )
        elif branch_item and started and branch_item.get("last_commit_at") and branch_item["last_commit_at"] < started:
            warnings.append(
                _warning(
                    "completed_without_push",
                    "warning",
                    f"{name} reports completion, but nothing was pushed to {git['branch']} "
                    "since the execution started.",
                    agent_id=agent["agent_id"],
                    repo_id=rid,
                )
            )
        elif not git.get("branch") and not git.get("commit_sha"):
            warnings.append(
                _warning(
                    "insufficient_information",
                    "info",
                    f"{name} reports completion without a branch or commit, so pushed changes cannot be verified.",
                    agent_id=agent["agent_id"],
                    repo_id=rid,
                )
            )
    if pr:
        warnings.extend(pr_warnings(pr, repo, ws.settings_for_agent(agent), agent_id=agent["agent_id"]))
        if status == "completed" and pr["state"] == "open" and (pr.get("checks") or {}).get("state") == "failure":
            warnings.append(
                _warning(
                    "status_inconsistent",
                    "warning",
                    f"{name} reports completion, but PR #{pr['number']} has failing checks.",
                    agent_id=agent["agent_id"],
                    repo_id=rid,
                    pr_number=pr["number"],
                )
            )
        if status in ACTIVE_STATUSES and pr["state"] == "closed":
            warnings.append(
                _warning(
                    "status_inconsistent",
                    "warning",
                    f"{name} reports '{status}', but PR #{pr['number']} is already "
                    f"{'merged' if pr.get('merged') else 'closed'}.",
                    agent_id=agent["agent_id"],
                    repo_id=rid,
                    pr_number=pr["number"],
                )
            )
    return result


def pr_warnings(
    pr: dict[str, Any], repo: dict[str, Any], settings: dict[str, int], **context: Any
) -> list[dict[str, Any]]:
    if pr.get("state") != "open":
        return []
    out = []
    ref = f"{repo['full_name']}#{pr['number']}"
    ctx = {"repo_id": repo["repo_id"], "pr_number": pr["number"], "url": pr.get("html_url"), **context}
    if (pr.get("checks") or {}).get("state") == "failure":
        out.append(_warning("pr_checks_failing", "error", f"PR {ref} has failing checks.", **ctx))
    if pr.get("merge_state") == "conflicts":
        out.append(_warning("pr_merge_conflicts", "warning", f"PR {ref} has merge conflicts.", **ctx))
    review = pr.get("review") or {}
    if not pr.get("draft") and review.get("decision") == "review_required":
        waited = _age_hours(pr.get("updated_at"))
        if waited is not None and waited >= settings.get("review_waiting_hours", 24):
            out.append(
                _warning(
                    "pr_awaiting_review", "info", f"PR {ref} has been waiting for review for {int(waited)}h.", **ctx
                )
            )
        elif waited is not None:
            out.append(_warning("pr_awaiting_review", "debug", f"PR {ref} is awaiting review.", **ctx))
    if review.get("decision") == "changes_requested":
        out.append(_warning("pr_changes_requested", "info", f"PR {ref} has requested changes.", **ctx))
    return out


def branch_warnings(
    ws: Workspace, repo: dict[str, Any], prs: list[dict[str, Any]], active_branches: set[str], settings: dict[str, int]
) -> list[dict[str, Any]]:
    """Branches with an open PR or an active agent whose last commit is older than the threshold."""
    interesting = {p["head_ref"] for p in prs if p["state"] == "open" and p.get("head_ref")} | active_branches
    if not interesting:
        return []
    out = []
    limit_hours = settings.get("branch_inactive_days", 7) * 24
    for name in sorted(interesting)[:50]:
        branch = store.get_entity(ws.account_id, repo["repo_id"], f"BRANCH#{name}")
        if not branch or branch.get("deleted"):
            continue
        age = _age_hours(branch.get("last_commit_at"))
        if age is not None and age >= limit_hours:
            out.append(
                _warning(
                    "branch_inactive",
                    "info",
                    f"Branch {name} in {repo['full_name']} has had no commits for {int(age // 24)} days.",
                    repo_id=repo["repo_id"],
                    branch=name,
                )
            )
    return out


# ---------------------------------------------------------------- builds


def build_status(ws: Workspace, repo_ids: list[str]) -> dict[str, Any]:
    """Latest completed run of each workflow (last 30 days) per repository."""
    cutoff = (now() - timedelta(days=BUILD_WINDOW_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    passing = failing = other = 0
    latest: list[dict[str, Any]] = []
    for rid in repo_ids:
        seen: set[Any] = set()
        for run in store.query_prefix(ws.account_id, rid, "RUN#", cap=200):
            if run.get("status") != "completed" or (run.get("updated_at") or "") < cutoff:
                continue
            key = (run.get("workflow_id"), run.get("head_branch"))
            if key in seen:
                continue
            seen.add(key)
            conclusion = run.get("conclusion")
            if conclusion == "success":
                passing += 1
            elif conclusion in store.FAILED_CONCLUSIONS:
                failing += 1
            else:
                other += 1
            latest.append(
                {
                    "repo_id": rid,
                    "repo_name": ws.by_id.get(rid, {}).get("full_name"),
                    **{
                        k: run.get(k)
                        for k in ("run_id", "name", "conclusion", "head_branch", "html_url", "updated_at", "run_number")
                    },
                }
            )
    latest.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return {"passing": passing, "failing": failing, "other": other, "latest": latest[:20]}


# ---------------------------------------------------------------- dashboards


def _severity_rank(w: dict[str, Any]) -> int:
    return {"error": 0, "warning": 1, "info": 2, "debug": 3}.get(w["severity"], 4)


def platform_dashboard(account_id: str, prefs: dict[str, Any], params: dict[str, str]) -> dict[str, Any]:
    ws = Workspace(account_id, prefs)
    project_id = (params.get("project_id") or "").strip() or None
    repo_filter = (params.get("repo_id") or "").strip() or None
    agent_filter = (params.get("agent_id") or "").strip() or None

    agents = ws.agents()
    project = next((p for p in ws.projects if p["project_id"] == project_id), None) if project_id else None
    repo_ids = [r["repo_id"] for r in ws.tracked]
    if project:
        repo_ids = [r for r in repo_ids if r in project["repository_ids"]]
    if repo_filter:
        repo_ids = [r for r in repo_ids if r == repo_filter]

    correlations = {a["agent_id"]: correlate_agent(ws, a, include_runs=False) for a in agents}
    if project:
        agents = [a for a in agents if project_id in correlations[a["agent_id"]]["project_ids"]]
    if repo_filter:
        agents = [a for a in agents if (correlations[a["agent_id"]]["repository"] or {}).get("repo_id") == repo_filter]
    if agent_filter:
        agents = [a for a in agents if a["agent_id"] == agent_filter]
        repo = (correlations.get(agent_filter, {}).get("repository") or {}).get("repo_id")
        repo_ids = [r for r in repo_ids if r == repo]

    counts = {s: 0 for s in ("online", "working", "idle", "blocked", "offline", "failed", "completed")}
    for a in agents:
        if a["connectivity"] in ("online", "late"):
            counts["online"] += 1
        eff = a["effective_status"]
        if eff in ("working", "assigned", "testing", "reviewing"):
            counts["working"] += 1
        elif eff in counts and eff != "online":
            counts[eff] += 1

    prs = [p for rid in repo_ids for p in ws.prs(rid)]
    open_prs = [p for p in prs if p["state"] == "open"]
    awaiting = [p for p in open_prs if not p["draft"] and (p.get("review") or {}).get("decision") == "review_required"]
    builds = build_status(ws, repo_ids)

    attention: list[dict[str, Any]] = []
    for a in agents:
        attention.extend(correlations[a["agent_id"]]["warnings"])
    settings = ws.project_settings(project)
    active_branches_by_repo: dict[str, set[str]] = {}
    for a in agents:
        c = correlations[a["agent_id"]]
        if c["repository"] and (a.get("git") or {}).get("branch") and a.get("agent_status") in ACTIVE_STATUSES:
            active_branches_by_repo.setdefault(c["repository"]["repo_id"], set()).add(a["git"]["branch"])
    for rid in repo_ids:
        repo = ws.by_id[rid]
        repo_prs = ws.prs(rid)
        for pr in repo_prs:
            if not agent_filter:
                attention.extend(pr_warnings(pr, repo, settings))
        attention.extend(branch_warnings(ws, repo, repo_prs, active_branches_by_repo.get(rid, set()), settings))
    attention = _dedupe([w for w in attention if w["severity"] != "debug"])
    attention.sort(key=_severity_rank)

    activity_params = {"limit": "10"}
    recent, _ = query_activity(
        account_id,
        activity_params,
        10,
        project_id=project_id,
        repo_ids=[repo_filter] if repo_filter else None,
        agent_id=agent_filter,
    )
    active_projects = [p for p in ws.projects if p["status"] not in INACTIVE_STATUSES]
    return {
        "generated_at": now().isoformat(),
        "filters": {"project_id": project_id, "repo_id": repo_filter, "agent_id": agent_filter},
        "totals": {
            "projects": len([p for p in ws.projects if p["status"] != "archived"]),
            "active_projects": len(active_projects),
            "connected_repositories": len(ws.tracked),
            "agents": len(agents),
            "agents_online": counts["online"],
            "agents_working": counts["working"],
            "agents_idle": counts["idle"],
            "agents_blocked": counts["blocked"],
            "agents_offline": counts["offline"],
            "agents_failed": counts["failed"],
            "open_pull_requests": len(open_prs),
            "pull_requests_awaiting_review": len(awaiting),
            "builds_passing": builds["passing"],
            "builds_failing": builds["failing"],
            "builds_other": builds["other"],
        },
        "attention": attention[:50],
        "recent_activity": recent,
        "builds": builds["latest"][:10],
        "options": {
            "projects": [
                {"project_id": p["project_id"], "name": p["name"], "status": p["status"]}
                for p in sorted(ws.projects, key=lambda p: p["name"].lower())
                if p["status"] != "archived"
            ],
            "repositories": [{"repo_id": r["repo_id"], "full_name": r["full_name"]} for r in ws.tracked],
            "agents": [
                {"agent_id": a["agent_id"], "agent_name": a["agent_name"]}
                for a in sorted(ws.agents(), key=lambda a: (a["agent_name"] or "").lower())
            ],
        },
    }


def _dedupe(warnings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One warning per subject. Pull-request and branch warnings are about GitHub objects, so the copy
    raised while correlating an agent and the repository-level copy are the same warning (the agent
    reference is kept)."""
    by_key: dict[tuple, dict[str, Any]] = {}
    for w in warnings:
        about_github = w.get("pr_number") is not None or w["code"] == "branch_inactive"
        agent = None if about_github else w.get("agent_id")
        key = (w["code"], agent, w.get("repo_id"), w.get("pr_number"), w.get("branch"))
        if key not in by_key or (w.get("agent_id") and not by_key[key].get("agent_id")):
            by_key[key] = w
    return list(by_key.values())


def project_overview(account_id: str, prefs: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    """Everything the project detail page needs in one request."""
    ws = Workspace(account_id, prefs)
    settings = ws.project_settings(project)
    repos = [ws.by_id[r] for r in project["repository_ids"] if r in ws.by_id]
    active_repo_ids = [r["repo_id"] for r in repos if r["tracked"] and r["access"] == "active"]
    all_agents = ws.agents()
    for a in all_agents:
        # Project thresholds may differ from the account defaults.
        a["connectivity"] = connectivity(
            a.get("last_seen_at"), settings["heartbeat_warning_minutes"], settings["heartbeat_offline_minutes"]
        )
        a["effective_status"] = effective_status(a.get("agent_status"), a["connectivity"])
    agents, warnings = [], []
    active_branches: dict[str, set[str]] = {}
    for a in all_agents:
        c = correlate_agent(ws, a, include_runs=False)
        if project["project_id"] not in c["project_ids"]:
            continue
        agents.append(
            {
                **a,
                "correlation": {k: c[k] for k in ("match", "pull_request", "repository")},
                "warnings": c["warnings"],
                "explicitly_linked": a["agent_id"] in project["agent_ids"],
            }
        )
        warnings.extend(c["warnings"])
        if c["repository"] and (a.get("git") or {}).get("branch") and a.get("agent_status") in ACTIVE_STATUSES:
            active_branches.setdefault(c["repository"]["repo_id"], set()).add(a["git"]["branch"])
    prs, branches, issues = [], [], []
    for rid in active_repo_ids:
        repo = ws.by_id[rid]
        repo_prs = ws.prs(rid)
        prs.extend({**p, "repo_name": repo["full_name"]} for p in repo_prs)
        for pr in repo_prs:
            warnings.extend(pr_warnings(pr, repo, settings))
        warnings.extend(branch_warnings(ws, repo, repo_prs, active_branches.get(rid, set()), settings))
        for b in store.query_prefix(account_id, rid, "BRANCH#", newest_first=False):
            if not b.get("deleted"):
                branches.append(
                    {
                        "repo_id": rid,
                        "repo_name": repo["full_name"],
                        "is_default": b.get("name") == repo.get("default_branch"),
                        **{
                            k: b.get(k)
                            for k in ("name", "head_sha", "last_commit_at", "last_commit_message", "protected")
                        },
                    }
                )
        for i in store.query_prefix(account_id, rid, "ISSUE#", cap=300):
            issues.append(
                {
                    "repo_id": rid,
                    "repo_name": repo["full_name"],
                    **{
                        k: i.get(k)
                        for k in ("number", "title", "state", "author", "labels", "updated_at", "html_url", "comments")
                    },
                }
            )
    branches.sort(key=lambda b: b.get("last_commit_at") or "", reverse=True)
    prs.sort(key=lambda p: p.get("updated_at") or "", reverse=True)
    issues.sort(key=lambda i: i.get("updated_at") or "", reverse=True)
    builds = build_status(ws, active_repo_ids)
    warnings = _dedupe([w for w in warnings if w["severity"] != "debug"])
    warnings.sort(key=_severity_rank)
    open_prs = [p for p in prs if p["state"] == "open"]
    return {
        "project": project,
        "settings": settings,
        "repositories": repos,
        "agents": agents,
        "branches": branches[:300],
        "pull_requests": prs[:300],
        "issues": issues[:300],
        "builds": builds,
        "warnings": warnings[:100],
        "summary": {
            "repositories": len(repos),
            "agents": len(agents),
            "agents_working": sum(1 for a in agents if a["effective_status"] in ACTIVE_STATUSES),
            "agents_blocked": sum(1 for a in agents if a["effective_status"] == "blocked"),
            "agents_offline": sum(1 for a in agents if a["effective_status"] == "offline"),
            "open_pull_requests": len(open_prs),
            "draft_pull_requests": sum(1 for p in open_prs if p.get("draft")),
            "open_issues": sum(1 for i in issues if i["state"] == "open"),
            "builds_passing": builds["passing"],
            "builds_failing": builds["failing"],
            "warnings": len(warnings),
        },
    }


def agent_detail(account_id: str, prefs: dict[str, Any], agent: dict[str, Any]) -> dict[str, Any]:
    ws = Workspace(account_id, prefs)
    correlation = correlate_agent(ws, agent)
    correlation["warnings"] = _dedupe([w for w in correlation["warnings"] if w["severity"] != "debug"])
    activity, _ = (
        query_activity(
            account_id, {}, 20, repo_ids=[correlation["repository"]["repo_id"]] if correlation["repository"] else None
        )
        if correlation["repository"]
        else ([], None)
    )
    related = [e for e in activity if e["category"] == "github"][:15]
    return {
        "correlation": correlation,
        "related_github_activity": related,
        "projects": [
            {"project_id": p["project_id"], "name": p["name"], "status": p["status"]}
            for p in ws.projects
            if p["project_id"] in correlation["project_ids"]
        ],
    }
