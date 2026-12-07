"""QA Manager: test cases with immutable versions, import and export.

Storage: ``CASE#<case_id>`` is the current head (``current_version`` = latest
content version, ``version`` = optimistic-concurrency counter) and
``CASEV#<case_id>#<n:06d>`` are immutable content snapshots. Every create
writes the head and version 1 in one transaction; an update that changes a
content field (see ``CONTENT_FIELDS``) writes a new snapshot and bumps
``current_version`` in one transaction guarded by the head's ``version``.
Metadata/requirements/links-only changes bump ``version`` only.

The runs module maintains ``latest_result``/``latest_result_at``/
``latest_run_id``/``latest_commit_sha``/``latest_environment`` on the head.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_audit
from shared.errors import ApiError, bad_request, conflict, not_found, validation_error
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.responses import ok
from shared.timeutil import now_iso

from . import common
from .common import Issues
from .keys import CASE, CASEV, version_sk
from .settings import plain

CONTENT_FIELDS = (
    "title",
    "description",
    "preconditions",
    "steps",
    "expected_result",
    "priority",
    "test_type",
    "feature",
    "tags",
)
OTHER_FIELDS = (
    "estimated_minutes",
    "requirements",
    "github_issues",
    "repositories",
    "source_paths",
    "automated_test_id",
    "metadata",
)
INPUT_FIELDS = set(CONTENT_FIELDS) | set(OTHER_FIELDS) | {"change_note", "expected_version"}
CASE_STATUSES = ("active", "archived")
MAX_STEPS = 100
MAX_IMPORT_ROWS = 1000
MAX_IMPORT_BYTES = 1_048_576
MAX_ROW_ERRORS = 200
GITHUB_ISSUE_RE = re.compile(
    r"^(?:[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}#[0-9]{1,10}"
    r"|https://github\.com/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/issues/[0-9]{1,10})$"
)
CSV_COLUMNS = (
    "case_id",
    "title",
    "description",
    "feature",
    "preconditions",
    "steps",
    "expected_result",
    "priority",
    "test_type",
    "estimated_minutes",
    "tags",
    "requirements",
    "github_issues",
    "repositories",
    "source_paths",
    "automated_test_id",
)
LIST_COLUMNS = ("tags", "requirements", "github_issues", "repositories", "source_paths")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
PRIORITY_RANK = {p: i for i, p in enumerate(common.PRIORITIES)}


# ---------------------------------------------------------------- validation


def _steps(value: Any, issues: Issues) -> list[dict[str, Any]] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > MAX_STEPS:
        issues.add("steps", f"must be a list of at most {MAX_STEPS} steps")
        return None
    out: list[dict[str, Any]] = []
    for idx, step in enumerate(value):
        if not isinstance(step, dict):
            issues.add(f"steps[{idx}]", "must be an object with an instruction")
            continue
        unknown = set(step) - {"index", "instruction", "expected_result"}
        if unknown:
            issues.add(f"steps[{idx}].{sorted(unknown)[0]}", "unknown field")
            continue
        local = Issues()
        instruction = common.text(step, "instruction", 2000, local, required=True, multiline=True)
        expected = common.text(step, "expected_result", 2000, local, multiline=True)
        for entry in local:
            issues.add(f"steps[{idx}].{entry['field']}", entry["issue"])
        if local:
            continue
        entry: dict[str, Any] = {"index": len(out) + 1, "instruction": instruction}
        if expected:
            entry["expected_result"] = expected
        out.append(entry)
    return out


def validate_case(payload: Any, *, creating: bool, extra_allowed: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Validate a TestCaseInput. Returns only the fields present (``None`` = clear)."""
    issues = Issues()
    out = _validate_into(payload, issues, creating=creating, extra_allowed=extra_allowed)
    issues.raise_if_any()
    return out


def _validate_into(payload: Any, issues: Issues, *, creating: bool, extra_allowed=frozenset()) -> dict[str, Any]:
    if not isinstance(payload, dict):
        issues.add("body", "must be a JSON object")
        return {}
    for key in payload:
        if key not in INPUT_FIELDS and key not in extra_allowed:
            issues.add(str(key)[:64], "unknown field")
    out: dict[str, Any] = {}

    def present(name: str) -> bool:
        return name in payload

    if creating or present("title"):
        out["title"] = common.text(payload, "title", 200, issues, required=True)
    for name, limit, multiline in (
        ("description", 5000, True),
        ("preconditions", 5000, True),
        ("expected_result", 2000, True),
        ("feature", 200, False),
        ("automated_test_id", 500, False),
    ):
        if present(name):
            out[name] = common.text(payload, name, limit, issues, multiline=multiline)
    if creating or present("priority"):
        out["priority"] = common.choice(
            payload, "priority", common.PRIORITIES, issues, default="medium" if creating else None
        )
        if not creating and payload.get("priority") in (None, ""):
            issues.add("priority", "must be one of: " + ", ".join(common.PRIORITIES))
    if creating or present("test_type"):
        out["test_type"] = common.choice(
            payload, "test_type", common.TEST_TYPES, issues, default="manual" if creating else None
        )
        if not creating and payload.get("test_type") in (None, ""):
            issues.add("test_type", "must be one of: " + ", ".join(common.TEST_TYPES))
    if creating or present("steps"):
        out["steps"] = _steps(payload.get("steps"), issues) or []
    if present("estimated_minutes"):
        out["estimated_minutes"] = common.integer(payload, "estimated_minutes", issues, minimum=0, maximum=10000)
    lists = {
        "tags": {"max_items": 30, "max_length": 64, "pattern": common.TAG_RE},
        "requirements": {"max_items": 50, "max_length": 200},
        "github_issues": {"max_items": 50, "max_length": 300, "pattern": GITHUB_ISSUE_RE},
        "repositories": {"max_items": 20, "max_length": 201, "pattern": common.REPO_FULL_NAME_RE},
        "source_paths": {"max_items": 50, "max_length": 300, "pattern": common.PATH_PATTERN_RE},
    }
    for name, opts in lists.items():
        if creating or present(name):
            if payload.get(name) is None:
                out[name] = []
            else:
                out[name] = common.string_list(payload, name, issues, **opts) or []
    if present("metadata"):
        out["metadata"] = common.metadata(payload.get("metadata"), issues) or {}
    if present("change_note"):
        out["change_note"] = common.text(payload, "change_note", 500, issues)
    if present("expected_version"):
        out["expected_version"] = common.expected_version(payload, issues)
    return out


# ---------------------------------------------------------------- serialization


def public_case(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        "case_id": item["case_id"],
        "project_id": item.get("project_id"),
        "title": item.get("title"),
        "description": item.get("description"),
        "feature": item.get("feature"),
        "preconditions": item.get("preconditions"),
        "priority": item.get("priority", "medium"),
        "test_type": item.get("test_type", "manual"),
        "tags": list(item.get("tags") or []),
        "steps": plain(item.get("steps") or []),
        "expected_result": item.get("expected_result"),
        "estimated_minutes": plain(item.get("estimated_minutes")),
        "requirements": list(item.get("requirements") or []),
        "github_issues": list(item.get("github_issues") or []),
        "repositories": list(item.get("repositories") or []),
        "source_paths": list(item.get("source_paths") or []),
        "automated_test_id": item.get("automated_test_id"),
        "metadata": dict(item.get("metadata") or {}),
        "current_version": int(item.get("current_version", 1)),
        "status": item.get("status", "active"),
        "version": int(item.get("version", 1)),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
        "created_by": item.get("created_by"),
    }
    return {k: v for k, v in out.items() if v is not None}


def case_summary(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        "case_id": item["case_id"],
        "title": item.get("title"),
        "feature": item.get("feature"),
        "priority": item.get("priority", "medium"),
        "test_type": item.get("test_type", "manual"),
        "tags": list(item.get("tags") or []),
        "current_version": int(item.get("current_version", 1)),
        "status": item.get("status", "active"),
        "updated_at": item.get("updated_at"),
    }
    return {k: v for k, v in out.items() if v is not None}


def public_version(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        "case_id": item["case_id"],
        "version": int(item["version"]),
        "title": item.get("title"),
        "description": item.get("description"),
        "preconditions": item.get("preconditions"),
        "steps": plain(item.get("steps") or []),
        "expected_result": item.get("expected_result"),
        "priority": item.get("priority", "medium"),
        "test_type": item.get("test_type", "manual"),
        "feature": item.get("feature"),
        "tags": list(item.get("tags") or []),
        "change_note": item.get("change_note"),
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
    }
    return {k: v for k, v in out.items() if v is not None}


def _snapshot(
    pk: str, account_id: str, project_id: str, case_id: str, version: int, content: dict, actor: str, at: str
):
    item = {
        "pk": pk,
        "sk": version_sk(case_id, version),
        "account_id": account_id,
        "project_id": project_id,
        "case_id": case_id,
        "version": version,
        "created_at": at,
        "created_by": actor[:200],
    }
    for name in (*CONTENT_FIELDS, "change_note"):
        value = content.get(name)
        if value not in (None, ""):
            item[name] = value
    return item


# ---------------------------------------------------------------- reads


def get_case_item(account_id: str, pk: str, case_id: str, *, consistent: bool = False) -> dict[str, Any]:
    common.check_id("case", case_id, "Test case")
    item = common.get_item(pk, f"{CASE}{case_id}", consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Test case not found.")
    return item


def get_version_item(pk: str, case_id: str, version: int) -> dict[str, Any] | None:
    return common.get_item(pk, version_sk(case_id, version))


def load_cases(account_id: str, pk: str) -> list[dict[str, Any]]:
    return [i for i in common.load_all(pk, CASE) if i.get("account_id") == account_id]


SORTS = {
    "title": (lambda c: ((c.get("title") or "").lower(), c["case_id"]), False),
    "updated": (lambda c: (c.get("updated_at") or "", c["case_id"]), True),
    "created": (lambda c: (c.get("created_at") or "", c["case_id"]), True),
    "priority": (lambda c: (PRIORITY_RANK.get(c.get("priority", "medium"), 9), (c.get("title") or "").lower()), False),
}


def list_cases(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    pk = common.project_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=50, maximum=200)
    issues = Issues()
    status = params.get("status") or "active"
    if status not in (*CASE_STATUSES, "all"):
        issues.add("status", "must be one of: active, archived, all")
    test_type = common.choice(params, "test_type", common.TEST_TYPES, issues)
    priority = common.choice(params, "priority", common.PRIORITIES, issues)
    sort = params.get("sort") or "updated"
    if sort not in SORTS:
        issues.add("sort", "must be one of: " + ", ".join(SORTS))
    q = (params.get("q") or "").strip().lower()[:200]
    tag = (params.get("tag") or "").strip().lower()[:64]
    feature = (params.get("feature") or "").strip().lower()[:200]
    issues.raise_if_any()

    items = load_cases(account_id, pk)

    def match(c: dict[str, Any]) -> bool:
        if status != "all" and c.get("status", "active") != status:
            return False
        if test_type and c.get("test_type") != test_type:
            return False
        if priority and c.get("priority") != priority:
            return False
        if tag and tag not in [t.lower() for t in c.get("tags") or []]:
            return False
        if feature and (c.get("feature") or "").lower() != feature:
            return False
        if q:
            hay = " ".join([c.get("title") or "", c.get("description") or "", " ".join(c.get("tags") or [])]).lower()
            if q not in hay:
                return False
        return True

    filtered = [c for c in items if match(c)]
    key, reverse = SORTS[sort]
    filtered.sort(key=key, reverse=reverse)
    offset = decode_offset_cursor(params.get("cursor"), len(filtered))
    page = filtered[offset : offset + limit]
    next_cursor = encode_cursor("off", offset + limit) if offset + limit < len(filtered) else None
    return [public_case(c) for c in page], {"limit": limit, "next_cursor": next_cursor}


# ---------------------------------------------------------------- writes


def _content_of(item: dict[str, Any]) -> dict[str, Any]:
    return {name: plain(item.get(name)) for name in CONTENT_FIELDS}


def _normalized(value: Any) -> Any:
    if value in (None, "", [], {}):
        return None
    return plain(value)


def create_case_item(account_id: str, project_id: str, pk: str, fields: dict[str, Any], actor: str) -> dict[str, Any]:
    case_id = common.new_id("case")
    at = now_iso()
    fields = dict(fields)
    fields.pop("expected_version", None)
    change_note = fields.pop("change_note", None)
    head: dict[str, Any] = {
        "pk": pk,
        "sk": f"{CASE}{case_id}",
        "account_id": account_id,
        "project_id": project_id,
        "case_id": case_id,
        "status": "active",
        "current_version": 1,
        "version": 1,
        "created_at": at,
        "updated_at": at,
        "created_by": actor[:200],
    }
    for name, value in fields.items():
        if value is not None and value != "":
            head[name] = value
    snapshot = _snapshot(pk, account_id, project_id, case_id, 1, {**fields, "change_note": change_note}, actor, at)
    table = common.table_name()
    common.transact(
        [
            {"Put": {"TableName": table, "Item": common.attr(head), "ConditionExpression": "attribute_not_exists(sk)"}},
            {
                "Put": {
                    "TableName": table,
                    "Item": common.attr(snapshot),
                    "ConditionExpression": "attribute_not_exists(sk)",
                }
            },
        ]
    )
    return head


def update_case_item(
    account_id: str, project_id: str, pk: str, current: dict[str, Any], fields: dict[str, Any], actor: str
) -> tuple[dict[str, Any], bool]:
    """Apply validated changes. Returns (new head, changed?)."""
    case_id = current["case_id"]
    fields = dict(fields)
    expected = fields.pop("expected_version", None)
    change_note = fields.pop("change_note", None)
    version = common.check_expected(current, expected, "test case")
    if current.get("status") == "archived":
        raise conflict("Archived test cases cannot be edited.", "case_archived")
    changed = {k: v for k, v in fields.items() if _normalized(v) != _normalized(current.get(k))}
    if not changed:
        return current, False
    at = now_iso()
    content_changed = any(k in CONTENT_FIELDS for k in changed)
    sets: dict[str, Any] = {"updated_at": at, "updated_by": actor[:200]}
    removes: list[str] = []
    for key, value in changed.items():
        if value is None or value == "":
            removes.append(key)
        else:
            sets[key] = value
    if not content_changed:
        common.versioned_update(
            pk, f"{CASE}{case_id}", current_version=version, sets=sets, removes=removes, label="test case"
        )
    else:
        new_content_version = int(current.get("current_version", 1)) + 1
        sets["current_version"] = new_content_version
        content = {**_content_of(current), **{k: v for k, v in changed.items() if k in CONTENT_FIELDS}}
        content["change_note"] = change_note
        snapshot = _snapshot(pk, account_id, project_id, case_id, new_content_version, content, actor, at)
        names: dict[str, str] = {}
        vals: dict[str, Any] = {":v": version, ":next": version + 1}
        parts = ["version = :next"]
        for idx, (key, value) in enumerate(sets.items()):
            names[f"#s{idx}"] = key
            vals[f":s{idx}"] = value
            parts.append(f"#s{idx} = :s{idx}")
        expression = "SET " + ", ".join(parts)
        if removes:
            for idx, key in enumerate(removes):
                names[f"#r{idx}"] = key
            expression += " REMOVE " + ", ".join(f"#r{idx}" for idx in range(len(removes)))
        table = common.table_name()
        try:
            common.transact(
                [
                    {
                        "Update": {
                            "TableName": table,
                            "Key": common.values({"pk": pk, "sk": f"{CASE}{case_id}"}),
                            "UpdateExpression": expression,
                            "ConditionExpression": "attribute_exists(sk) AND version = :v",
                            "ExpressionAttributeNames": names,
                            "ExpressionAttributeValues": common.values(vals),
                        }
                    },
                    {
                        "Put": {
                            "TableName": table,
                            "Item": common.attr(snapshot),
                            "ConditionExpression": "attribute_not_exists(sk)",
                        }
                    },
                ]
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                raise conflict(
                    "The test case was changed by someone else. Reload and try again.", "version_conflict"
                ) from exc
            raise
    return get_case_item(account_id, pk, case_id, consistent=True), True


def create_case(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    fields = validate_case(payload, creating=True)
    return public_case(create_case_item(account_id, project_id, pk, fields, actor))


def update_case(account_id: str, project_id: str, case_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    current = get_case_item(account_id, pk, case_id, consistent=True)
    fields = validate_case(payload, creating=False)
    head, _ = update_case_item(account_id, project_id, pk, current, fields, actor)
    return public_case(head)


def archive_case(account_id: str, project_id: str, case_id: str, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    current = get_case_item(account_id, pk, case_id, consistent=True)
    if current.get("status") == "archived":
        return public_case(current)
    at = now_iso()
    common.versioned_update(
        pk,
        f"{CASE}{case_id}",
        current_version=int(current.get("version", 1)),
        sets={"status": "archived", "archived_at": at, "updated_at": at, "updated_by": actor[:200]},
        label="test case",
    )
    record_audit(account_id, actor, "qa.case_archived", "qa_case", case_id, {"project_id": project_id})
    return public_case(get_case_item(account_id, pk, case_id, consistent=True))


def list_versions(account_id: str, project_id: str, case_id: str) -> list[dict[str, Any]]:
    pk = common.project_pk(account_id, project_id)
    get_case_item(account_id, pk, case_id)
    items = [i for i in common.load_all(pk, f"{CASEV}{case_id}#", forward=False) if i.get("account_id") == account_id]
    return [public_version(i) for i in items]


def get_version(account_id: str, project_id: str, case_id: str, raw_version: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    get_case_item(account_id, pk, case_id)
    if not isinstance(raw_version, str) or not raw_version.isdigit() or len(raw_version) > 6 or int(raw_version) < 1:
        raise not_found("Test case version not found.")
    item = get_version_item(pk, case_id, int(raw_version))
    if not item or item.get("account_id") != account_id:
        raise not_found("Test case version not found.")
    return public_version(item)


# ---------------------------------------------------------------- import / export


def _unescape_cell(value: str) -> str:
    if len(value) > 1 and value[0] == "'" and value[1] in FORMULA_PREFIXES:
        return value[1:]
    return value


def _parse_csv_steps(raw: str) -> Any:
    raw = raw.strip()
    if raw.startswith("["):
        try:
            data = json.loads(raw)
        except ValueError:
            return raw  # rejected by validation below
        if isinstance(data, list):
            return [{"instruction": s} if isinstance(s, str) else s for s in data]
        return raw
    steps = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        instruction, sep, expected = line.partition("=>")
        step = {"instruction": instruction.strip()}
        if sep and expected.strip():
            step["expected_result"] = expected.strip()
        steps.append(step)
    return steps


def _csv_rows(content: str) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise validation_error([{"field": "content", "issue": "CSV must have a header row"}])
    headers = [(h or "").strip().lower() for h in reader.fieldnames]
    if "title" not in headers and "case_id" not in headers:
        raise validation_error([{"field": "content", "issue": "CSV header must include a title column"}])
    rows: list[dict[str, Any]] = []
    for record in reader:
        if len(rows) > MAX_IMPORT_ROWS:
            break
        row: dict[str, Any] = {}
        for header, value in zip(headers, [record.get(h) for h in reader.fieldnames], strict=False):
            if header not in CSV_COLUMNS or value is None:
                continue
            value = _unescape_cell(value)
            if value.strip() == "":
                continue
            if header == "steps":
                row["steps"] = _parse_csv_steps(value)
            elif header in LIST_COLUMNS:
                row[header] = [v.strip() for v in value.split(";") if v.strip()]
            elif header == "estimated_minutes":
                row[header] = int(value) if value.strip().isdigit() else value
            else:
                row[header] = value
        rows.append(row)
    return rows


def import_cases(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    payload = common.body_object(payload)
    issues = Issues()
    fmt = common.choice(payload, "format", ("json", "csv"), issues, required=True)
    content = payload.get("content")
    if not isinstance(content, str) or not content.strip():
        issues.add("content", "must be a non-empty string")
    for key in payload:
        if key not in ("format", "content"):
            issues.add(str(key)[:64], "unknown field")
    issues.raise_if_any()

    if fmt == "json":
        try:
            data = json.loads(content)
        except ValueError as exc:
            raise validation_error([{"field": "content", "issue": "is not valid JSON"}]) from exc
        if isinstance(data, dict) and isinstance(data.get("cases"), list):
            data = data["cases"]
        if not isinstance(data, list):
            raise validation_error([{"field": "content", "issue": 'must be an array of cases or {"cases": [...]}'}])
        rows = data
    else:
        try:
            rows = _csv_rows(content)
        except csv.Error as exc:
            raise validation_error([{"field": "content", "issue": "is not valid CSV"}]) from exc
    if len(rows) > MAX_IMPORT_ROWS:
        raise validation_error([{"field": "content", "issue": f"must contain at most {MAX_IMPORT_ROWS} cases"}])

    result: dict[str, Any] = {"created": 0, "updated": 0, "skipped": 0, "errors": [], "case_ids": []}

    def row_error(row: int, issue: str, field: str | None = None) -> None:
        result["skipped"] += 1
        if len(result["errors"]) < MAX_ROW_ERRORS:
            entry: dict[str, Any] = {"row": row, "issue": issue}
            if field:
                entry["field"] = field
            result["errors"].append(entry)

    for number, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            row_error(number, "must be an object")
            continue
        row = dict(row)
        case_id = row.pop("case_id", None)
        row.pop("expected_version", None)
        local = Issues()
        fields = _validate_into(row, local, creating=case_id is None)
        if local:
            first = local[0]
            row_error(number, first["issue"], first["field"])
            continue
        try:
            if case_id is None:
                head = create_case_item(account_id, project_id, pk, fields, actor)
                result["created"] += 1
                result["case_ids"].append(head["case_id"])
            else:
                if not common.is_id("case", case_id):
                    row_error(number, "test case not found", "case_id")
                    continue
                current = get_case_item(account_id, pk, case_id, consistent=True)
                head, changed = update_case_item(account_id, project_id, pk, current, fields, actor)
                if changed:
                    result["updated"] += 1
                    result["case_ids"].append(case_id)
                else:
                    result["skipped"] += 1
        except ApiError as exc:  # one bad row must not abort the import
            row_error(number, exc.message, "case_id" if case_id else None)
    record_audit(
        account_id,
        actor,
        "qa.cases_imported",
        "qa_project",
        project_id,
        {
            "format": fmt,
            "rows": len(rows),
            "created": result["created"],
            "updated": result["updated"],
            "skipped": result["skipped"],
        },
    )
    return result


def _escape_cell(value: str) -> str:
    if value and value[0] in FORMULA_PREFIXES:
        return "'" + value
    return value


def _export_record(case: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"case_id": case["case_id"]}
    for name in CONTENT_FIELDS + OTHER_FIELDS:
        value = case.get(name)
        if name == "steps":
            value = [{k: v for k, v in s.items() if k != "index"} for s in value or []]
        if value not in (None, "", [], {}) or name in ("steps", "tags"):
            out[name] = value
    return out


def _steps_cell(steps: list[dict[str, Any]]) -> str:
    if any(
        "\n" in s.get("instruction", "") or "=>" in s.get("instruction", "") or "\n" in s.get("expected_result", "")
        for s in steps
    ):
        return json.dumps(steps, ensure_ascii=False)
    lines = []
    for s in steps:
        line = s["instruction"]
        if s.get("expected_result"):
            line += " => " + s["expected_result"]
        lines.append(line)
    return "\n".join(lines)


def export_cases(account_id: str, project_id: str, fmt: str | None) -> dict[str, Any]:
    pk = common.project_pk(account_id, project_id)
    fmt = fmt or "json"
    if fmt not in ("json", "csv"):
        raise bad_request("format must be json or csv.", "invalid_format")
    cases = [public_case(c) for c in load_cases(account_id, pk) if c.get("status", "active") == "active"]
    cases.sort(key=lambda c: ((c.get("title") or "").lower(), c["case_id"]))
    records = [_export_record(c) for c in cases]
    if fmt == "json":
        content = json.dumps({"cases": records}, ensure_ascii=False, indent=2)
    else:
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for record in records:
            row = []
            for column in CSV_COLUMNS:
                value = record.get(column)
                if value is None:
                    cell = ""
                elif column == "steps":
                    cell = _steps_cell(value)
                elif column in LIST_COLUMNS:
                    cell = ";".join(value)
                else:
                    cell = str(value)
                row.append(_escape_cell(cell))
            writer.writerow(row)
        content = buffer.getvalue()
    return {"format": fmt, "filename": f"test-cases-{project_id}.{fmt}", "content": content, "count": len(records)}


# ---------------------------------------------------------------- routes


def list_cases_route(ctx):
    items, pagination = list_cases(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_case_route(ctx):
    ctx.require_active()
    return ok(create_case(ctx.account_id, ctx.path("projectId"), ctx.json_body(), ctx.actor), status=201)


def get_case_route(ctx):
    pk = common.project_pk(ctx.account_id, ctx.path("projectId"))
    return ok(public_case(get_case_item(ctx.account_id, pk, ctx.path("caseId"))))


def update_case_route(ctx):
    ctx.require_active()
    return ok(update_case(ctx.account_id, ctx.path("projectId"), ctx.path("caseId"), ctx.json_body(), ctx.actor))


def archive_case_route(ctx):
    ctx.require_active()
    return ok(archive_case(ctx.account_id, ctx.path("projectId"), ctx.path("caseId"), ctx.actor))


def list_versions_route(ctx):
    return ok({"items": list_versions(ctx.account_id, ctx.path("projectId"), ctx.path("caseId"))})


def get_version_route(ctx):
    return ok(get_version(ctx.account_id, ctx.path("projectId"), ctx.path("caseId"), ctx.path("version")))


def import_route(ctx):
    ctx.require_active()
    payload = ctx.json_body(max_bytes=MAX_IMPORT_BYTES)
    return ok(import_cases(ctx.account_id, ctx.path("projectId"), payload, ctx.actor))


def export_route(ctx):
    return ok(export_cases(ctx.account_id, ctx.path("projectId"), ctx.params.get("format")))


ROUTES: dict = {
    "GET /v1/qa/projects/{projectId}/cases": list_cases_route,
    "POST /v1/qa/projects/{projectId}/cases": create_case_route,
    "POST /v1/qa/projects/{projectId}/cases/import": import_route,
    "GET /v1/qa/projects/{projectId}/cases/export": export_route,
    "GET /v1/qa/projects/{projectId}/cases/{caseId}": get_case_route,
    "PATCH /v1/qa/projects/{projectId}/cases/{caseId}": update_case_route,
    "POST /v1/qa/projects/{projectId}/cases/{caseId}/archive": archive_case_route,
    "GET /v1/qa/projects/{projectId}/cases/{caseId}/versions": list_versions_route,
    "GET /v1/qa/projects/{projectId}/cases/{caseId}/versions/{version}": get_version_route,
}
