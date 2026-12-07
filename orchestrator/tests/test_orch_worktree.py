from __future__ import annotations

import os

import pytest

from fake_api import make_job
from pml_orchestrator.safety import SafetyError
from pml_orchestrator.worktree import BranchInUse, WorktreeManager, normalize_remote, remote_repository_name
from pmlo_helpers import run_git


@pytest.fixture
def wm(make_config, git_repo, state):
    return WorktreeManager(make_config(repo=git_repo), state)


def test_remote_parsing():
    assert remote_repository_name("git@github.com:Acme/App.git") == "acme/app"
    assert remote_repository_name("https://github.com/acme/app/") == "acme/app"
    assert remote_repository_name("ssh://git@github.com/acme/app.git") == "acme/app"
    assert normalize_remote("https://github.com/acme/app.git") == normalize_remote("https://github.com/acme/app")


def test_dry_run_plan_changes_nothing(wm, git_repo):
    job = make_job()
    plan = wm.plan(job)
    assert not os.path.exists(plan.worktree_path)
    assert plan.worktree_path.startswith(git_repo["worktree_root"] + "/")
    assert plan.create_branch and plan.start_point == "origin/main"
    desc = plan.describe()
    assert any("worktree add -b" in c for c in desc["git_commands"])
    assert run_git("branch", "--list", job["target_branch"], cwd=git_repo["path"]) == ""


def test_create_isolated_worktree_and_status(wm, state):
    job = make_job()
    state.insert_job({**job, "attempt": 1, "lease_id": "l", "fence": 1})
    plan = wm.plan({**job, "attempt": 1})
    path = wm.create(plan, job["job_id"])
    st = wm.status(path)
    assert st["branch"] == job["target_branch"] and not st["dirty"] and st["head_sha"]
    with open(os.path.join(path, "new.txt"), "w") as fh:
        fh.write("x")
    st = wm.status(path)
    assert st["dirty"] and st["uncommitted_files"] == 1
    assert state.worktree(path)["owner"] == "orchestrator"


def test_same_branch_twice_refused(wm, state):
    first = make_job(target_branch="feature/x")
    state.insert_job({**first, "attempt": 1, "lease_id": "l", "fence": 1})
    state.update_job(first["job_id"], 1, status="running")
    second = make_job(target_branch="feature/x")
    with pytest.raises(BranchInUse):
        wm.plan(second)
    state.update_job(first["job_id"], 1, status="reported")
    wm.create(wm.plan(first), first["job_id"])  # checked out in a worktree now
    with pytest.raises(BranchInUse):
        wm.plan(second)


def test_branch_checked_out_by_owner_refused(wm, git_repo):
    run_git("branch", "owner-branch", cwd=git_repo["path"])
    run_git("worktree", "add", "-q", git_repo["root"] + "/owner-wt", "owner-branch", cwd=git_repo["path"])
    with pytest.raises(BranchInUse):
        wm.plan(make_job(target_branch="owner-branch"))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"target_branch": "main"}, "base branch"),
        ({"target_branch": "-x"}, "branch"),
        ({"target_branch": "a..b"}, "branch"),
        ({"base_branch": "release"}, "base branch"),
        ({"working_directory_ref": "../etc"}, "working_directory_ref"),
        ({"repository": "evil/app"}, "does not match"),
    ],
)
def test_plan_refusals(wm, overrides, message):
    with pytest.raises(SafetyError, match=message):
        wm.plan(make_job(**overrides))


def test_remote_not_allowed(make_config, git_repo, state, tmp_path):
    cfg = make_config(repo=git_repo)
    cfg.repositories["app"].allowed_remotes = ["https://github.com/acme/other.git"]
    with pytest.raises(SafetyError, match="allowed_remotes"):
        WorktreeManager(cfg, state).plan(make_job())


def test_cleanup_rules(wm, git_repo, state):
    job = make_job()
    path = wm.create(wm.plan(job), job["job_id"])
    # dirty → refused, nothing removed
    with open(os.path.join(path, "wip.txt"), "w") as fh:
        fh.write("wip")
    res = wm.cleanup(path)
    assert not res.removed and "uncommitted" in res.refused and os.path.exists(path)
    os.unlink(os.path.join(path, "wip.txt"))
    # unmerged commits → refused unless confirmed; branch is always kept
    with open(os.path.join(path, "feature.txt"), "w") as fh:
        fh.write("feature")
    run_git("add", "feature.txt", cwd=path)
    run_git("commit", "-q", "-m", "feature", cwd=path)
    res = wm.cleanup(path)
    assert not res.removed and "not merged" in res.refused
    dry = wm.cleanup(path, confirm_unmerged=True, dry_run=True)
    assert (
        not dry.removed
        and dry.actions == [f"git -C {git_repo['path']} worktree remove {path}"]
        and os.path.exists(path)
    )
    res = wm.cleanup(path, confirm_unmerged=True)
    assert res.removed and not os.path.exists(path)
    assert run_git("branch", "--list", job["target_branch"], cwd=git_repo["path"])  # branch kept
    assert "--force" not in " ".join(res.actions)


def test_cleanup_never_touches_owner_worktrees(wm, git_repo):
    owner = git_repo["root"] + "/owner-wt"
    run_git("worktree", "add", "-q", "-b", "mine", owner, cwd=git_repo["path"])
    res = wm.cleanup(owner)
    assert not res.removed and "never touched" in res.refused and os.path.exists(owner)
    reports = wm.reports()
    owners = {r["owner"] for r in reports}
    assert owners == {"owner"}
    assert all(r["worktree_id"].startswith("wtr_") and len(r["worktree_id"]) == 30 for r in reports)
    assert all("path" not in r for r in reports)


def test_repository_resolved_by_full_name(wm):
    """The website sends ``working_directory_ref = owner/repo``; it resolves to the entry with that repository."""
    assert wm.repository("app").ref == "app"
    assert wm.repository("acme/app").ref == "app"
    assert wm.repository("ACME/App").ref == "app"
    with pytest.raises(SafetyError):
        wm.repository("acme/other")
    plan = wm.plan(make_job(repository_ref="acme/app"))
    assert plan.repository_ref == "app"
