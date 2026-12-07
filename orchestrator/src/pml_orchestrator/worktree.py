"""Git worktree management for explicitly configured local repositories.

Only non-destructive git commands are used (argv lists, never a shell): ``rev-parse``, ``remote get-url``,
``fetch``, ``worktree list``, ``worktree add``, ``status``, ``rev-list``, ``log`` and ``worktree remove``
(never ``--force``). Nothing here resets, cleans, force-checks-out, deletes branches or pushes.
Worktrees the Orchestrator did not create are recorded as ``owner`` worktrees and never touched.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

from pml_orchestrator.config import Config, RepositoryConfig, is_within, is_within_real
from pml_orchestrator.redact import redact_text
from pml_orchestrator.safety import BRANCH_RE, SafetyError
from pml_orchestrator.state import StateStore

STALE_AFTER_SECONDS = 7 * 86400
_SSH_URL = re.compile(r"^(?:[A-Za-z0-9._-]+@)?([A-Za-z0-9.-]+):(?!//)(.+)$")


class GitError(Exception):
    pass


class BranchInUse(SafetyError):
    pass


def _git_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/"),
        "LANG": "C",
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
    }
    if "SSH_AUTH_SOCK" in os.environ:  # lets ``git fetch`` use the owner's ssh agent; never given to agents
        env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
    return env


def git(args: list[str], cwd: str, *, timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            ["git", *args], cwd=cwd, env=_git_env(), capture_output=True, text=True, timeout=timeout, shell=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"git {args[0]} failed: {type(exc).__name__}") from None
    if check and proc.returncode != 0:
        raise GitError(f"git {args[0]} failed: {redact_text(proc.stderr.strip())[:300]}")
    return proc


def normalize_remote(url: str) -> str:
    u = url.strip().rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    return u.lower()


def remote_repository_name(url: str) -> str | None:
    """``owner/repo`` from an https/ssh/scp-style remote URL."""
    u = normalize_remote(url)
    if "://" in u:
        rest = u.split("://", 1)[1]
        path = rest.split("/", 1)[1] if "/" in rest else ""
    else:
        m = _SSH_URL.match(u)
        path = m.group(2) if m else u
    parts = [p for p in path.split("/") if p]
    return "/".join(parts[-2:]) if len(parts) >= 2 else None


def worktree_id(repository_ref: str, path: str) -> str:
    digest = hashlib.sha256(f"{repository_ref}\0{path}".encode()).digest()
    return "wtr_" + base64.b32encode(digest).decode().lower()[:26]


@dataclass
class WorktreePlan:
    repository_ref: str
    repo_path: str
    worktree_path: str
    branch: str | None
    base_branch: str
    start_point: str
    create_branch: bool
    fetch: bool
    remote_name: str
    steps: list[list[str]] = field(default_factory=list)

    def describe(self) -> dict[str, Any]:
        return {
            "repository_ref": self.repository_ref,
            "repository_path": self.repo_path,
            "worktree_path": self.worktree_path,
            "branch": self.branch,
            "base_branch": self.base_branch,
            "start_point": self.start_point,
            "create_branch": self.create_branch,
            "git_commands": [" ".join(["git", "-C", self.repo_path, *s]) for s in self.steps],
        }


@dataclass
class CleanupResult:
    removed: bool
    actions: list[str]
    refused: str | None = None


def parse_worktree_list(output: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in output.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
            current = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            current = {"path": value}
        elif key == "HEAD":
            current["head"] = value
        elif key == "branch":
            current["branch"] = value.removeprefix("refs/heads/")
        elif key in ("detached", "bare", "locked", "prunable"):
            current[key] = True
    if current:
        entries.append(current)
    return entries


class WorktreeManager:
    def __init__(self, config: Config, state: StateStore) -> None:
        self.config = config
        self.state = state

    # ------------------------------------------------------------------ validation

    def repository(self, ref: str | None) -> RepositoryConfig:
        """The local repository entry a job names.

        ``ref`` is the entry's name; the website, which does not know local names, may instead send the
        ``owner/repo`` full name, which then resolves to the single entry whose ``repository`` setting matches.
        """
        repo = self.config.repositories.get(ref or "")
        if repo is None and ref and "/" in ref:
            matches = [r for r in self.config.repositories.values() if (r.repository or "").lower() == ref.lower()]
            repo = matches[0] if len(matches) == 1 else None
        if repo is None:
            raise SafetyError("working_directory_ref does not name a repository in the local configuration")
        return repo

    def validate_repository(self, ref: str | None, repository: str | None = None) -> RepositoryConfig:
        repo = self.repository(ref)
        if not os.path.isdir(repo.path):
            raise SafetyError(f"repository '{repo.ref}' path does not exist")
        if not is_within_real(repo.path, self.config.allowed_roots):
            raise SafetyError(f"repository '{repo.ref}' resolves outside the allowed roots")
        top = git(["rev-parse", "--show-toplevel"], repo.path, check=False)
        if top.returncode != 0 or os.path.realpath(top.stdout.strip()) != os.path.realpath(repo.path):
            raise SafetyError(f"repository '{repo.ref}' is not the top level of a git checkout")
        remote = git(["remote", "get-url", repo.remote_name], repo.path, check=False)
        url = remote.stdout.strip()
        if remote.returncode != 0 or not url:
            raise SafetyError(f"repository '{repo.ref}' has no remote '{repo.remote_name}'")
        if normalize_remote(url) not in {normalize_remote(a) for a in repo.allowed_remotes}:
            raise SafetyError(f"repository '{repo.ref}' remote is not in allowed_remotes")
        if repository is not None:
            expected = (repo.repository or remote_repository_name(url) or "").lower()
            if not expected or expected != repository.lower():
                raise SafetyError(f"job repository does not match local repository '{repo.ref}'")
        return repo

    def worktree_entries(self, repo: RepositoryConfig) -> list[dict[str, Any]]:
        out = git(["worktree", "list", "--porcelain"], repo.path)
        return parse_worktree_list(out.stdout)

    def branch_checked_out(self, repo: RepositoryConfig, branch: str) -> bool:
        return any(e.get("branch") == branch for e in self.worktree_entries(repo))

    def _ref_exists(self, repo: RepositoryConfig, ref: str) -> bool:
        return git(["rev-parse", "--verify", "--quiet", ref + "^{commit}"], repo.path, check=False).returncode == 0

    def check_branch(self, branch: str, repo: RepositoryConfig) -> None:
        if not BRANCH_RE.match(branch):
            raise SafetyError("invalid target branch name")
        if git(["check-ref-format", "--branch", branch], repo.path, check=False).returncode != 0:
            raise SafetyError("invalid target branch name")
        if branch in repo.base_branches:
            raise SafetyError("jobs never work directly on a base branch; use a task branch")

    # ------------------------------------------------------------------ planning / creation

    def plan(self, job: dict[str, Any]) -> WorktreePlan:
        repo = self.validate_repository(job.get("working_directory_ref"), job.get("repository"))
        base = job.get("base_branch") or repo.base_branches[0]
        if base not in repo.base_branches:
            raise SafetyError("base branch is not allowed for this repository")
        branch = job.get("target_branch") or None
        if branch is not None:
            self.check_branch(branch, repo)
            if self.state.branch_in_use(repo.ref, branch, exclude_job=job.get("job_id")):
                raise BranchInUse("another active job on this host is using the target branch")
            if self.branch_checked_out(repo, branch):
                raise BranchInUse("the target branch is already checked out in another worktree")
        name = f"{job['job_id']}-{int(job.get('attempt', 1))}"
        path = os.path.join(repo.worktree_root, name)
        if not is_within(path, [repo.worktree_root]) or not is_within(path, self.config.allowed_roots):
            raise SafetyError("worktree path escapes the worktree root")
        if os.path.exists(path):
            raise SafetyError("a worktree for this job attempt already exists")
        remote_ref = f"{repo.remote_name}/{base}"
        start = remote_ref if (repo.fetch or self._ref_exists(repo, f"refs/remotes/{remote_ref}")) else base
        create_branch = branch is not None and not self._ref_exists(repo, f"refs/heads/{branch}")
        steps: list[list[str]] = []
        if repo.fetch:
            steps.append(["fetch", "--no-tags", repo.remote_name, base])
        if branch is None:
            steps.append(["worktree", "add", "--detach", path, start])
        elif create_branch:
            steps.append(["worktree", "add", "-b", branch, path, start])
        else:
            steps.append(["worktree", "add", path, branch])
        return WorktreePlan(
            repository_ref=repo.ref,
            repo_path=repo.path,
            worktree_path=path,
            branch=branch,
            base_branch=base,
            start_point=start,
            create_branch=create_branch,
            fetch=repo.fetch,
            remote_name=repo.remote_name,
            steps=steps,
        )

    def create(self, plan: WorktreePlan, job_id: str) -> str:
        repo = self.repository(plan.repository_ref)
        os.makedirs(repo.worktree_root, mode=0o700, exist_ok=True)
        if not is_within_real(repo.worktree_root, self.config.allowed_roots):
            raise SafetyError("worktree root resolves outside the allowed roots")
        for step in plan.steps:
            git(step, repo.path, timeout=300)
        if not os.path.isdir(plan.worktree_path):
            raise GitError("worktree was not created")
        self.state.record_worktree(plan.worktree_path, repo.ref, plan.branch, job_id, "orchestrator")
        return plan.worktree_path

    # ------------------------------------------------------------------ inspection

    def status(self, path: str) -> dict[str, Any]:
        if not os.path.isdir(path):
            return {"exists": False, "head_sha": None, "branch": None, "dirty": False, "uncommitted_files": 0}
        head = git(["rev-parse", "HEAD"], path, check=False).stdout.strip() or None
        branch = git(["symbolic-ref", "--quiet", "--short", "HEAD"], path, check=False).stdout.strip() or None
        porcelain = git(["status", "--porcelain=v1", "--untracked-files=all"], path).stdout
        count = sum(1 for line in porcelain.splitlines() if line.strip())
        return {"exists": True, "head_sha": head, "branch": branch, "dirty": count > 0, "uncommitted_files": count}

    def commits_since(self, path: str, base_ref: str, limit: int = 50) -> list[dict[str, str]]:
        out = git(["log", f"--max-count={limit}", "--format=%H%x1f%s", f"{base_ref}..HEAD"], path, check=False)
        commits = []
        for line in out.stdout.splitlines():
            sha, _, subject = line.partition("\x1f")
            if re.fullmatch(r"[0-9a-f]{40,64}", sha):
                commits.append({"sha": sha, "message": redact_text(subject)[:200]})
        return commits

    def unmerged_count(self, repo: RepositoryConfig, branch: str, base: str) -> int:
        remote_ref = f"refs/remotes/{repo.remote_name}/{base}"
        base_ref = remote_ref if self._ref_exists(repo, remote_ref) else f"refs/heads/{base}"
        out = git(["rev-list", "--count", f"{base_ref}..refs/heads/{branch}"], repo.path, check=False)
        try:
            return int(out.stdout.strip())
        except ValueError:
            return -1  # unknown → treated as unmerged

    def reports(self) -> list[dict[str, Any]]:
        """WorktreeReport list (no filesystem paths are sent)."""
        owned = {w["path"]: w for w in self.state.list_worktrees()}
        active = {r.worktree for r in self.state.list_jobs(("claimed", "preparing", "running", "finishing"))}
        now = time.time()
        reports: list[dict[str, Any]] = []
        for repo in self.config.repositories.values():
            try:
                entries = self.worktree_entries(repo)
            except GitError:
                continue
            for entry in entries[:200]:
                path = entry["path"]
                rec = owned.get(path)
                owner = "orchestrator" if rec and rec["owner"] == "orchestrator" else "owner"
                try:
                    st = self.status(path)
                except GitError:
                    st = {"exists": False, "head_sha": None, "dirty": False}
                stale = bool(entry.get("prunable")) or not st["exists"]
                if rec and owner == "orchestrator" and path not in active:
                    stale = stale or (now - rec["created_at"]) > STALE_AFTER_SECONDS
                reports.append(
                    {
                        "worktree_id": worktree_id(repo.ref, path),
                        "repository_ref": repo.ref,
                        "branch": entry.get("branch"),
                        "head_sha": st.get("head_sha") or entry.get("head"),
                        "dirty": bool(st.get("dirty")),
                        "stale": stale,
                        "job_id": rec["job_id"] if rec else None,
                        "owner": owner,
                    }
                )
        return reports

    # ------------------------------------------------------------------ cleanup

    def cleanup(self, path: str, *, confirm_unmerged: bool = False, dry_run: bool = False) -> CleanupResult:
        rec = self.state.worktree(path)
        if rec is None or rec["owner"] != "orchestrator" or rec["removed_at"] is not None:
            return CleanupResult(False, [], "not a worktree created by the Orchestrator; it is never touched")
        repo = self.config.repositories.get(rec["repository_ref"])
        if repo is None:
            return CleanupResult(False, [], "repository is no longer configured")
        if path in {r.worktree for r in self.state.list_jobs(("claimed", "preparing", "running", "finishing"))}:
            return CleanupResult(False, [], "worktree is in use by an active job")
        if not os.path.isdir(path):
            return CleanupResult(False, [], "worktree directory is missing; inspect it manually (git worktree prune)")
        st = self.status(path)
        if st["dirty"]:
            return CleanupResult(
                False, [], f"worktree has {st['uncommitted_files']} uncommitted file(s); never discarded"
            )
        branch = rec["branch"]
        if branch:
            unmerged = self.unmerged_count(repo, branch, repo.base_branches[0])
            if unmerged != 0 and not confirm_unmerged:
                return CleanupResult(
                    False,
                    [],
                    "branch has commits not merged into the base branch; pass --confirm-unmerged to remove the "
                    "worktree (the branch and its commits are always kept)",
                )
        cmd = ["worktree", "remove", path]
        actions = [" ".join(["git", "-C", repo.path, *cmd])]
        if dry_run:
            return CleanupResult(False, actions)
        git(cmd, repo.path)
        self.state.mark_worktree_removed(path)
        return CleanupResult(True, actions)
