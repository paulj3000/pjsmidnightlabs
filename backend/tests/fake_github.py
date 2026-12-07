"""An in-memory fake of the GitHub REST API used by automated tests and local development.

It is installed with ``github.client.set_transport(fake)``; no test talks to
the real GitHub. It models only what the platform uses: App installation
tokens, the OAuth code exchange, ``/user/installations``, installation
repositories and the read-only repository endpoints.
"""

from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from typing import Any
from urllib.parse import parse_qs, urlsplit

APP_ID = "424242"
APP_SLUG = "pml-test-app"
BASE_TIME = "2026-12-01T10:00:00Z"


def _ts(hours_ago: float = 0) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours_ago * 3600))


class FakeGitHub:
    def __init__(self) -> None:
        self.installations: dict[int, dict[str, Any]] = {}
        self.repos: dict[int, dict[str, Any]] = {}  # repo id -> repo json (+ "_installation")
        self.codes: dict[str, list[int]] = {}  # OAuth code -> installation ids visible to that user
        self.data: dict[str, dict[str, Any]] = defaultdict(dict)  # full_name -> resource -> value
        self.calls: list[tuple[str, str]] = []
        self.rate_limited = 0  # fail the next N API calls with a rate-limit response
        self.fail_status: int | None = None

    # ------------------------------------------------------------------ builders

    def add_installation(self, installation_id: int, login: str, codes: tuple[str, ...] = ()) -> dict[str, Any]:
        inst = {
            "id": installation_id,
            "app_id": int(APP_ID),
            "app_slug": APP_SLUG,
            "account": {"login": login, "type": "Organization"},
            "html_url": f"https://github.com/organizations/{login}/settings/installations/{installation_id}",
            "repository_selection": "selected",
            "permissions": {
                "contents": "read",
                "pull_requests": "read",
                "issues": "read",
                "checks": "read",
                "actions": "read",
                "metadata": "read",
            },
        }
        self.installations[installation_id] = inst
        for code in codes:
            self.codes.setdefault(code, []).append(installation_id)
        return inst

    def add_repo(self, installation_id: int, repo_id: int, full_name: str, *, sample: bool = True) -> dict[str, Any]:
        owner, name = full_name.split("/")
        repo = {
            "id": repo_id,
            "name": name,
            "full_name": full_name,
            "owner": {"login": owner},
            "private": True,
            "html_url": f"https://github.com/{full_name}",
            "description": f"{name} repository",
            "default_branch": "main",
            "archived": False,
            "visibility": "private",
            "language": "Python",
            "pushed_at": _ts(1),
            "open_issues_count": 2,
            "_installation": installation_id,
        }
        self.repos[repo_id] = repo
        if sample:
            self._sample(full_name)
        return repo

    def set_pull_files(self, full_name: str, number: int, filenames: list[str]) -> None:
        """Changed files served by ``GET /repos/{o}/{r}/pulls/{number}/files``."""
        files = [{"filename": f, "status": "modified", "additions": 1, "deletions": 0} for f in filenames]
        self.data[full_name].setdefault("pull_files", {})[number] = files

    def set_commit_files(self, full_name: str, sha: str, filenames: list[str], parent: str = "d" * 40) -> None:
        """Adds a ``files`` list (and parent) to ``GET /repos/{o}/{r}/commits/{sha}``."""
        by_sha = self.data[full_name].setdefault("commit_by_sha", {})
        commit = by_sha.setdefault(sha, {"sha": sha, "commit": {"message": "Change", "author": {"date": _ts(1)}}})
        commit["files"] = [{"filename": f, "status": "modified"} for f in filenames]
        commit["parents"] = [{"sha": parent}]

    def _sample(self, full_name: str) -> None:
        url = f"https://github.com/{full_name}"
        main_sha, feat_sha, old_sha = "a" * 40, "b" * 40, "c" * 40
        commit = lambda sha, msg, hours, login="dev1": {  # noqa: E731
            "sha": sha,
            "html_url": f"{url}/commit/{sha}",
            "author": {"login": login},
            "commit": {"message": msg, "author": {"name": login.title(), "date": _ts(hours)}},
        }
        d = self.data[full_name]
        d["branches"] = [
            {"name": "main", "commit": {"sha": main_sha}, "protected": True},
            {"name": "feature/login", "commit": {"sha": feat_sha}, "protected": False},
            {"name": "old/experiment", "commit": {"sha": old_sha}, "protected": False},
        ]
        d["commits"] = [commit(main_sha, "Merge pull request #2", 2), commit("d" * 40, "Initial commit", 48)]
        d["commit_by_sha"] = {
            feat_sha: commit(feat_sha, "Add login form\n\nDetails", 3, "agent-bot"),
            old_sha: commit(old_sha, "Experiment", 24 * 30),
            main_sha: commit(main_sha, "Merge pull request #2", 2),
        }
        pr1 = {
            "number": 1,
            "title": "Add login",
            "state": "open",
            "draft": False,
            "merged": False,
            "merged_at": None,
            "closed_at": None,
            "created_at": _ts(30),
            "updated_at": _ts(26),
            "user": {"login": "agent-bot"},
            "head": {"ref": "feature/login", "sha": feat_sha},
            "base": {"ref": "main", "sha": main_sha},
            "html_url": f"{url}/pull/1",
            "mergeable": False,
            "mergeable_state": "dirty",
            "requested_reviewers": [{"login": "reviewer"}],
            "labels": [{"name": "feature"}],
        }
        pr2 = {
            "number": 2,
            "title": "Fix build",
            "state": "closed",
            "draft": False,
            "merged": True,
            "merged_at": _ts(2),
            "closed_at": _ts(2),
            "created_at": _ts(10),
            "updated_at": _ts(2),
            "user": {"login": "dev1"},
            "head": {"ref": "fix/build", "sha": "e" * 40},
            "base": {"ref": "main", "sha": main_sha},
            "html_url": f"{url}/pull/2",
            "requested_reviewers": [],
            "labels": [],
        }
        pr3 = {
            **pr1,
            "number": 3,
            "title": "WIP: refactor",
            "draft": True,
            "head": {"ref": "wip/refactor", "sha": "f" * 40},
            "html_url": f"{url}/pull/3",
            "mergeable": True,
            "mergeable_state": "draft",
            "requested_reviewers": [],
        }
        d["pulls"] = [pr1, pr2, pr3]
        d["reviews"] = {1: [{"user": {"login": "reviewer"}, "state": "COMMENTED", "submitted_at": _ts(27)}], 3: []}
        d["check_runs"] = {
            feat_sha: [
                {
                    "id": 9001,
                    "name": "test",
                    "status": "completed",
                    "conclusion": "failure",
                    "head_sha": feat_sha,
                    "started_at": _ts(26),
                    "completed_at": _ts(25.9),
                    "html_url": f"{url}/runs/9001",
                    "app": {"slug": "github-actions"},
                },
                {
                    "id": 9002,
                    "name": "lint",
                    "status": "completed",
                    "conclusion": "success",
                    "head_sha": feat_sha,
                    "started_at": _ts(26),
                    "completed_at": _ts(25.9),
                    "html_url": f"{url}/runs/9002",
                    "app": {"slug": "github-actions"},
                },
            ],
        }
        d["issues"] = [
            {
                "number": 4,
                "title": "Login page crashes",
                "state": "open",
                "user": {"login": "qa"},
                "labels": [{"name": "bug"}],
                "assignees": [{"login": "agent-bot"}],
                "comments": 2,
                "created_at": _ts(40),
                "updated_at": _ts(5),
                "closed_at": None,
                "html_url": f"{url}/issues/4",
            },
            {"number": 1, "title": "Add login", "pull_request": {"url": "x"}, "state": "open", "updated_at": _ts(26)},
            {
                "number": 5,
                "title": "Old bug",
                "state": "closed",
                "state_reason": "completed",
                "user": {"login": "qa"},
                "labels": [],
                "assignees": [],
                "comments": 0,
                "created_at": _ts(100),
                "updated_at": _ts(90),
                "closed_at": _ts(90),
                "html_url": f"{url}/issues/5",
            },
        ]
        d["workflows"] = [
            {
                "id": 77,
                "name": "CI",
                "path": ".github/workflows/ci.yml",
                "state": "active",
                "html_url": f"{url}/actions/workflows/ci.yml",
            }
        ]
        d["runs"] = [
            {
                "id": 501,
                "name": "CI",
                "workflow_id": 77,
                "run_number": 12,
                "run_attempt": 1,
                "event": "push",
                "status": "completed",
                "conclusion": "success",
                "head_branch": "main",
                "head_sha": main_sha,
                "html_url": f"{url}/actions/runs/501",
                "created_at": _ts(2),
                "updated_at": _ts(1.9),
                "actor": {"login": "dev1"},
            },
            {
                "id": 502,
                "name": "CI",
                "workflow_id": 77,
                "run_number": 11,
                "run_attempt": 1,
                "event": "pull_request",
                "status": "completed",
                "conclusion": "failure",
                "head_branch": "feature/login",
                "head_sha": feat_sha,
                "html_url": f"{url}/actions/runs/502",
                "created_at": _ts(26),
                "updated_at": _ts(25.9),
                "actor": {"login": "agent-bot"},
            },
        ]
        d["releases"] = [
            {
                "id": 3001,
                "tag_name": "v1.0.0",
                "name": "First release",
                "draft": False,
                "prerelease": False,
                "published_at": _ts(72),
                "created_at": _ts(72),
                "html_url": f"{url}/releases/tag/v1.0.0",
                "author": {"login": "dev1"},
            }
        ]
        d["tags"] = [{"name": "v1.0.0", "commit": {"sha": "d" * 40}}]
        d["contributors"] = [
            {"login": "dev1", "contributions": 40, "html_url": "https://github.com/dev1", "type": "User"},
            {"login": "agent-bot", "contributions": 12, "html_url": "https://github.com/agent-bot", "type": "Bot"},
        ]

    # ------------------------------------------------------------------ transport

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None):
        parts = urlsplit(url)
        path = parts.path
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((method, path))
        if self.rate_limited > 0 and not path.startswith("/login/"):
            self.rate_limited -= 1
            return (
                403,
                {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 120)},
                b'{"message":"API rate limit exceeded"}',
            )
        if self.fail_status:
            return self.fail_status, {}, b'{"message":"boom"}'
        auth = headers.get("Authorization", "")
        try:
            status, payload = self._route(method, path, query, auth, body)
        except KeyError:
            status, payload = 404, {"message": "Not Found"}
        return status, {"content-type": "application/json"}, json.dumps(payload).encode()

    def _page(self, items: list, query: dict[str, str]) -> list:
        per_page = int(query.get("per_page", 30))
        page = int(query.get("page", 1))
        return items[(page - 1) * per_page : page * per_page]

    def _installation_for_token(self, auth: str) -> int:
        m = re.match(r"^token ghs_fake_(\d+)$", auth)
        if not m:
            raise PermissionError
        return int(m.group(1))

    def _repo(self, owner: str, name: str, auth: str) -> dict[str, Any]:
        inst = self._installation_for_token(auth)
        for repo in self.repos.values():
            if repo["full_name"] == f"{owner}/{name}" and repo["_installation"] == inst:
                return repo
        raise KeyError

    def _route(self, method, path, query, auth, body):
        if method == "POST" and path == "/login/oauth/access_token":
            code = json.loads(body or b"{}").get("code")
            if code in self.codes:
                return 200, {"access_token": f"ghu_fake_{code}", "token_type": "bearer"}
            return 200, {"error": "bad_verification_code"}
        if method == "GET" and path == "/user/installations":
            code = auth.removeprefix("Bearer ghu_fake_")
            if code not in self.codes:
                return 401, {"message": "Bad credentials"}
            return 200, {
                "total_count": len(self.codes[code]),
                "installations": [self.installations[i] for i in self.codes[code] if i in self.installations],
            }
        m = re.match(r"^/app/installations/(\d+)(/access_tokens)?$", path)
        if m:
            if not auth.startswith("Bearer ") or auth.count(".") != 2:
                return 401, {"message": "A JSON web token could not be decoded"}
            inst_id = int(m.group(1))
            if inst_id not in self.installations:
                return 404, {"message": "Not Found"}
            if m.group(2):
                return 201, {"token": f"ghs_fake_{inst_id}", "expires_at": _ts(-1)}
            return 200, self.installations[inst_id]
        try:
            inst = self._installation_for_token(auth)
        except PermissionError:
            return 401, {"message": "Bad credentials"}
        if path == "/installation/repositories":
            repos = [
                {k: v for k, v in r.items() if not k.startswith("_")}
                for r in self.repos.values()
                if r["_installation"] == inst
            ]
            return 200, {"total_count": len(repos), "repositories": self._page(repos, query)}
        m = re.match(r"^/repos/([^/]+)/([^/]+)(/.*)?$", path)
        if not m:
            raise KeyError
        repo = self._repo(m.group(1), m.group(2), auth)
        d = self.data[repo["full_name"]]
        rest = m.group(3) or ""
        if rest == "":
            return 200, {k: v for k, v in repo.items() if not k.startswith("_")}
        if rest == "/branches":
            return 200, self._page(d.get("branches", []), query)
        if rest == "/commits":
            return 200, self._page(d.get("commits", []), query)
        mc = re.match(r"^/commits/([0-9a-f]{40})$", rest)
        if mc:
            return 200, d["commit_by_sha"][mc.group(1)]
        mc = re.match(r"^/commits/([0-9a-f]{40})/check-runs$", rest)
        if mc:
            runs = d.get("check_runs", {}).get(mc.group(1), [])
            return 200, {"total_count": len(runs), "check_runs": self._page(runs, query)}
        if rest == "/contributors":
            return 200, self._page(d.get("contributors", []), query)
        if rest == "/pulls":
            return 200, self._page(d.get("pulls", []), query)
        mp = re.match(r"^/pulls/(\d+)$", rest)
        if mp:
            pr = next((p for p in d.get("pulls", []) if p["number"] == int(mp.group(1))), None)
            if pr is None:
                raise KeyError  # unknown pull request -> 404
            return 200, pr
        mp = re.match(r"^/pulls/(\d+)/files$", rest)
        if mp:
            # Changed files of a pull request (``data[full_name]["pull_files"][number]``).
            return 200, self._page(d.get("pull_files", {})[int(mp.group(1))], query)
        mp = re.match(r"^/compare/([0-9a-f]{40})\.\.\.([0-9a-f]{40})$", rest)
        if mp:
            # Comparison of two commits (``data[full_name]["compare"][(base, head)]``, v0.7 AI reviews).
            files = d.get("compare", {})[(mp.group(1), mp.group(2))]
            return 200, {"status": "ahead", "files": files}
        mp = re.match(r"^/pulls/(\d+)/reviews$", rest)
        if mp:
            return 200, self._page(d.get("reviews", {}).get(int(mp.group(1)), []), query)
        if rest == "/issues":
            return 200, self._page(d.get("issues", []), query)
        if rest == "/actions/workflows":
            return 200, {
                "total_count": len(d.get("workflows", [])),
                "workflows": self._page(d.get("workflows", []), query),
            }
        if rest == "/actions/runs":
            return 200, {"total_count": len(d.get("runs", [])), "workflow_runs": self._page(d.get("runs", []), query)}
        if rest == "/releases":
            return 200, self._page(d.get("releases", []), query)
        if rest == "/tags":
            return 200, self._page(d.get("tags", []), query)
        raise KeyError
