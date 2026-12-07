"""Worktree reports from the Orchestrator (``POST /v1/orchestrator/worktrees``).

Stored as ``WTREE#<host_id>#<worktree_id>`` (upsert, TTL 7 days so worktrees that stop being
reported disappear). ``repository_ref`` names an entry of the host's local configuration; no
filesystem path is ever sent or stored.
"""

from __future__ import annotations

import re
from typing import Any

from execution.common import is_id
from execution.keys import WTREE, orch_partition
from qa import common as qc
from qa.common import Issues
from shared import db
from shared.timeutil import iso, now

MAX_WORKTREES_PER_REQUEST = 200
WORKTREE_TTL_SECONDS = 7 * 86400
WORKTREE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
FIELDS = {"worktree_id", "repository_ref", "branch", "head_sha", "dirty", "stale", "job_id", "owner"}
# Accepted for compatibility with early Orchestrator builds and ignored: the server stamps ``reported_at``.
IGNORED_FIELDS = {"reported_at"}
OWNERS = ("orchestrator", "owner")


def validate(payload: Any) -> list[dict[str, Any]]:
    payload = qc.body_object(payload)
    issues = Issues()
    if set(payload) - {"worktrees"}:
        issues.add("body", "only 'worktrees' is accepted")
    entries = payload.get("worktrees")
    if not isinstance(entries, list) or len(entries) > MAX_WORKTREES_PER_REQUEST:
        issues.add("worktrees", f"must be a list of at most {MAX_WORKTREES_PER_REQUEST} objects")
        issues.raise_if_any()
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(entries or []):
        field = f"worktrees[{idx}]"
        if not isinstance(entry, dict) or set(entry) - FIELDS - IGNORED_FIELDS:
            issues.add(field, "must be an object with: " + ", ".join(sorted(FIELDS)))
            continue
        if not isinstance(entry.get("worktree_id"), str) or not WORKTREE_ID_RE.match(entry["worktree_id"]):
            issues.add(f"{field}.worktree_id", "must be 1-128 of A-Z a-z 0-9 . _ -")
            continue
        if not isinstance(entry.get("repository_ref"), str) or not REF_RE.match(entry["repository_ref"]):
            issues.add(f"{field}.repository_ref", "must name a repository entry of the local configuration")
            continue
        branch = qc.branch(entry, "branch", issues)
        sha = qc.sha(entry, "head_sha", issues)
        job_id = entry.get("job_id")
        if job_id is not None and not is_id("job", job_id):
            issues.add(f"{field}.job_id", "must be a job id")
            continue
        owner = entry.get("owner", "orchestrator")
        if owner not in OWNERS:
            issues.add(f"{field}.owner", "must be orchestrator or owner")
            continue
        flags = {}
        for key in ("dirty", "stale"):
            value = entry.get(key, False)
            if not isinstance(value, bool):
                issues.add(f"{field}.{key}", "must be a boolean")
            flags[key] = bool(value)
        out.append(
            {
                "worktree_id": entry["worktree_id"],
                "repository_ref": entry["repository_ref"],
                "branch": branch,
                "head_sha": sha,
                "job_id": job_id,
                "owner": owner,
                **flags,
            }
        )
    issues.raise_if_any()
    return out


def record_worktrees(account_id: str, host_id: str, payload: Any) -> dict[str, Any]:
    entries = list({e["worktree_id"]: e for e in validate(payload)}.values())  # last report of an id wins
    at = now()
    with db.platform_table().batch_writer() as batch:
        for entry in entries:
            item = {
                "pk": orch_partition(account_id),
                "sk": f"{WTREE}{host_id}#{entry['worktree_id']}",
                "account_id": account_id,
                "host_id": host_id,
                **{k: v for k, v in entry.items() if v is not None},
                "reported_at": iso(at),
                "expires_at": int(at.timestamp()) + WORKTREE_TTL_SECONDS,
            }
            batch.put_item(Item=item)
    return {"accepted": len(entries)}
