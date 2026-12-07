"""QA Manager: regression rules, deterministic regression recommendations and their approval.

Recommendations are produced by plain rule and path matching (no guessing):

* A rule matches when any changed file matches one of its ``file_patterns``
  and the rule's ``repositories`` list is empty or contains the repository.
* A matched rule recommends its explicit ``case_ids``, active cases whose
  ``feature`` is in ``features``, active cases sharing a tag with ``tags`` and
  the cases of plans whose ``subsystem`` is in ``subsystems``. Rules listed in
  ``depends_on_rule_ids`` are triggered too (up to 5 levels).
* Independently, an active case is recommended when one of its
  ``source_paths`` matches a changed file. A case's ``repositories`` only
  narrow that path match; they never recommend a case on their own.

Changed files come from GitHub (read-only, see ``qa.github_files``) or from a
manual list. When GitHub data is missing or partial, ``coverage_complete`` is
false and the explanation says so.

Glob semantics (``glob_to_regex``): ``**`` matches across directories, ``*``
any run of characters inside one path segment, ``?`` one character inside a
segment, ``[abc]``/``[!abc]`` a character class, ``{a,b}`` alternatives. A
pattern without a ``/`` matches the file name at any depth (``*.tsx``), a
leading ``/`` anchors it to the repository root, a trailing ``/`` matches
everything below that directory, and a pattern without any wildcard matches the
path itself or anything below it (``backend/qa``).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from shared import db
from shared.errors import bad_request, conflict
from shared.pagination import parse_limit
from shared.responses import ok
from shared.timeutil import now_iso
from shared.validation import _has_disallowed_control

from . import common
from .common import (
    PATH_PATTERN_RE,
    REPO_FULL_NAME_RE,
    TAG_RE,
    Issues,
    body_object,
    check_expected,
    check_id,
    clean,
    expected_version,
    integer,
    is_id,
    load_all,
    must_get,
    new_id,
    project_pk,
    query_page,
    sha,
    string_list,
    text,
    versioned_update,
)
from .keys import CASE, PLAN, PLANCASE, RREC, RRULE

MAX_RULES = 200
MAX_CHANGED_FILES = 3000
MAX_PATH_LENGTH = 1000
MAX_DEPENDENCY_DEPTH = 5
MAX_RECOMMENDED_CASES = 1000
MAX_REASONS_PER_CASE = 10
MAX_UNMATCHED_LISTED = 20
LIST_PREVIEW = 100
# DynamoDB items are limited to 400 KB; keep stored recommendations well below it.
STORED_ITEM_BUDGET = 300_000
UNAVAILABLE_TEXT = "Changed-file information was unavailable, so regression coverage cannot be fully determined."
PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}

RULE_FIELDS = {
    "name",
    "description",
    "file_patterns",
    "repositories",
    "subsystems",
    "features",
    "tags",
    "case_ids",
    "depends_on_rule_ids",
    "enabled",
}
REQUEST_FIELDS = {"repository", "pull_number", "commit_sha", "changed_files"}
DECISION_FIELDS = {"decision", "plan_name", "case_ids", "note"}


# ---------------------------------------------------------------- glob matching

_META = set("*?[{")


def _translate(pattern: str, *, in_braces: bool = False) -> str:
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            j = i
            while j < n and pattern[j] == "*":
                j += 1
            if j - i >= 2:
                seg_start = i == 0 or pattern[i - 1] == "/"
                seg_end = j == n or pattern[j] == "/"
                if seg_start and seg_end and not in_braces:
                    if j == n:
                        out.append(".*")
                    else:
                        out.append("(?:.*/)?")
                        j += 1  # the "/" after "**" is part of the optional directory run
                else:
                    out.append(".*")
            else:
                out.append("[^/]*")
            i = j
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = i + 1
            negate = j < n and pattern[j] in "!^"
            if negate:
                j += 1
            if j < n and pattern[j] == "]":
                j += 1  # a leading "]" is literal
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                raise ValueError("unterminated character class")
            body = pattern[i + 1 + (1 if negate else 0) : j]
            if not body or "/" in body:
                raise ValueError("invalid character class")
            body = body.replace("\\", "\\\\").replace("^", "\\^")
            out.append(f"[^/{body}]" if negate else f"(?!/)[{body}]")
            i = j + 1
        elif c == "{":
            if in_braces:
                raise ValueError("nested braces are not supported")
            j = pattern.find("}", i + 1)
            if j < 0:
                raise ValueError("unterminated brace")
            inner = pattern[i + 1 : j]
            if "{" in inner:
                raise ValueError("nested braces are not supported")
            out.append("(?:" + "|".join(_translate(alt, in_braces=True) for alt in inner.split(",")) + ")")
            i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    return "".join(out)


def _normalise_pattern(pattern: str) -> tuple[str, bool]:
    """Return (pattern, literal) after applying anchoring / basename rules."""
    p = pattern.strip()
    if p.startswith("./"):
        p = p[2:]
    anchored = p.startswith("/")
    p = p.lstrip("/")
    if not p:
        raise ValueError("empty pattern")
    if p.endswith("/"):
        p = p.rstrip("/") + "/**"
    if not any(ch in _META for ch in p):
        return p, True
    if "/" not in p and not anchored:
        p = "**/" + p
    return p, False


def glob_to_regex(pattern: str) -> str:
    """Translate a path glob into an anchored regular expression (see module docstring)."""
    p, literal = _normalise_pattern(pattern)
    if literal:
        return "^" + re.escape(p) + "(?:/.*)?$"
    return "^" + _translate(p) + "$"


class _Glob:
    __slots__ = ("pattern", "prefix", "regex")

    def __init__(self, pattern: str) -> None:
        self.pattern = pattern
        self.regex = re.compile(glob_to_regex(pattern), re.DOTALL)
        p, _ = _normalise_pattern(pattern)
        idx = next((k for k, ch in enumerate(p) if ch in _META), len(p))
        self.prefix = p[:idx]

    def match(self, path: str) -> bool:
        return path.startswith(self.prefix) and self.regex.match(path) is not None


@lru_cache(maxsize=4096)
def compile_glob(pattern: str) -> _Glob:
    return _Glob(pattern)


def glob_match(pattern: str, path: str) -> bool:
    return compile_glob(pattern).match(path)


def valid_glob(pattern: str) -> bool:
    try:
        compile_glob(pattern)
    except (ValueError, re.error):
        return False
    return True


# ---------------------------------------------------------------- rules


def _rule_sk(rule_id: str) -> str:
    return f"{RRULE}{rule_id}"


def public_rule(item: dict[str, Any]) -> dict[str, Any]:
    out = clean(item) or {}
    for key in ("file_patterns", "repositories", "subsystems", "features", "tags", "case_ids", "depends_on_rule_ids"):
        out[key] = list(out.get(key) or [])
    out["enabled"] = bool(out.get("enabled", True))
    out["version"] = int(out.get("version", 1))
    return out


def _load_rules(pk: str) -> list[dict[str, Any]]:
    return load_all(pk, RRULE, maximum=MAX_RULES + 50)


def _validate_rule(pk: str, payload: Any, *, creating: bool, rule_id: str | None) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    allowed = RULE_FIELDS | ({"expected_version"} if not creating else set())
    for key in payload:
        if key not in allowed:
            issues.add(str(key)[:64], "unknown field")
    out: dict[str, Any] = {}
    if creating or "name" in payload:
        out["name"] = text(payload, "name", 120, issues, required=True)
    if "description" in payload:
        out["description"] = text(payload, "description", 2000, issues, multiline=True)
    if creating or "file_patterns" in payload:
        patterns = string_list(payload, "file_patterns", issues, max_items=30, max_length=300, pattern=PATH_PATTERN_RE)
        if patterns is not None:
            if not patterns:
                issues.add("file_patterns", "must contain at least one pattern")
            for idx, pat in enumerate(patterns):
                if not valid_glob(pat):
                    issues.add(f"file_patterns[{idx}]", "is not a valid glob pattern")
        elif creating and "file_patterns" not in payload:
            issues.add("file_patterns", "required")
        out["file_patterns"] = patterns
    if "repositories" in payload:
        out["repositories"] = string_list(payload, "repositories", issues, max_items=20, pattern=REPO_FULL_NAME_RE)
    for name in ("subsystems", "features"):
        if name in payload:
            out[name] = string_list(payload, name, issues, max_items=50, max_length=100)
    if "tags" in payload:
        out["tags"] = string_list(payload, "tags", issues, max_items=50, max_length=64, pattern=TAG_RE)
    if "case_ids" in payload:
        case_ids = string_list(payload, "case_ids", issues, max_items=200, max_length=40)
        if case_ids is not None:
            for idx, cid in enumerate(case_ids):
                if not is_id("case", cid) or common.get_item(pk, f"{CASE}{cid}") is None:
                    issues.add(f"case_ids[{idx}]", "case does not exist in this project")
        out["case_ids"] = case_ids
    deps = None
    if "depends_on_rule_ids" in payload:
        deps = string_list(payload, "depends_on_rule_ids", issues, max_items=20, max_length=40)
        out["depends_on_rule_ids"] = deps
    if "enabled" in payload:
        if not isinstance(payload["enabled"], bool):
            issues.add("enabled", "must be a boolean")
        out["enabled"] = payload["enabled"]
    if not creating:
        out["expected_version"] = expected_version(payload, issues)
    issues.raise_if_any()
    if deps:
        rules = {r["rule_id"]: r for r in _load_rules(pk)}
        for idx, dep in enumerate(deps):
            if dep == rule_id:
                issues.add(f"depends_on_rule_ids[{idx}]", "a rule cannot depend on itself")
            elif dep not in rules:
                issues.add(f"depends_on_rule_ids[{idx}]", "rule does not exist in this project")
        issues.raise_if_any()
        _check_dependency_graph(rules, rule_id, deps, issues)
        issues.raise_if_any()
    return out


def _check_dependency_graph(rules: dict[str, dict], rule_id: str | None, deps: list[str], issues: Issues) -> None:
    """Reject cycles back to ``rule_id`` and dependency chains deeper than MAX_DEPENDENCY_DEPTH."""

    start = rule_id or "__new__"

    def edges(rid: str) -> list[str]:
        if rid == start:
            return deps
        return list((rules.get(rid) or {}).get("depends_on_rule_ids") or [])

    def walk(rid: str, depth: int, path: tuple[str, ...]) -> str | None:
        if depth > MAX_DEPENDENCY_DEPTH:
            return "dependency chain is deeper than 5 rules"
        for nxt in edges(rid):
            if nxt in path or (rule_id is not None and nxt == rule_id):
                return "dependencies must not form a cycle"
            if nxt not in rules:
                continue
            problem = walk(nxt, depth + 1, (*path, nxt))
            if problem:
                return problem
        return None

    problem = walk(start, 0, (start,))
    if problem:
        issues.add("depends_on_rule_ids", problem)


def list_rules(account_id: str, project_id: str) -> list[dict[str, Any]]:
    pk = project_pk(account_id, project_id)
    rules = [public_rule(r) for r in _load_rules(pk)]
    rules.sort(key=lambda r: (str(r.get("name") or "").lower(), r["rule_id"]))
    return rules


def create_rule(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = project_pk(account_id, project_id)
    fields = _validate_rule(pk, payload, creating=True, rule_id=None)
    if len(_load_rules(pk)) >= MAX_RULES:
        raise conflict(f"A project can have at most {MAX_RULES} regression rules.", "rule_limit_reached")
    rule_id = new_id("rule")
    at = now_iso()
    item = {
        "pk": pk,
        "sk": _rule_sk(rule_id),
        "account_id": account_id,
        "project_id": project_id,
        "rule_id": rule_id,
        "name": fields["name"],
        "description": fields.get("description"),
        "file_patterns": fields.get("file_patterns") or [],
        "repositories": fields.get("repositories") or [],
        "subsystems": fields.get("subsystems") or [],
        "features": fields.get("features") or [],
        "tags": fields.get("tags") or [],
        "case_ids": fields.get("case_ids") or [],
        "depends_on_rule_ids": fields.get("depends_on_rule_ids") or [],
        "enabled": True if fields.get("enabled") is None else bool(fields["enabled"]),
        "version": 1,
        "created_at": at,
        "updated_at": at,
        "created_by": actor,
    }
    item = {k: v for k, v in item.items() if v is not None}
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    record_audit(
        account_id, actor, "qa.regression_rule_created", "regression_rule", rule_id, {"project_id": project_id}
    )
    return public_rule(item)


def update_rule(account_id: str, project_id: str, rule_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = project_pk(account_id, project_id)
    check_id("rule", rule_id, "Regression rule")
    current = must_get(pk, _rule_sk(rule_id), "Regression rule", consistent=True)
    fields = _validate_rule(pk, payload, creating=False, rule_id=rule_id)
    version = check_expected(current, fields.pop("expected_version", None), "regression rule")
    sets: dict[str, Any] = {"updated_at": now_iso()}
    removes: list[str] = []
    for key, value in fields.items():
        if key == "name" and value is None:
            continue
        if key == "description" and value is None:
            removes.append("description")
            continue
        if key == "enabled":
            sets[key] = bool(value)
            continue
        sets[key] = value if value is not None else []
    versioned_update(
        pk, _rule_sk(rule_id), current_version=version, sets=sets, removes=removes, label="regression rule"
    )
    record_audit(
        account_id,
        actor,
        "qa.regression_rule_updated",
        "regression_rule",
        rule_id,
        {"project_id": project_id, "fields": sorted(k for k in fields if k != "expected_version")},
    )
    return public_rule(must_get(pk, _rule_sk(rule_id), "Regression rule", consistent=True))


def delete_rule(account_id: str, project_id: str, rule_id: str, actor: str, expected: str | None) -> dict[str, Any]:
    pk = project_pk(account_id, project_id)
    check_id("rule", rule_id, "Regression rule")
    current = must_get(pk, _rule_sk(rule_id), "Regression rule", consistent=True)
    exp: int | None = None
    if expected:
        if not expected.isdigit():
            raise bad_request("expected_version must be a positive integer.", "invalid_expected_version")
        exp = int(expected)
    version = check_expected(current, exp, "regression rule")
    try:
        db.platform_table().delete_item(
            Key={"pk": pk, "sk": _rule_sk(rule_id)},
            ConditionExpression="version = :v",
            ExpressionAttributeValues={":v": version},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                "The regression rule was changed by someone else. Reload and try again.", "version_conflict"
            ) from exc
        raise
    record_audit(
        account_id,
        actor,
        "qa.regression_rule_deleted",
        "regression_rule",
        rule_id,
        {"project_id": project_id, "name": current.get("name")},
    )
    return {"deleted": True}


# ---------------------------------------------------------------- recommendations


def _clean_path(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    path = value.strip()
    while path.startswith("./"):
        path = path[2:]
    path = path.lstrip("/")
    if not path or len(path) > MAX_PATH_LENGTH or _has_disallowed_control(path, allow_newlines=False):
        return None
    return path


def _validate_request(payload: Any) -> dict[str, Any]:
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in REQUEST_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    repository = payload.get("repository")
    if repository is not None and repository != "":
        if not isinstance(repository, str) or not REPO_FULL_NAME_RE.match(repository.strip()):
            issues.add("repository", "must be a repository full name (owner/name)")
            repository = None
        else:
            repository = repository.strip()
    else:
        repository = None
    pull_number = integer(payload, "pull_number", issues, minimum=1, maximum=10**9)
    commit_sha = sha(payload, "commit_sha", issues)
    files: list[str] | None = None
    raw = payload.get("changed_files")
    if raw is not None:
        if not isinstance(raw, list) or len(raw) > MAX_CHANGED_FILES:
            issues.add("changed_files", f"must be a list of at most {MAX_CHANGED_FILES} paths")
        else:
            files = []
            seen: set[str] = set()
            for idx, entry in enumerate(raw):
                path = _clean_path(entry)
                if path is None:
                    issues.add(f"changed_files[{idx}]", f"must be a path of at most {MAX_PATH_LENGTH} characters")
                    break
                if path not in seen:
                    seen.add(path)
                    files.append(path)
    if (pull_number is not None or commit_sha) and not repository and "repository" not in {i["field"] for i in issues}:
        issues.add("repository", "required with pull_number or commit_sha")
    if pull_number is None and not commit_sha and raw is None and not issues:
        issues.add("changed_files", "provide pull_number, commit_sha or changed_files")
    issues.raise_if_any()
    return {"repository": repository, "pull_number": pull_number, "commit_sha": commit_sha, "changed_files": files}


def _repo_in(repo: str | None, repos: list[str]) -> bool:
    return bool(repo) and repo.lower() in {r.lower() for r in repos}


def _matches(patterns: list[str], files: list[str]) -> list[tuple[str, str]]:
    """(pattern, file) pairs, at most one per file (first pattern that matches)."""
    globs = []
    for pat in patterns:
        try:
            globs.append(compile_glob(pat))
        except (ValueError, re.error):
            continue
    out = []
    for f in files:
        for g in globs:
            if g.match(f):
                out.append((g.pattern, f))
                break
    return out


def _summarise_files(files: list[str]) -> str:
    if len(files) == 1:
        return files[0]
    return f"{files[0]} and {len(files) - 1} more file{'s' if len(files) > 2 else ''}"


def compute_recommendation(
    pk: str, repository: str | None, files: list[str]
) -> tuple[list[str], list[dict[str, Any]], list[str], dict[str, Any]]:
    """Pure-ish matching step. Returns (matched_rule_ids, cases, explanation lines, stats)."""
    rules = {r["rule_id"]: r for r in _load_rules(pk)}
    enabled = {rid: r for rid, r in rules.items() if r.get("enabled", True)}
    covered: set[str] = set()

    # 1. Direct rule matches.
    why: dict[str, str] = {}
    direct: list[str] = []
    for rid, rule in sorted(enabled.items(), key=lambda kv: kv[0]):
        repos = list(rule.get("repositories") or [])
        if repos and not _repo_in(repository, repos):
            continue
        pairs = _matches(list(rule.get("file_patterns") or []), files)
        if not pairs:
            continue
        covered.update(f for _, f in pairs)
        direct.append(rid)
        why[rid] = f'Rule "{rule.get("name")}" matched {_summarise_files([f for _, f in pairs])}'

    # 2. Dependencies (breadth first, bounded depth, enabled rules only).
    triggered = list(direct)
    via: dict[str, str] = {}
    frontier = list(direct)
    for _ in range(MAX_DEPENDENCY_DEPTH):
        nxt: list[str] = []
        for rid in frontier:
            for dep in rules.get(rid, {}).get("depends_on_rule_ids") or []:
                if dep in enabled and dep not in why:
                    why[dep] = (
                        f'Rule "{enabled[dep].get("name")}" triggered via dependency of rule "{rules[rid].get("name")}"'
                    )
                    via[dep] = rid
                    triggered.append(dep)
                    nxt.append(dep)
        frontier = nxt
        if not frontier:
            break

    cases = {c["case_id"]: c for c in load_all(pk, CASE) if c.get("case_id")}
    active = {cid: c for cid, c in cases.items() if c.get("status", "active") == "active"}
    reasons: dict[str, list[str]] = {}
    from_rules: set[str] = set()
    from_paths: set[str] = set()
    skipped_archived: set[str] = set()

    def add(cid: str, reason: str, bucket: set[str]) -> None:
        lst = reasons.setdefault(cid, [])
        if reason not in lst:
            lst.append(reason)
        bucket.add(cid)

    plans: list[dict[str, Any]] | None = None
    for rid in triggered:
        rule = enabled[rid]
        head = why[rid]
        for cid in rule.get("case_ids") or []:
            if cid in active:
                add(cid, f"{head}; the rule lists this case", from_rules)
            elif cid in cases:
                skipped_archived.add(cid)
        features = {str(f).casefold() for f in rule.get("features") or []}
        tags = {str(t).casefold() for t in rule.get("tags") or []}
        if features or tags:
            for cid, case in active.items():
                feature = case.get("feature")
                if feature and str(feature).casefold() in features:
                    add(cid, f'{head}; case feature "{feature}"', from_rules)
                shared = sorted(t for t in case.get("tags") or [] if str(t).casefold() in tags)
                if shared:
                    add(cid, f'{head}; case tag "{shared[0]}"', from_rules)
        subsystems = {str(s).casefold() for s in rule.get("subsystems") or []}
        if subsystems:
            if plans is None:
                plans = [p for p in load_all(pk, PLAN) if p.get("status") != "archived"]
            for plan in plans:
                subsystem = plan.get("subsystem")
                if not subsystem or str(subsystem).casefold() not in subsystems:
                    continue
                for link in load_all(pk, f"{PLANCASE}{plan['plan_id']}#"):
                    cid = link.get("case_id")
                    if cid in active:
                        add(cid, f'{head}; plan "{plan.get("name")}" covers subsystem "{subsystem}"', from_rules)

    # 3. Direct case source-path mapping.
    pattern_cache: dict[str, list[str]] = {}
    for cid, case in active.items():
        paths = list(case.get("source_paths") or [])
        if not paths:
            continue
        repos = list(case.get("repositories") or [])
        if repos and repository and not _repo_in(repository, repos):
            continue
        for pat in paths:
            if pat not in pattern_cache:
                pattern_cache[pat] = [f for _, f in _matches([pat], files)]
            hits = pattern_cache[pat]
            if hits:
                covered.update(hits)
                add(cid, f"Case source path {pat} matches {_summarise_files(hits)}", from_paths)

    # Files covered by a rule pattern but whose rule is not applicable (repository filter) are not covered.
    unmatched = [f for f in files if f not in covered]

    recommended: list[dict[str, Any]] = []
    for cid, lst in reasons.items():
        case = active[cid]
        if len(lst) > MAX_REASONS_PER_CASE:
            lst = [*lst[: MAX_REASONS_PER_CASE - 1], f"and {len(lst) - MAX_REASONS_PER_CASE + 1} more reasons"]
        recommended.append(
            {
                "case_id": cid,
                "title": case.get("title") or cid,
                "test_type": case.get("test_type") or "manual",
                "priority": case.get("priority") or "medium",
                "reasons": lst,
            }
        )
    recommended.sort(key=lambda c: (PRIORITY_ORDER.get(c["priority"], 9), str(c["title"]).lower(), c["case_id"]))
    total_cases = len(recommended)
    recommended = recommended[:MAX_RECOMMENDED_CASES]

    lines: list[str] = []
    if direct:
        names = ", ".join(f'"{enabled[r].get("name")}"' for r in direct)
        lines.append(f"{len(direct)} of {len(enabled)} enabled rules matched the changed files: {names}.")
    elif files:
        lines.append(f"None of the {len(enabled)} enabled rules matched the changed files.")
    for dep, parent in via.items():
        lines.append(
            f'Rule "{enabled[dep].get("name")}" was triggered via dependency of rule "{rules[parent].get("name")}".'
        )
    lines.append(
        f"{total_cases} test cases recommended ({len(from_rules)} from rules, "
        f"{len(from_paths)} from case source paths)."
    )
    if total_cases > MAX_RECOMMENDED_CASES:
        lines.append(f"Only the first {MAX_RECOMMENDED_CASES} recommended cases (by priority) are listed.")
    if skipped_archived:
        lines.append(f"{len(skipped_archived)} archived cases listed by matched rules were not recommended.")
    if unmatched:
        shown = ", ".join(unmatched[:MAX_UNMATCHED_LISTED])
        more = f" (first {MAX_UNMATCHED_LISTED} shown)" if len(unmatched) > MAX_UNMATCHED_LISTED else ""
        lines.append(f"{len(unmatched)} changed files are not covered by any rule or case source path{more}: {shown}")
    elif files:
        lines.append("Every changed file is covered by at least one rule or case source path.")
    return triggered, recommended, lines, {"unmatched": len(unmatched)}


def _rec_sk(rec_id: str) -> str:
    return f"{RREC}{rec_id}"


def public_recommendation(item: dict[str, Any]) -> dict[str, Any]:
    out = clean(item) or {}
    if "pull_number" in out:
        out["pull_number"] = int(out["pull_number"])
    out["changed_files"] = list(out.get("changed_files") or [])
    out["explanation"] = list(out.get("explanation") or [])
    out["matched_rule_ids"] = list(out.get("matched_rule_ids") or [])
    out["coverage_complete"] = bool(out.get("coverage_complete"))
    out["cases"] = [
        {**c, "reasons": list(c.get("reasons") or [])} for c in (out.get("cases") or []) if isinstance(c, dict)
    ]
    for key in ("changed_files_total", "case_total"):
        if key in out:
            out[key] = int(out[key])
    return out


def _fit_item(item: dict[str, Any]) -> None:
    """Trim stored changed-file / case lists so the item stays below the DynamoDB size limit."""
    size = len(json.dumps(item, default=str))
    if size <= STORED_ITEM_BUDGET:
        return
    files = item["changed_files"]
    excess = size - STORED_ITEM_BUDGET
    keep = len(files)
    while keep > 0 and excess > 0:
        keep -= 1
        excess -= len(files[keep]) + 4
    if keep < len(files):
        item["changed_files"] = files[:keep]
        item["explanation"].append(
            f"Only the first {keep} of {len(files)} changed files are stored with this recommendation "
            "(all of them were analysed)."
        )
    while len(json.dumps(item, default=str)) > STORED_ITEM_BUDGET and item["cases"]:
        item["cases"] = item["cases"][: max(0, len(item["cases"]) * 3 // 4)]
    if len(item["cases"]) < int(item.get("case_total", 0)):
        item["explanation"].append(
            f"Only {len(item['cases'])} of {item['case_total']} recommended cases could be stored with this "
            "recommendation."
        )


def create_recommendation(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    from .github_files import fetch_changed_files

    pk = project_pk(account_id, project_id)
    req = _validate_request(payload)
    repository = req["repository"]
    pull_number = req["pull_number"]
    commit_sha = req["commit_sha"]
    manual = req["changed_files"]
    explanation: list[str] = []
    base_sha = None
    files: list[str] = []
    complete = False
    source = "none"
    if pull_number is not None or commit_sha:
        fetched = fetch_changed_files(account_id, repository, pull_number=pull_number, commit_sha=commit_sha)
        if fetched.available:
            files = fetched.files
            complete = fetched.complete
            base_sha = fetched.base_sha
            repository = fetched.full_name or repository
            if pull_number is not None:
                source = "github_pull_request"
                commit_sha = commit_sha or (fetched.head_sha.lower() if fetched.head_sha else None)
                explanation.append(
                    f"Changed files came from GitHub pull request {repository}#{pull_number} ({len(files)} files)."
                )
            else:
                source = "github_commit"
                explanation.append(
                    f"Changed files came from GitHub commit {commit_sha[:12]} in {repository} ({len(files)} files)."
                )
            explanation.extend(fetched.notes)
            if not complete:
                explanation.append(UNAVAILABLE_TEXT.replace("was unavailable", "was partial"))
        else:
            explanation.append(UNAVAILABLE_TEXT)
            if fetched.reason:
                explanation.append(f"Reason: {fetched.reason}")
            if manual is not None:
                files, source = manual, "manual"
                explanation.append(
                    f"The {len(files)} manually provided changed files were used instead; "
                    "they were not verified against GitHub."
                )
    elif manual is not None:
        files, source, complete = manual, "manual", True
        explanation.append(
            f"Changed files were provided manually ({len(files)} files); they were not verified against GitHub."
        )
    if source == "none" and not files:
        complete = False
    if source == "manual" and not files:
        complete = False
        if UNAVAILABLE_TEXT not in explanation:
            explanation.append(UNAVAILABLE_TEXT)

    matched, cases, lines, _stats = compute_recommendation(pk, repository, files)
    explanation.extend(lines)
    explanation.append("Recommendations come from deterministic rule and path matching; review them before approving.")
    rec_id = new_id("recommendation")
    at = now_iso()
    item: dict[str, Any] = {
        "pk": pk,
        "sk": _rec_sk(rec_id),
        "account_id": account_id,
        "project_id": project_id,
        "recommendation_id": rec_id,
        "repository": repository,
        "pull_number": pull_number,
        "commit_sha": commit_sha,
        "base_sha": base_sha,
        "changed_files": files,
        "changed_files_total": len(files),
        "changed_files_source": source,
        "coverage_complete": complete,
        "explanation": explanation,
        "matched_rule_ids": matched,
        "cases": cases,
        "case_total": len(cases),
        "status": "proposed",
        "created_at": at,
        "created_by": actor,
    }
    _fit_item(item)
    item = {k: v for k, v in item.items() if v is not None}
    db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(sk)")
    record_activity(
        account_id,
        type="qa.regression_recommended",
        title=f"Regression recommendation: {len(cases)} cases",
        summary=explanation[0][:300] if explanation else None,
        project_ids=[project_id],
        actor=actor,
        details={
            "recommendation_id": rec_id,
            "case_count": len(cases),
            "matched_rules": len(matched),
            "coverage_complete": complete,
            "source": source,
        },
    )
    return public_recommendation(item)


def get_recommendation(account_id: str, project_id: str, rec_id: str) -> dict[str, Any]:
    pk = project_pk(account_id, project_id)
    check_id("recommendation", rec_id, "Recommendation")
    return public_recommendation(must_get(pk, _rec_sk(rec_id), "Recommendation"))


def list_recommendations(
    account_id: str, project_id: str, params: dict[str, str]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    pk = project_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=20, maximum=50)
    items, cursor = query_page(pk, RREC, limit=limit, cursor=params.get("cursor"), kind="rrec", forward=False)
    out = []
    for item in items:
        rec = public_recommendation(item)
        # List view keeps responses small; the detail route returns the full lists.
        rec["changed_files_total"] = int(rec.get("changed_files_total", len(rec["changed_files"])))
        rec["case_total"] = int(rec.get("case_total", len(rec["cases"])))
        rec["changed_files"] = rec["changed_files"][:LIST_PREVIEW]
        rec["cases"] = rec["cases"][:LIST_PREVIEW]
        out.append(rec)
    return out, {"limit": limit, "next_cursor": cursor}


# ---------------------------------------------------------------- decision


def _default_plan_name(rec: dict[str, Any]) -> str:
    if rec.get("repository") and rec.get("pull_number"):
        return f"Regression: {rec['repository']}#{int(rec['pull_number'])}"
    if rec.get("commit_sha"):
        repo = f"{rec['repository']} " if rec.get("repository") else ""
        return f"Regression: {repo}{str(rec['commit_sha'])[:12]}"
    return f"Regression: {str(rec.get('created_at', ''))[:10]}"


def _create_plan(
    account_id: str, project_id: str, rec: dict[str, Any], name: str, case_ids: list[str], actor: str
) -> str:
    """Create the TestPlan through the plans module (PLAN# + PLANCASE# items, audited, activity)."""
    from . import plans

    plan = plans.create_plan_from_recommendation(
        account_id, project_id, name=name, case_ids=case_ids, recommendation=rec, actor=actor
    )
    return plan["plan_id"]


def _delete_plan(pk: str, plan_id: str) -> None:
    table = db.platform_table()
    for link in load_all(pk, f"{PLANCASE}{plan_id}#"):
        table.delete_item(Key={"pk": pk, "sk": link["sk"]})
    table.delete_item(Key={"pk": pk, "sk": f"{PLAN}{plan_id}"})


def decide_recommendation(account_id: str, project_id: str, rec_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = project_pk(account_id, project_id)
    check_id("recommendation", rec_id, "Recommendation")
    payload = body_object(payload)
    issues = Issues()
    for key in payload:
        if key not in DECISION_FIELDS:
            issues.add(str(key)[:64], "unknown field")
    decision = common.choice(payload, "decision", ("approve", "reject"), issues, required=True)
    plan_name = text(payload, "plan_name", 120, issues)
    note = text(payload, "note", 2000, issues, multiline=True)
    subset = string_list(payload, "case_ids", issues, max_items=MAX_RECOMMENDED_CASES, max_length=40)
    issues.raise_if_any()
    rec = must_get(pk, _rec_sk(rec_id), "Recommendation", consistent=True)
    if rec.get("status") != "proposed":
        raise conflict("This recommendation has already been decided.", "recommendation_decided")

    plan_id = None
    case_ids: list[str] = []
    if decision == "approve":
        recommended = [c["case_id"] for c in rec.get("cases") or []]
        if subset is not None:
            outside = [cid for cid in subset if cid not in recommended]
            for cid in outside[:20]:
                issues.add(f"case_ids[{subset.index(cid)}]", "is not part of this recommendation")
            issues.raise_if_any()
            case_ids = subset
        else:
            case_ids = recommended
        live = {c["case_id"] for c in load_all(pk, CASE) if c.get("status", "active") == "active"}
        case_ids = [cid for cid in case_ids if cid in live]
        if not case_ids:
            issues.add("case_ids", "no active recommended cases to put in a plan")
            issues.raise_if_any()
        plan_id = _create_plan(account_id, project_id, rec, plan_name or _default_plan_name(rec), case_ids, actor)

    at = now_iso()
    sets = {"status": "approved" if decision == "approve" else "rejected", "decided_by": actor, "decided_at": at}
    if plan_id:
        sets["plan_id"] = plan_id
    if note:
        sets["decision_note"] = note
    names = {f"#k{i}": k for i, k in enumerate(sets)}
    vals: dict[str, Any] = {f":v{i}": v for i, v in enumerate(sets.values())}
    vals[":proposed"] = "proposed"
    try:
        db.platform_table().update_item(
            Key={"pk": pk, "sk": _rec_sk(rec_id)},
            UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(sets))),
            ConditionExpression="#st = :proposed",
            ExpressionAttributeNames={**names, "#st": "status"},
            ExpressionAttributeValues=vals,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            if plan_id:
                _delete_plan(pk, plan_id)  # lost a race with another decision: undo our plan
            raise conflict("This recommendation has already been decided.", "recommendation_decided") from exc
        raise
    details: dict[str, Any] = {"project_id": project_id}
    if plan_id:
        details.update(plan_id=plan_id, case_count=len(case_ids))
    record_audit(
        account_id,
        actor,
        "qa.regression_approved" if decision == "approve" else "qa.regression_rejected",
        "regression_recommendation",
        rec_id,
        details,
    )
    return public_recommendation(must_get(pk, _rec_sk(rec_id), "Recommendation", consistent=True))


# ---------------------------------------------------------------- routes

BASE = "/v1/qa/projects/{projectId}/regression"


def _list_rules_route(ctx):
    return ok({"items": list_rules(ctx.account_id, ctx.path("projectId"))})


def _create_rule_route(ctx):
    ctx.require_active()
    return ok(create_rule(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor), status=201)


def _update_rule_route(ctx):
    ctx.require_active()
    return ok(update_rule(ctx.account_id, ctx.path("projectId"), ctx.path("ruleId"), ctx.json_body(), ctx.actor))


def _delete_rule_route(ctx):
    ctx.require_active()
    return ok(
        delete_rule(
            ctx.account_id, ctx.path("projectId"), ctx.path("ruleId"), ctx.actor, ctx.params.get("expected_version")
        )
    )


def _list_recs_route(ctx):
    items, pagination = list_recommendations(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def _create_rec_route(ctx):
    ctx.require_active()
    body = ctx.json_body(max_bytes=1024 * 1024)
    return ok(create_recommendation(ctx.account_id, ctx.path("projectId"), body, ctx.actor), status=201)


def _get_rec_route(ctx):
    return ok(get_recommendation(ctx.account_id, ctx.path("projectId"), ctx.path("recId")))


def _decide_route(ctx):
    ctx.require_active()
    return ok(
        decide_recommendation(ctx.account_id, ctx.path("projectId"), ctx.path("recId"), ctx.json_body(), ctx.actor)
    )


ROUTES: dict = {
    f"GET {BASE}/rules": _list_rules_route,
    f"POST {BASE}/rules": _create_rule_route,
    f"PATCH {BASE}/rules/{{ruleId}}": _update_rule_route,
    f"DELETE {BASE}/rules/{{ruleId}}": _delete_rule_route,
    f"GET {BASE}/recommendations": _list_recs_route,
    f"POST {BASE}/recommendations": _create_rec_route,
    f"GET {BASE}/recommendations/{{recId}}": _get_rec_route,
    f"POST {BASE}/recommendations/{{recId}}/decision": _decide_route,
}
