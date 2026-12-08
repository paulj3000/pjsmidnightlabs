"""Authorized source snapshots for AI reviews (spec sections 35, 38).

A snapshot is the exact, bounded set of files an AI review may see, bound to one commit SHA (and a base SHA for
comparisons and incremental reviews). It is built from one of two sources:

``github``    Read-only GET requests through the GitHub Manager's installation client (the same client and tracked-
              repository checks as ``qa.github_files``): pull request files at the *current* head (a request for an
              older head is refused, so an old commit is never reviewed as current code), one commit, a comparison
              ``base...head`` or selected files at a SHA. No write permission is used or needed. Deployed AI
              functions have no GitHub App credentials in v0.7, so this source reports ``review_source_unavailable``
              there; it works where the GitHub App configuration is available (local development, tests with the
              fake GitHub, and future deployments that grant it -- see docs/ai/code-review.md).
``supplied``  A unified diff and/or file contents sent by the signed-in user for a repository of their account. The
              snapshot is labelled ``verified_against_github: false``: the content is the user's, the SHA association
              is asserted by the user (``sha_known`` says whether GitHub Manager has synced that commit).

Authorization (both sources): the repository must be tracked by the caller's account, accessible (not revoked) and
linked to the review's project. Everything is keyed by the authenticated account. Snapshot text is redacted line by
line (credentials masked) before it is stored; it is data and never interpreted.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ai_features._review import common as rc
from ai_features._review.diff import DiffError, clean_path, parse_hunks, parse_unified_diff
from shared.errors import ApiError, conflict, not_found
from shared.logs import get_logger, log

logger = get_logger("ai_features.review.snapshot")

MAX_FILES = 80
MAX_SELECTED_PATHS = 100
MAX_PATCH_CHARS = 50_000
MAX_CONTENT_CHARS = 100_000
# DynamoDB items are limited to 400 KB of UTF-8, not characters: multibyte text (up to 4 bytes per character) could
# turn the character limits above into an item that cannot be stored. Every file is therefore also bounded by UTF-8
# bytes, and the stored record (patch + content + metadata, which may come from a diff AND a file of the same path)
# is checked against MAX_RECORD_BYTES before anything is written.
MAX_PATCH_BYTES = 100_000
MAX_CONTENT_BYTES = 200_000
MAX_RECORD_BYTES = 350_000
MAX_TOTAL_CHARS = 800_000
MAX_SUPPLIED_FILES = 20
GITHUB_FILE_LIMIT = 300
MAX_TOOL_FINDINGS = 40


@dataclass
class SnapFile:
    path: str
    status: str
    previous_path: str | None = None
    patch: str = ""
    content: str | None = None
    binary: bool = False
    truncated: bool = False
    patch_unavailable: bool = False

    def record(self, index: int) -> dict[str, Any]:
        out: dict[str, Any] = {
            "index": index,
            "path": self.path,
            "status": self.status,
            "previous_path": self.previous_path,
            "patch": self.patch,
            "binary": self.binary,
            "truncated": self.truncated,
            "patch_unavailable": self.patch_unavailable,
            "hunks": [[h.new_start, h.new_len] for h in parse_hunks(self.patch)][:200],
        }
        if self.content is not None:
            out["content"] = self.content
        return out


@dataclass
class Snapshot:
    repository: str
    repo_id: str
    head_sha: str
    base_sha: str | None
    source: str
    verified_against_github: bool
    sha_known: bool
    files: list[SnapFile] = field(default_factory=list)
    complete: bool = True
    notes: list[str] = field(default_factory=list)
    pull_number: int | None = None
    tool_findings: list[dict[str, Any]] = field(default_factory=list)


def unavailable(message: str) -> ApiError:
    return ApiError(409, "review_source_unavailable", message)


def _redact(text: str) -> str:
    from execution.redaction import redact_text

    return "\n".join(redact_text(line) for line in text.splitlines())


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _cut_bytes(text: str, max_bytes: int) -> str:
    """The longest prefix of ``text`` of at most ``max_bytes`` UTF-8 bytes, ending at a line break when possible."""
    cut = text.encode("utf-8")[:max_bytes].decode("utf-8", "ignore")
    return cut[: cut.rfind("\n")] if "\n" in cut else cut


def _bounded(text: str | None, limit: int, max_bytes: int) -> tuple[str, bool]:
    """``text`` normalized, cut to ``limit`` characters AND ``max_bytes`` UTF-8 bytes, and redacted."""
    text = rc.CONTROL_RE.sub("", (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    "))
    cut = False
    if len(text) > limit:
        text = text[:limit]
        text, cut = (text[: text.rfind("\n")] if "\n" in text else text), True
    if _utf8_len(text) > max_bytes:
        text, cut = _cut_bytes(text, max_bytes), True
    text = _redact(text)
    if _utf8_len(text) > max_bytes:  # redaction markers can be longer than what they replace
        text, cut = _cut_bytes(text, max_bytes), True
    return text, cut


def record_bytes(record: dict[str, Any]) -> int:
    """Upper estimate of the stored size of a snapshot record (UTF-8 JSON of names and values)."""
    return len(json.dumps(record, ensure_ascii=False, default=str).encode("utf-8"))


def check_record_sizes(snap: Snapshot) -> None:
    """Refuse (413, before anything is stored) a snapshot with a file record that cannot be stored."""
    for idx, f in enumerate(snap.files):
        if record_bytes(f.record(idx)) > MAX_RECORD_BYTES:
            raise ApiError(
                413,
                "review_file_too_large",
                f"{f.path} is too large to review (at most {MAX_RECORD_BYTES} bytes of diff and content per file).",
            )


# ---------------------------------------------------------------- authorization


def authorized_repository(account_id: str, project_id: str, full_name: Any) -> dict[str, Any]:
    """The account's tracked, accessible repository ``full_name`` linked to ``project_id`` (404/409 otherwise)."""
    from projects.service import get_project
    from qa.defects import find_tracked_repo

    if not isinstance(full_name, str) or not rc.REPO_RE.match(full_name):
        raise not_found("Repository not found.")
    project = get_project(account_id, project_id)  # 404 for unknown or foreign projects
    repo = find_tracked_repo(account_id, full_name)
    if repo is None:
        raise not_found("Repository not found. Only tracked, accessible repositories of your account can be reviewed.")
    if str(repo.get("repo_id")) not in {str(r) for r in project.get("repository_ids") or []}:
        raise conflict(
            "Link this repository to the project before reviewing it (Projects -> Repositories).",
            "repository_not_linked",
        )
    return repo


def sha_known(account_id: str, repo_id: Any, sha: str) -> bool:
    """Whether GitHub Manager has synced commit ``sha`` of this repository (read-only, account-scoped)."""
    from github import store as gh_store

    try:
        return gh_store.get_entity(account_id, repo_id, f"COMMIT#{sha}") is not None
    except Exception:  # missing data is "unknown", never an error
        return False


# ---------------------------------------------------------------- supplied source


def from_supplied(
    repo: dict[str, Any], *, head_sha: str, base_sha: str | None, source: dict[str, Any], paths: list[str] | None
) -> Snapshot:
    diff_text = source.get("diff")
    files_in = source.get("files")
    if diff_text is None and not files_in:
        raise ApiError(422, "validation_error", "A supplied source needs a unified diff or file contents.")
    snap = Snapshot(
        repository=str(repo["full_name"]),
        repo_id=str(repo["repo_id"]),
        head_sha=head_sha,
        base_sha=base_sha,
        source="supplied",
        verified_against_github=False,
        sha_known=False,
    )
    snap.notes.append(
        "Supplied snapshot: the content was provided by the user, not fetched from GitHub; its association with the "
        "reviewed commit is asserted by the user."
    )
    if diff_text is not None:
        if not isinstance(diff_text, str) or len(diff_text) > 900_000:
            raise ApiError(422, "validation_error", "diff must be text of at most 900000 characters.")
        try:
            parsed = parse_unified_diff(diff_text)
        except DiffError as exc:
            raise ApiError(422, "review_diff_invalid", f"The diff could not be parsed: {exc}.") from exc
        if not parsed and not files_in:
            raise ApiError(422, "review_diff_invalid", "The diff contains no files.")
        for f in parsed:
            patch, cut = _bounded(f.patch, MAX_PATCH_CHARS, MAX_PATCH_BYTES)
            snap.files.append(SnapFile(f.path, f.status, f.previous_path, patch, binary=f.binary, truncated=cut))
    if files_in:
        if not isinstance(files_in, list) or len(files_in) > MAX_SUPPLIED_FILES:
            raise ApiError(422, "validation_error", f"files must be a list of at most {MAX_SUPPLIED_FILES} files.")
        by_path = {f.path: f for f in snap.files}
        for idx, entry in enumerate(files_in):
            if not isinstance(entry, dict) or set(entry) - {"path", "content"}:
                raise ApiError(422, "validation_error", f"files[{idx}] must be {{path, content}}.")
            path = clean_path(entry.get("path") if isinstance(entry.get("path"), str) else None)
            if path is None or not isinstance(entry.get("content"), str):
                raise ApiError(422, "validation_error", f"files[{idx}] needs a relative path and text content.")
            content, cut = _bounded(entry["content"], MAX_CONTENT_CHARS, MAX_CONTENT_BYTES)
            existing = by_path.get(path)
            if existing is not None:
                existing.content, existing.truncated = content, existing.truncated or cut
            else:
                snap.files.append(SnapFile(path, "unchanged", content=content, truncated=cut))
    return _finish(snap, paths)


# ---------------------------------------------------------------- GitHub source (read-only)

ClientFactory = Callable[[int], Any]


def _default_client(installation_id: int) -> Any:
    from github import client as gh

    return gh.InstallationClient(installation_id)


client_factory: ClientFactory = _default_client


def _github_files(entries: Any, snap: Snapshot) -> None:
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        path = clean_path(entry.get("filename") if isinstance(entry.get("filename"), str) else None)
        if path is None:
            snap.notes.append("A file with an unsafe path was skipped.")
            continue
        status = {"added": "added", "removed": "removed", "renamed": "renamed"}.get(entry.get("status"), "modified")
        prev = clean_path(entry.get("previous_filename")) if isinstance(entry.get("previous_filename"), str) else None
        raw = entry.get("patch")
        patch, cut = _bounded(raw if isinstance(raw, str) else "", MAX_PATCH_CHARS, MAX_PATCH_BYTES)
        try:
            parse_hunks(patch)
        except DiffError:
            patch, cut = "", True
        missing = not isinstance(raw, str)
        snap.files.append(SnapFile(path, status, prev, patch, truncated=cut, patch_unavailable=missing))


def from_github(
    account_id: str,
    repo: dict[str, Any],
    *,
    target: str,
    head_sha: str | None,
    base_sha: str | None,
    pull_number: int | None,
    paths: list[str] | None,
) -> Snapshot:
    from github import client as gh
    from github.config import load_config
    from github.service import list_installations

    if not load_config().configured:
        raise unavailable(
            "GitHub source snapshots are not available here (no GitHub App credentials for the AI service). "
            "Supply the diff or files instead."
        )
    active = {i["installation_id"] for i in list_installations(account_id) if i["status"] == "active"}
    if int(repo.get("installation_id", 0)) not in active:
        raise unavailable("The GitHub installation for this repository is not active.")
    full = str(repo["full_name"])
    client = client_factory(int(repo["installation_id"]))
    snap = Snapshot(full, str(repo["repo_id"]), head_sha or "", base_sha, "github", True, False)
    try:
        if target == "pull_request":
            pr = client.get(f"/repos/{full}/pulls/{int(pull_number or 0)}") or {}
            current = str((pr.get("head") or {}).get("sha") or "").lower()
            if not rc.SHA_RE.match(current):
                raise unavailable("GitHub returned no head commit for this pull request.")
            if head_sha and head_sha != current:
                raise conflict(
                    f"The pull request head is now {current[:12]}, not {head_sha[:12]}. An older commit is never "
                    "reviewed as the current code: review the current head, or compare the two commits.",
                    "review_head_mismatch",
                )
            snap.head_sha, snap.pull_number = current, int(pull_number or 0)
            if base_sha and current == base_sha:
                raise conflict("The pull request has no new commits since the base review.", "review_up_to_date")
            if base_sha:  # incremental: only what changed since the previously reviewed head
                data = client.get(f"/repos/{full}/compare/{base_sha}...{current}") or {}
                entries = (data.get("files") or [])[:GITHUB_FILE_LIMIT]
            else:
                snap.base_sha = str((pr.get("base") or {}).get("sha") or "").lower() or None
                entries = client.list(f"/repos/{full}/pulls/{int(pull_number or 0)}/files", limit=GITHUB_FILE_LIMIT)
            if len(entries) >= GITHUB_FILE_LIMIT:
                snap.complete = False
                snap.notes.append(f"GitHub returned {GITHUB_FILE_LIMIT} files; files beyond that were not reviewed.")
            _github_files(entries, snap)
        elif target == "commit":
            commit = client.get(f"/repos/{full}/commits/{head_sha}") or {}
            parents = commit.get("parents") or []
            snap.base_sha = base_sha or (
                str((parents[0] or {}).get("sha") or "").lower() or None
                if parents and isinstance(parents[0], dict)
                else None
            )
            _github_files(commit.get("files"), snap)
        elif target == "compare":
            data = client.get(f"/repos/{full}/compare/{base_sha}...{head_sha}") or {}
            _github_files((data.get("files") or [])[:GITHUB_FILE_LIMIT], snap)
        else:  # selected source files at the SHA
            for path in (paths or [])[:MAX_SUPPLIED_FILES]:
                data = client.get(f"/repos/{full}/contents/{gh.quote_path(path)}", {"ref": head_sha}) or {}
                if not isinstance(data, dict) or data.get("type") != "file" or data.get("encoding") != "base64":
                    snap.notes.append(f"{path} is not a regular text file at this commit and was skipped.")
                    continue
                try:
                    text = base64.b64decode(str(data.get("content") or "")).decode("utf-8")
                except (binascii.Error, ValueError, UnicodeDecodeError):
                    snap.notes.append(f"{path} is not UTF-8 text and was skipped.")
                    continue
                content, cut = _bounded(text, MAX_CONTENT_CHARS, MAX_CONTENT_BYTES)
                snap.files.append(SnapFile(path, "unchanged", content=content, truncated=cut))
    except ApiError:
        raise
    except gh.RateLimited as exc:
        raise unavailable("The GitHub rate limit was reached. Retry later.") from exc
    except gh.NotFound as exc:
        raise unavailable("GitHub could not find this pull request, commit or file in the repository.") from exc
    except gh.NotConfigured as exc:
        raise unavailable("The GitHub App is not configured.") from exc
    except gh.GitHubError as exc:
        log(logger, logging.WARNING, "review snapshot fetch failed", github_status=exc.status)
        raise unavailable("GitHub returned an error.") from exc
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise unavailable("GitHub returned data in an unexpected format.") from exc
    snap.sha_known = True  # fetched from GitHub by this SHA
    return _finish(snap, paths if target != "files" else None)


def _finish(snap: Snapshot, paths: list[str] | None) -> Snapshot:
    if paths:
        wanted = set(paths)
        before = len(snap.files)
        snap.files = [f for f in snap.files if f.path in wanted or (f.previous_path or "") in wanted]
        if len(snap.files) < before:
            snap.notes.append(f"Only the {len(snap.files)} selected file(s) of {before} changed file(s) are reviewed.")
    if len(snap.files) > MAX_FILES:
        snap.notes.append(f"Only the first {MAX_FILES} of {len(snap.files)} files are reviewed.")
        snap.files, snap.complete = snap.files[:MAX_FILES], False
    total = 0
    kept: list[SnapFile] = []
    for f in snap.files:
        size = len(f.patch) + len(f.content or "")
        if total + size > MAX_TOTAL_CHARS:
            snap.complete = False
            snap.notes.append(f"The snapshot size limit was reached; {len(snap.files) - len(kept)} file(s) skipped.")
            break
        total += size
        kept.append(f)
    snap.files = kept
    if any(f.truncated or f.patch_unavailable or f.binary for f in snap.files):
        snap.complete = False
        snap.notes.append("Some files are binary, too large or have no textual diff; their content is partial.")
    if not snap.files:
        raise ApiError(422, "review_snapshot_empty", "The snapshot contains no reviewable files.")
    check_record_sizes(snap)
    return snap


def tool_findings(value: Any) -> list[dict[str, Any]]:
    """Results of existing static-analysis / dependency-audit tools supplied with a security review (data)."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_TOOL_FINDINGS:
        raise ApiError(422, "validation_error", f"tool_findings must be a list of at most {MAX_TOOL_FINDINGS} items.")
    out = []
    for idx, entry in enumerate(value):
        if not isinstance(entry, dict) or set(entry) - {"tool", "rule", "severity", "path", "line", "message"}:
            raise ApiError(422, "validation_error", f"tool_findings[{idx}] must be {{tool, rule, severity, ...}}.")
        line = entry.get("line")
        out.append(
            {
                "tool": rc.clean(entry.get("tool"), 60) or "tool",
                "rule": rc.clean(entry.get("rule"), 120),
                "severity": rc.clean(entry.get("severity"), 20),
                "path": clean_path(entry.get("path")) if isinstance(entry.get("path"), str) else None,
                "line": line if isinstance(line, int) and not isinstance(line, bool) and 0 < line < 10**6 else None,
                "message": _redact(rc.clean(entry.get("message"), 1000)),
            }
        )
    return out
