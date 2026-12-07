# Git worktree policy

Every job runs in a **new Git worktree** on its own branch, inside a repository that is configured on the host. The
owner's checkout is never modified and nothing destructive is ever run. Implementation:
`orchestrator/src/pml_orchestrator/worktree.py`.

## Configuration

```toml
[repositories.my-app]
path = "/home/me/src/my-app"                     # an existing clone; never modified
worktree_root = "/home/me/pml-worktrees/my-app"  # job worktrees go here; must not be inside path
allowed_remotes = ["git@github.com:me/my-app.git", "https://github.com/me/my-app"]
base_branches = ["main"]
repository = "me/my-app"
remote_name = "origin"
fetch = true
```

The website refers to the entry by its `owner/repo` (`repository`) or entry name; it never sends a path. Both paths
must be inside `execution.allowed_roots` (symlinks resolved). The repository is validated before each job: it is a Git
repository, its remote URL is in `allowed_remotes` and matches the job's `owner/repo`.

## Creating a worktree for a job

1. `git fetch --no-tags <remote> <base>` (when `fetch = true`).
2. Branch checks: valid name (`git check-ref-format`), **not** a base branch, not used by another active job on this
   host, not checked out in any other worktree (including yours).
3. `git worktree add -b <branch> <worktree_root>/<job_id>-<attempt> <remote>/<base>` — or, if the branch already
   exists, `git worktree add <path> <branch>`; with no target branch a detached worktree.
4. The worktree is recorded locally as created by the Orchestrator and reported to the website
   (`POST /v1/orchestrator/worktrees`: id, repository reference, branch, head, dirty, stale, job, owner — no path).

`pml-orchestrator dry-run job.json` prints these steps without running them.

## What is never done

* No `git reset`, `git clean`, `git checkout --force`, `git stash`, `git branch -D`, `git push --force` or
  `git worktree remove --force`.
* Uncommitted changes are never discarded.
* Branches are never deleted.
* The Orchestrator itself never pushes. (The agent may push if its provider tools and your Git credentials allow it;
  restrict that with provider tool allowlists and deploy-key permissions.)
* Worktrees the Orchestrator did not create (`owner` worktrees, including your main checkout) are reported but never
  touched.
* Existing manually configured agent environments, tmux sessions and processes are left alone.

## Inspection

`pml-orchestrator worktrees` lists Orchestrator worktrees with branch, head, dirty state (uncommitted files), whether
it is stale (missing, prunable or older than 7 days) and the job. The host detail page shows the reported list.

## Cleanup (manual, explicit)

```bash
pml-orchestrator worktrees cleanup /home/me/pml-worktrees/my-app/job_..._1 --dry-run
pml-orchestrator worktrees cleanup /home/me/pml-worktrees/my-app/job_..._1
```

A worktree is removed with `git worktree remove <path>` (never `--force`) only if:

* it was created by the Orchestrator and is not in use by an active job;
* it is clean (no uncommitted files — otherwise it is refused, never discarded);
* its branch is merged into the first base branch, or you pass `--confirm-unmerged` (the branch and its commits are
  kept either way).

There is no automatic cleanup. Missing directories are reported for you to inspect (`git worktree prune` is yours to
run).
