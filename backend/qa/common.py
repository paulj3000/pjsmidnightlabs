"""Shared building blocks for the QA Manager: enums, ids, validation, paging and concurrency.

Every function takes the *authenticated* account id; partition keys are built
here and never from client input. Pagination cursors carry only a sort-key
position inside the caller's own partition, and are checked against the
expected entity prefix, so a crafted cursor cannot reach other data.
"""

from __future__ import annotations

import re
from typing import Any

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from projects.service import get_project
from shared import db
from shared.config import get_settings
from shared.errors import bad_request, conflict, not_found, validation_error
from shared.ids import ulid
from shared.pagination import decode_cursor, encode_cursor
from shared.validation import BRANCH_RE, METADATA_KEY_RE, PROJECT_ID_RE, _has_disallowed_control

from .keys import qa_partition

# ---------------------------------------------------------------- enums

PLAN_STATUSES = ("draft", "ready", "in_progress", "blocked", "completed", "archived")
PRIORITIES = ("critical", "high", "medium", "low")
TEST_TYPES = (
    "manual",
    "unit",
    "integration",
    "end_to_end",
    "functional",
    "regression",
    "performance",
    "security",
    "accessibility",
    "compatibility",
    "smoke",
    "user_acceptance",
)
RESULTS = ("not_run", "passed", "failed", "blocked", "skipped", "not_applicable")
# Only "passed" ever counts as passing. Skipped/blocked/not_applicable/not_run never do.
PASSING_RESULTS = frozenset({"passed"})
RUN_STATUSES = ("in_progress", "completed", "aborted")
ENVIRONMENTS = ("dev", "staging", "prod")
DEFECT_SEVERITIES = ("critical", "high", "medium", "low", "informational")
DEFECT_STATUSES = (
    "open",
    "triaged",
    "assigned",
    "in_development",
    "ready_for_retest",
    "retesting",
    "verified",
    "closed",
    "reopened",
    "deferred",
    "duplicate",
)
DEFECT_OPEN_STATUSES = frozenset(
    {"open", "triaged", "assigned", "in_development", "ready_for_retest", "retesting", "reopened"}
)
READINESS_STATUSES = ("not_assessed", "in_progress", "blocked", "ready_for_approval", "approved", "rejected")
GATE_TYPES = (
    "manual_plans",
    "automated_suites",
    "github_checks",
    "code_review",
    "defect_threshold",
    "regression",
    "security",
    "performance",
    "owner_approval",
)
GATE_RESULTS = ("passed", "failed", "incomplete", "unknown", "not_applicable")

ID_PREFIXES = {
    "plan": "tpl",
    "case": "tc",
    "run": "trn",
    "defect": "def",
    "evidence": "evd",
    "report": "aqr",
    "rule": "rrl",
    "recommendation": "rrc",
    "release": "rc",
    "assessment": "ras",
    "approval": "apv",
    "upload": "upl",
}
_ID_RES = {kind: re.compile(rf"^{prefix}_[0-9a-z]{{26}}$") for kind, prefix in ID_PREFIXES.items()}
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")
URL_RE = re.compile(r"^https?://[^\s/$.?#][^\s]*$", re.IGNORECASE)
REPO_FULL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
PATH_PATTERN_RE = re.compile(r"^[A-Za-z0-9_.*?/@+\-\[\]{}!,]{1,300}$")

MAX_ITEMS_LOADED = 5000  # hard cap for any in-memory filter/sort over one entity type in one project


def new_id(kind: str) -> str:
    return f"{ID_PREFIXES[kind]}_{ulid().lower()}"


def is_id(kind: str, value: Any) -> bool:
    return isinstance(value, str) and bool(_ID_RES[kind].match(value))


def check_id(kind: str, value: Any, label: str | None = None) -> str:
    """Validate an id from a path; unknown shapes are reported as not found (no oracle)."""
    if not is_id(kind, value):
        raise not_found(f"{label or kind.capitalize()} not found.")
    return value


# ---------------------------------------------------------------- project scoping


def project_pk(account_id: str, project_id: str) -> str:
    """Partition for a project's QA data. Verifies the project belongs to the account."""
    require_project(account_id, project_id)
    return qa_partition(account_id, project_id)


def require_project(account_id: str, project_id: str) -> dict[str, Any]:
    if not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id):
        raise not_found("Project not found.")
    return get_project(account_id, project_id)  # raises not_found for other accounts' projects


# ---------------------------------------------------------------- validation


class Issues(list):
    """Collects field issues; ``raise_if_any`` raises the standard 422."""

    def add(self, field: str, issue: str) -> None:
        self.append({"field": field, "issue": issue})

    def raise_if_any(self) -> None:
        if self:
            raise validation_error(list(self[:50]))


def text(payload: dict, name: str, limit: int, issues: Issues, *, required=False, multiline=False) -> str | None:
    value = payload.get(name)
    if value is None or (value == "" and not required):
        if required:
            issues.add(name, "required")
        return None
    if not isinstance(value, str) or (required and not value.strip()):
        issues.add(name, "must be a non-empty string" if required else "must be a string")
        return None
    out = value.strip()
    if len(out) > limit:
        issues.add(name, f"must be at most {limit} characters")
        return None
    if _has_disallowed_control(out, allow_newlines=multiline):
        issues.add(name, "must not contain control characters")
        return None
    return out


def choice(payload: dict, name: str, allowed: tuple[str, ...], issues: Issues, *, required=False, default=None):
    value = payload.get(name)
    if value is None or value == "":
        if required and default is None:
            issues.add(name, "required")
        return default
    if value not in allowed:
        issues.add(name, "must be one of: " + ", ".join(allowed))
        return None
    return value


def integer(payload: dict, name: str, issues: Issues, *, minimum=0, maximum=10**9) -> int | None:
    value = payload.get(name)
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or value > maximum:
        issues.add(name, f"must be an integer between {minimum} and {maximum}")
        return None
    return value


def url(payload: dict, name: str, issues: Issues) -> str | None:
    value = payload.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 2048 or not URL_RE.match(value.strip()):
        issues.add(name, "must be an http(s) URL")
        return None
    return value.strip()


def branch(payload: dict, name: str, issues: Issues) -> str | None:
    value = payload.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not BRANCH_RE.match(value.strip()):
        issues.add(name, "must be a valid branch name")
        return None
    return value.strip()


def sha(payload: dict, name: str, issues: Issues, *, required=False) -> str | None:
    value = payload.get(name)
    if value is None or value == "":
        if required:
            issues.add(name, "required")
        return None
    if not isinstance(value, str) or not SHA_RE.match(value.strip().lower()):
        issues.add(name, "must be a hex commit SHA (7-40 characters)")
        return None
    return value.strip().lower()


def string_list(
    payload: dict,
    name: str,
    issues: Issues,
    *,
    max_items: int = 50,
    max_length: int = 200,
    pattern: re.Pattern[str] | None = None,
) -> list[str] | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > max_items:
        issues.add(name, f"must be a list of at most {max_items} strings")
        return None
    out: list[str] = []
    for idx, entry in enumerate(value):
        if not isinstance(entry, str) or not entry.strip() or len(entry.strip()) > max_length:
            issues.add(f"{name}[{idx}]", f"must be a non-empty string of at most {max_length} characters")
            return None
        entry = entry.strip()
        if _has_disallowed_control(entry, allow_newlines=False) or (pattern and not pattern.match(entry)):
            issues.add(f"{name}[{idx}]", "has an invalid format")
            return None
        if entry not in out:
            out.append(entry)
    return out


def metadata(value: Any, issues: Issues, name: str = "metadata") -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.add(name, "must be an object of key/value pairs")
        return None
    if len(value) > 50:
        issues.add(name, "must have at most 50 keys")
        return None
    out: dict[str, str] = {}
    for key, val in value.items():
        if not isinstance(key, str) or not METADATA_KEY_RE.match(key):
            issues.add(f"{name}.{str(key)[:32]}", "keys must be 1-64 of A-Z a-z 0-9 _ . -")
            return None
        if isinstance(val, bool) or not isinstance(val, str | int | float) or len(str(val)) > 500:
            issues.add(f"{name}.{key}", "values must be strings or numbers (max 500 chars)")
            return None
        if _has_disallowed_control(str(val), allow_newlines=False):
            issues.add(f"{name}.{key}", "must not contain control characters")
            return None
        out[key] = str(val)
    return out


def expected_version(payload: dict, issues: Issues) -> int | None:
    value = payload.get("expected_version")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        issues.add("expected_version", "must be a positive integer")
        return None
    return value


def body_object(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise bad_request("Request body must be a JSON object.", "invalid_body")
    return payload


# ---------------------------------------------------------------- DynamoDB helpers

_ser = TypeSerializer()


def attr(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in item.items() if v is not None}


def values(vals: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in vals.items()}


def clean(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """Strip storage keys before returning an item to a client."""
    if item is None:
        return None
    return {k: v for k, v in item.items() if k not in {"pk", "sk", "gsi1pk", "gsi1sk", "account_id", "expires_at"}}


def get_item(pk: str, sk: str, *, consistent: bool = False) -> dict[str, Any] | None:
    return db.platform_table().get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=consistent).get("Item")


def must_get(pk: str, sk: str, label: str, *, consistent: bool = False) -> dict[str, Any]:
    item = get_item(pk, sk, consistent=consistent)
    if not item:
        raise not_found(f"{label} not found.")
    return item


def load_all(pk: str, prefix: str, *, maximum: int = MAX_ITEMS_LOADED, forward: bool = True) -> list[dict[str, Any]]:
    """Bounded read of every item with ``prefix`` in one partition (never a scan)."""
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(prefix),
        "ScanIndexForward": forward,
    }
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if len(items) >= maximum or "LastEvaluatedKey" not in resp:
            return items[:maximum]
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def query_page(
    pk: str,
    prefix: str,
    *,
    limit: int,
    cursor: str | None,
    kind: str,
    forward: bool = True,
) -> tuple[list[dict[str, Any]], str | None]:
    """One page of items with ``prefix``; the cursor holds only the last sort key (validated)."""
    position = decode_cursor(cursor, kind)
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(prefix),
        "ScanIndexForward": forward,
        "Limit": limit,
    }
    if position is not None:
        if not isinstance(position, str) or not position.startswith(prefix) or len(position) > 300:
            raise bad_request("Invalid pagination cursor.", "invalid_cursor")
        kwargs["ExclusiveStartKey"] = {"pk": pk, "sk": position}
    resp = db.platform_table().query(**kwargs)
    items = resp.get("Items", [])
    next_cursor = None
    if "LastEvaluatedKey" in resp and items:
        next_cursor = encode_cursor(kind, items[-1]["sk"])
    return items, next_cursor


def versioned_update(
    pk: str,
    sk: str,
    *,
    current_version: int,
    sets: dict[str, Any],
    removes: list[str] | None = None,
    label: str = "item",
) -> None:
    """Apply an optimistic-concurrency update (``version = :v`` → ``version + 1``)."""
    names: dict[str, str] = {}
    vals: dict[str, Any] = {":v": current_version, ":next": current_version + 1}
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
    kwargs: dict[str, Any] = {
        "Key": {"pk": pk, "sk": sk},
        "UpdateExpression": expression,
        "ConditionExpression": "attribute_exists(sk) AND version = :v",
        "ExpressionAttributeValues": vals,
    }
    if names:
        kwargs["ExpressionAttributeNames"] = names
    try:
        db.platform_table().update_item(**kwargs)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict(
                f"The {label} was changed by someone else. Reload and try again.", "version_conflict"
            ) from exc
        raise


def check_expected(current: dict[str, Any], expected: int | None, label: str) -> int:
    version = int(current.get("version", 1))
    if expected is not None and expected != version:
        raise conflict(f"The {label} was changed by someone else. Reload and try again.", "version_conflict")
    return version


def transact(items: list[dict[str, Any]]) -> None:
    db.dynamodb_client().transact_write_items(TransactItems=items)


def table_name() -> str:
    return get_settings().platform_table


def percentage(numerator: int, denominator: int) -> float | None:
    """A percentage, or None when nothing ran (never a misleading 0% or 100%)."""
    if denominator <= 0:
        return None
    return round(100.0 * numerator / denominator, 1)
