"""QA Manager: defects (tracking, status workflow, retests, GitHub correlation, issue drafts).

Defects live in the project's QA partition as ``DEFECT#<defect_id>`` with a
human key ``DEF-<n>`` from the atomic counter ``SEQ#defect``. Every create,
status change, field update, retest and link writes an immutable
``DEFHIST#<defect_id>#<ulid>`` entry (actor, action, note).

Status workflow (``TRANSITIONS``)::

    open             -> triaged, assigned, in_development, deferred, duplicate, closed*
    triaged          -> assigned, in_development, deferred, duplicate, closed*
    assigned         -> triaged, in_development, ready_for_retest, deferred, duplicate, closed*
    in_development   -> assigned, ready_for_retest, deferred, closed*
    ready_for_retest -> retesting, reopened, closed*
    retesting        -> verified, reopened, closed*
    verified         -> closed, reopened
    closed           -> reopened
    reopened         -> triaged, assigned, in_development, deferred, duplicate, closed*
    deferred         -> reopened, triaged, closed
    duplicate        -> reopened, closed

``closed*``: only when the project's ``require_verification_to_close`` policy is
off. With the policy on (the default) ``closed`` is reachable only from
``verified``, ``deferred`` or ``duplicate``.

Further rules:

* ``verified`` requires a passing retest (``retest_result == "passed"``)
  recorded via ``POST .../retest`` in the current fix cycle. Entering
  ``ready_for_retest`` from a development state, or ``reopened``, clears the
  previous retest so an old pass can never verify a new fix.
* ``duplicate`` requires ``duplicate_of`` (another defect of the project).
* A failed retest is recorded only; the status is never changed automatically.
* Defects are never closed (or moved at all) by anything but an explicit user
  request: the GitHub correlation route is read-only and only *hints* that a
  retest may be ready.

Assignees matching ``agt_<32 hex>`` are agents (``assignee_type = agent``) and
are indexed on ``gsi1`` (``qa_agent_gsi``/``DEFECT#<id>``) for the agent summary.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from boto3.dynamodb.conditions import Key

from activity.service import record_activity, record_audit
from shared import db
from shared.config import get_settings
from shared.errors import bad_request, conflict, validation_error
from shared.ids import AGENT_ID_RE, ulid
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.platform_keys import acct, num
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .keys import DEFECT, DEFECT_SEQ_SK, DEFHIST, EVID, EXEC, RUN, qa_agent_gsi

# ---------------------------------------------------------------- policy

TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("triaged", "assigned", "in_development", "deferred", "duplicate", "closed"),
    "triaged": ("assigned", "in_development", "deferred", "duplicate", "closed"),
    "assigned": ("triaged", "in_development", "ready_for_retest", "deferred", "duplicate", "closed"),
    "in_development": ("assigned", "ready_for_retest", "deferred", "closed"),
    "ready_for_retest": ("retesting", "reopened", "closed"),
    "retesting": ("verified", "reopened", "closed"),
    "verified": ("closed", "reopened"),
    "closed": ("reopened",),
    "reopened": ("triaged", "assigned", "in_development", "deferred", "duplicate", "closed"),
    "deferred": ("reopened", "triaged", "closed"),
    "duplicate": ("reopened", "closed"),
}
CLOSE_FROM_WITH_VERIFICATION = frozenset({"verified", "deferred", "duplicate"})
RETEST_STATUSES = frozenset({"ready_for_retest", "retesting"})
# Entering ready_for_retest from these starts a new fix cycle (previous retest discarded).
_NEW_CYCLE_FROM = frozenset({"open", "triaged", "assigned", "in_development", "reopened"})

SEVERITY_RANK = {s: i for i, s in enumerate(c.DEFECT_SEVERITIES)}
PRIORITY_RANK = {p: i for i, p in enumerate(c.PRIORITIES)}

ISSUE_REF_RE = re.compile(r"^([A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100})#([0-9]{1,10})$")
ISSUE_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100})/issues/([0-9]{1,10})/?$")
PR_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100})/pull/([0-9]{1,10})/?$")

MAX_HISTORY = 500
TEXT_FIELDS = {
    "description": 10000,
    "reproduction_steps": 10000,
    "expected_behavior": 5000,
    "actual_behavior": 5000,
    "resolution_notes": 5000,
}


def qa_settings(account_id: str, project_id: str) -> dict[str, Any]:
    """Project QA policy (lazy import; defaults when the settings module is unavailable)."""
    defaults: dict[str, Any] = {
        "require_verification_to_close": True,
        "default_gates": [],
        "evidence_retention_days": get_settings().qa_evidence_retention_days,
    }
    try:
        from .settings import get_qa_settings
    except ImportError:
        return defaults
    try:
        loaded = get_qa_settings(account_id, project_id) or {}
    except Exception:
        return defaults
    return {**defaults, **loaded}


def allowed_transitions(status: str, *, require_verification: bool, retest_result: str | None = None) -> list[str]:
    out = []
    for target in TRANSITIONS.get(status, ()):
        if target == "closed" and require_verification and status not in CLOSE_FROM_WITH_VERIFICATION:
            continue
        if target == "verified" and retest_result != "passed":
            continue
        out.append(target)
    return out


def check_transition(item: dict[str, Any], target: str, *, require_verification: bool) -> None:
    current = item.get("status", "open")
    if target not in TRANSITIONS.get(current, ()):
        raise conflict(f"A defect cannot move from {current} to {target}.", "invalid_transition")
    if target == "closed" and require_verification and current not in CLOSE_FROM_WITH_VERIFICATION:
        raise conflict(
            "This project requires defects to be verified (or deferred/marked duplicate) before closing.",
            "verification_required",
        )
    if target == "verified" and item.get("retest_result") != "passed":
        raise conflict("A passing retest must be recorded before the defect can be verified.", "retest_required")


# ---------------------------------------------------------------- shared helpers (also used by readiness)


def to_int(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def plain(value: Any) -> Any:
    """Recursively convert DynamoDB Decimals into int/float."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return to_int(value)


def parse_issue_ref(value: str | None) -> tuple[str, int] | None:
    if not value:
        return None
    for pattern in (ISSUE_REF_RE, ISSUE_URL_RE, PR_URL_RE):
        m = pattern.match(value.strip())
        if m:
            return m.group(1), int(m.group(2))
    return None


def find_tracked_repo(account_id: str, full_name: str | None) -> dict[str, Any] | None:
    """The account's tracked, accessible repository with this full name (case-insensitive), or None."""
    if not full_name or not c.REPO_FULL_NAME_RE.match(full_name):
        return None
    table = db.platform_table()
    kwargs: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(acct(account_id)) & Key("sk").begins_with("REPO#")}
    wanted = full_name.lower()
    for _ in range(20):
        resp = table.query(**kwargs)
        for item in resp.get("Items", []):
            if (
                item.get("account_id") == account_id
                and str(item.get("full_name") or "").lower() == wanted
                and item.get("tracked")
                and item.get("access", "active") == "active"
            ):
                return item
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return None


def safe_https(url: Any) -> str | None:
    return url if isinstance(url, str) and url.startswith("https://") and len(url) <= 2048 else None


# ---------------------------------------------------------------- public shapes


def public_defect(item: dict[str, Any]) -> dict[str, Any]:
    out = plain(c.clean(item))
    for name in ("pull_requests", "evidence_ids", "tags"):
        out[name] = list(out.get(name) or [])
    out.pop("search_lc", None)
    out.pop("seq", None)
    return out


def public_history(item: dict[str, Any]) -> dict[str, Any]:
    out = {k: item[k] for k in ("at", "actor", "action", "from_status", "to_status", "fields", "note") if k in item}
    if "fields" in out:
        out["fields"] = list(out["fields"])
    return out


def _detail(account_id: str, project_id: str, pk: str, item: dict[str, Any]) -> dict[str, Any]:
    policy = qa_settings(account_id, project_id)
    history = c.load_all(pk, f"{DEFHIST}{item['defect_id']}#", maximum=MAX_HISTORY)
    out = public_defect(item)
    out["history"] = [public_history(h) for h in history]
    out["allowed_transitions"] = allowed_transitions(
        item.get("status", "open"),
        require_verification=bool(policy.get("require_verification_to_close", True)),
        retest_result=item.get("retest_result"),
    )
    return out


def _history_item(pk: str, account_id: str, project_id: str, defect_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "pk": pk,
        "sk": f"{DEFHIST}{defect_id}#{ulid()}",
        "account_id": account_id,
        "project_id": project_id,
        "defect_id": defect_id,
        **{k: v for k, v in entry.items() if v not in (None, [], "")},
    }


def _history_put(pk: str, account_id: str, project_id: str, defect_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    item = _history_item(pk, account_id, project_id, defect_id, entry)
    return {"Put": {"TableName": c.table_name(), "Item": c.attr(item)}}


def _write_history(pk: str, account_id: str, project_id: str, defect_id: str, entries: list[dict[str, Any]]) -> None:
    table = db.platform_table()
    for entry in entries:
        table.put_item(Item=_history_item(pk, account_id, project_id, defect_id, entry))


# ---------------------------------------------------------------- validation


def _defect_ref(pk: str, value: Any, issues: c.Issues, field: str) -> str | None:
    if not c.is_id("defect", value):
        issues.add(field, "must be a defect id")
        return None
    if not c.get_item(pk, f"{DEFECT}{value}"):
        issues.add(field, "defect not found in this project")
        return None
    return value


def _validate(pk: str, payload: dict[str, Any], *, creating: bool) -> tuple[dict[str, Any], list[str]]:
    """Returns (sets, removes). ``None`` in PATCH payloads clears optional fields."""
    issues = c.Issues()
    sets: dict[str, Any] = {}
    removes: list[str] = []
    allowed = {
        "title",
        "description",
        "severity",
        "priority",
        "status",
        "environment",
        "reproduction_steps",
        "expected_behavior",
        "actual_behavior",
        "affected_version",
        "affected_commit",
        "repository",
        "github_issue",
        "pull_requests",
        "assignee",
        "resolution_notes",
        "fix_commit",
        "duplicate_of",
        "evidence_ids",
        "tags",
        "metadata",
        "run_id",
        "case_id",
        "note",
        "expected_version",
    }
    for key in payload:
        if key not in allowed:
            issues.add(key, "unknown field")
    clearable = {
        "description",
        "environment",
        "reproduction_steps",
        "expected_behavior",
        "actual_behavior",
        "affected_version",
        "affected_commit",
        "repository",
        "github_issue",
        "assignee",
        "resolution_notes",
        "fix_commit",
        "duplicate_of",
    }
    if not creating:
        for key in clearable:
            if key in payload and payload[key] is None:
                removes.append(key)
    if creating or "title" in payload:
        sets["title"] = c.text(payload, "title", 200, issues, required=True)
    for name, limit in TEXT_FIELDS.items():
        value = c.text(payload, name, limit, issues, multiline=True)
        if value is not None:
            sets[name] = value
    for name, allowed_values in (("severity", c.DEFECT_SEVERITIES), ("priority", c.PRIORITIES)):
        value = c.choice(payload, name, allowed_values, issues)
        if value is not None:
            sets[name] = value
    if "status" in payload and payload["status"] is not None:
        value = c.choice(payload, "status", c.DEFECT_STATUSES, issues)
        if creating and value not in (None, "open"):
            issues.add("status", "new defects start as open")
        elif value is not None:
            sets["status"] = value
    env = c.choice(payload, "environment", c.ENVIRONMENTS, issues)
    if env:
        sets["environment"] = env
    value = c.text(payload, "affected_version", 100, issues)
    if value:
        sets["affected_version"] = value
    for name in ("affected_commit", "fix_commit"):
        value = c.sha(payload, name, issues)
        if value:
            sets[name] = value
    repo = payload.get("repository")
    if repo not in (None, ""):
        if not isinstance(repo, str) or not c.REPO_FULL_NAME_RE.match(repo.strip()):
            issues.add("repository", "must be a repository full name (owner/name)")
        else:
            sets["repository"] = repo.strip()
    gi = payload.get("github_issue")
    if gi not in (None, ""):
        if (
            not isinstance(gi, str)
            or len(gi) > 300
            or not (ISSUE_REF_RE.match(gi.strip()) or ISSUE_URL_RE.match(gi.strip()))
        ):
            issues.add("github_issue", "must be owner/repo#123 or a https://github.com/.../issues/N URL")
        else:
            sets["github_issue"] = gi.strip()
    prs = payload.get("pull_requests")
    if prs is not None:
        if not isinstance(prs, list) or len(prs) > 20:
            issues.add("pull_requests", "must be a list of at most 20 references")
        else:
            out: list[str] = []
            for idx, ref in enumerate(prs):
                if not isinstance(ref, str) or not (ISSUE_REF_RE.match(ref.strip()) or PR_URL_RE.match(ref.strip())):
                    issues.add(f"pull_requests[{idx}]", "must be owner/repo#123 or a https://github.com/.../pull/N URL")
                    break
                if ref.strip() not in out:
                    out.append(ref.strip())
            else:
                sets["pull_requests"] = out
    value = c.text(payload, "assignee", 200, issues)
    if value:
        sets["assignee"] = value
    if payload.get("duplicate_of") not in (None, ""):
        ref = _defect_ref(pk, payload["duplicate_of"], issues, "duplicate_of")
        if ref:
            sets["duplicate_of"] = ref
    ev = c.string_list(payload, "evidence_ids", issues, max_items=50, max_length=40)
    if ev is not None:
        for idx, evid in enumerate(ev):
            if not c.is_id("evidence", evid) or not c.get_item(pk, f"{EVID}{evid}"):
                issues.add(f"evidence_ids[{idx}]", "evidence not found in this project")
                break
        sets["evidence_ids"] = ev
    tags = c.string_list(payload, "tags", issues, max_items=20, max_length=64, pattern=c.TAG_RE)
    if tags is not None:
        sets["tags"] = tags
    meta = c.metadata(payload.get("metadata"), issues)
    if meta is not None:
        sets["metadata"] = meta
    c.text(payload, "note", 2000, issues, multiline=True)
    c.expected_version(payload, issues)
    if not creating and ("run_id" in payload or "case_id" in payload):
        issues.add("run_id", "cannot be changed after creation")
    issues.raise_if_any()
    return sets, removes


def _assignee_keys(account_id: str, defect_id: str, assignee: str | None) -> tuple[dict[str, Any], list[str]]:
    if assignee and AGENT_ID_RE.match(assignee):
        return {
            "assignee_type": "agent",
            "gsi1pk": qa_agent_gsi(account_id, assignee),
            "gsi1sk": f"{DEFECT}{defect_id}",
        }, []
    if assignee:
        return {"assignee_type": "developer"}, ["gsi1pk", "gsi1sk"]
    return {}, ["assignee_type", "gsi1pk", "gsi1sk"]


def _next_key(pk: str) -> int:
    resp = db.platform_table().update_item(
        Key={"pk": pk, "sk": DEFECT_SEQ_SK},
        UpdateExpression="ADD seq :one",
        ExpressionAttributeValues={":one": 1},
        ReturnValues="UPDATED_NEW",
    )
    return int(resp["Attributes"]["seq"])


# ---------------------------------------------------------------- execution lookups


def load_execution(pk: str, run_id: Any, case_id: Any, *, field: str = "run_id") -> tuple[dict, dict]:
    """A finalized execution of this project (422 when missing or not finalized)."""
    issues = c.Issues()
    if not c.is_id("run", run_id):
        issues.add("run_id", "must be a run id")
    if not c.is_id("case", case_id):
        issues.add("case_id", "must be a case id")
    issues.raise_if_any()
    run = c.get_item(pk, f"{RUN}{run_id}")
    execution = c.get_item(pk, f"{EXEC}{run_id}#{case_id}") if run else None
    if not run or not execution:
        issues.add(field, "execution not found in this project")
        issues.raise_if_any()
    if not execution.get("finalized"):
        issues.add(field, "the execution must be finalized first")
        issues.raise_if_any()
    return run, execution


def _prefill_from_execution(run: dict[str, Any], execution: dict[str, Any]) -> dict[str, Any]:
    snap = execution.get("case_snapshot") or {}
    title = str(snap.get("title") or execution.get("title") or "Test case")
    steps = sorted(snap.get("steps") or [], key=lambda s: int(s.get("index", 0)))
    repro = "\n".join(f"{int(s.get('index', i + 1))}. {s.get('instruction', '')}" for i, s in enumerate(steps))
    results = {int(s.get("index", 0)): s for s in execution.get("steps") or []}
    expected: list[str] = []
    actual: list[str] = []
    for step in steps:
        idx = int(step.get("index", 0))
        res = results.get(idx) or {}
        if res.get("result") in ("failed", "blocked") or (res.get("actual_result") and not actual):
            if step.get("expected_result"):
                expected.append(f"Step {idx}: {step['expected_result']}")
            if res.get("actual_result"):
                actual.append(f"Step {idx}: {res['actual_result']}")
    if not expected and snap.get("expected_result"):
        expected.append(str(snap["expected_result"]))
    out = {
        "title": (title[:192] + " failed") if len(title) > 192 else f"{title} failed",
        "case_id": execution.get("case_id"),
        "case_version": to_int(execution.get("case_version") or snap.get("version")),
        "run_id": run.get("run_id"),
        "environment": run.get("environment") if run.get("environment") in c.ENVIRONMENTS else None,
        "affected_commit": run.get("commit_sha"),
        "repository": run.get("repository"),
        "reproduction_steps": repro[:10000] or None,
        "expected_behavior": "\n".join(expected)[:5000] or None,
        "actual_behavior": "\n".join(actual)[:5000] or None,
    }
    priority = snap.get("priority")
    if priority in c.PRIORITIES:
        out["priority"] = priority
    return {k: v for k, v in out.items() if v not in (None, "")}


# ---------------------------------------------------------------- create / update


def create_defect(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    payload = c.body_object(payload)
    from_execution = payload.get("run_id") is not None or payload.get("case_id") is not None
    prefill: dict[str, Any] = {}
    run = execution = None
    if from_execution:
        run, execution = load_execution(pk, payload.get("run_id"), payload.get("case_id"))
        if execution.get("result") not in ("failed", "blocked"):
            raise validation_error([{"field": "run_id", "issue": "only failed or blocked executions create defects"}])
        prefill = _prefill_from_execution(run, execution)
        if not payload.get("title"):
            payload = {**payload, "title": prefill["title"]}
    sets, _ = _validate(pk, payload, creating=True)
    defect_id = c.new_id("defect")
    seq = _next_key(pk)
    ts = now_iso()
    item: dict[str, Any] = {
        **prefill,
        **{k: v for k, v in sets.items() if v is not None},
        "pk": pk,
        "sk": f"{DEFECT}{defect_id}",
        "account_id": account_id,
        "project_id": project_id,
        "defect_id": defect_id,
        "key": f"DEF-{seq}",
        "seq": seq,
        "status": "open",
        "version": 1,
        "created_at": ts,
        "updated_at": ts,
        "created_by": actor[:200],
    }
    item.setdefault("severity", "medium")
    item.setdefault("priority", "medium")
    for name in ("pull_requests", "evidence_ids", "tags"):
        item.setdefault(name, [])
    keys, _ = _assignee_keys(account_id, defect_id, item.get("assignee"))
    item.update(keys)
    tx = [
        {
            "Put": {
                "TableName": c.table_name(),
                "Item": c.attr(item),
                "ConditionExpression": "attribute_not_exists(sk)",
            }
        },
        _history_put(
            pk,
            account_id,
            project_id,
            defect_id,
            {
                "at": ts,
                "actor": actor[:200],
                "action": "created",
                "to_status": "open",
                "note": (
                    f"Created from execution of {execution.get('case_id')} in run {run.get('run_id')}"
                    if execution
                    else c.text(payload, "note", 2000, c.Issues(), multiline=True)
                ),
            },
        ),
    ]
    c.transact(tx)
    if execution:
        db.platform_table().update_item(
            Key={"pk": pk, "sk": execution["sk"]},
            UpdateExpression="SET defect_ids = list_append(if_not_exists(defect_ids, :empty), :new)",
            ConditionExpression="attribute_exists(sk)",
            ExpressionAttributeValues={":empty": [], ":new": [defect_id]},
        )
    record_activity(
        account_id,
        type="qa.defect_created",
        title=f"Defect {item['key']} created: {item['title']}",
        severity="warning" if item["severity"] in ("critical", "high") else "info",
        project_ids=[project_id],
        actor=actor,
        details={"defect_id": defect_id, "key": item["key"], "severity": item["severity"]},
    )
    return public_defect(item)


def _get_defect(pk: str, defect_id: str, *, consistent: bool = False) -> dict[str, Any]:
    c.check_id("defect", defect_id, "Defect")
    return c.must_get(pk, f"{DEFECT}{defect_id}", "Defect", consistent=consistent)


def update_defect(account_id: str, project_id: str, defect_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    payload = c.body_object(payload)
    item = _get_defect(pk, defect_id, consistent=True)
    sets, removes = _validate(pk, payload, creating=False)
    version = c.check_expected(item, payload.get("expected_version"), "defect")
    if sets.get("duplicate_of") == defect_id:
        raise validation_error([{"field": "duplicate_of", "issue": "a defect cannot duplicate itself"}])
    note = c.text(payload, "note", 2000, c.Issues(), multiline=True)
    policy = qa_settings(account_id, project_id)
    current = item.get("status", "open")
    target = sets.pop("status", None)
    if target == current:
        target = None
    ts = now_iso()
    if target:
        check_transition(item, target, require_verification=bool(policy.get("require_verification_to_close", True)))
        if target == "duplicate" and not (
            sets.get("duplicate_of") or (item.get("duplicate_of") and "duplicate_of" not in removes)
        ):
            raise validation_error([{"field": "duplicate_of", "issue": "required when marking a defect duplicate"}])
        sets["status"] = target
        if target == "closed":
            sets["closed_at"] = ts
        if target == "reopened" or (target == "ready_for_retest" and current in _NEW_CYCLE_FROM):
            removes.extend(["retest_result", "retest_run_id"])
        if target == "reopened":
            removes.append("closed_at")
    changed = [k for k in sets if k != "status" and sets[k] != plain(item.get(k))]
    changed += [k for k in removes if k in item and k not in ("retest_result", "retest_run_id", "closed_at")]
    if "assignee" in sets or "assignee" in removes:
        keys, key_removes = _assignee_keys(account_id, defect_id, sets.get("assignee"))
        sets.update(keys)
        removes.extend(key_removes)
    if not target and not changed:
        return _detail(account_id, project_id, pk, item)
    sets["updated_at"] = ts
    removes = [r for r in dict.fromkeys(removes) if r not in sets]
    c.versioned_update(pk, item["sk"], current_version=version, sets=sets, removes=removes or None, label="defect")
    entries = []
    if target:
        entries.append(
            {
                "at": ts,
                "actor": actor[:200],
                "action": "status_changed",
                "from_status": current,
                "to_status": target,
                "note": note,
            }
        )
    if changed:
        link_fields = {"github_issue", "pull_requests", "fix_commit", "duplicate_of", "evidence_ids"}
        action = "linked" if set(changed) <= link_fields else "updated"
        entries.append(
            {
                "at": ts,
                "actor": actor[:200],
                "action": action,
                "fields": sorted(set(changed)),
                "note": None if target else note,
            }
        )
    _write_history(pk, account_id, project_id, defect_id, entries)
    if target:
        record_activity(
            account_id,
            type="qa.defect_status_changed",
            title=f"Defect {item['key']} moved from {current} to {target}",
            severity="success" if target in ("verified", "closed") else "info",
            project_ids=[project_id],
            actor=actor,
            details={"defect_id": defect_id, "key": item["key"], "from": current, "to": target},
        )
        if target == "closed":
            record_audit(
                account_id, actor, "qa.defect_closed", "defect", defect_id, {"key": item["key"], "from": current}
            )
    return _detail(account_id, project_id, pk, _get_defect(pk, defect_id, consistent=True))


def record_retest(account_id: str, project_id: str, defect_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    payload = c.body_object(payload)
    issues = c.Issues()
    note = c.text(payload, "note", 2000, issues, multiline=True)
    issues.raise_if_any()
    item = _get_defect(pk, defect_id, consistent=True)
    if item.get("status") not in RETEST_STATUSES:
        raise conflict("Retests can only be recorded while a defect is ready for retest or retesting.", "invalid_state")
    run, execution = load_execution(pk, payload.get("run_id"), payload.get("case_id"))
    result = execution.get("result") if execution.get("result") in c.RESULTS else "not_run"
    ts = now_iso()
    c.versioned_update(
        pk,
        item["sk"],
        current_version=int(item.get("version", 1)),
        sets={"retest_result": result, "retest_run_id": run["run_id"], "updated_at": ts},
        label="defect",
    )
    _write_history(
        pk,
        account_id,
        project_id,
        defect_id,
        [
            {
                "at": ts,
                "actor": actor[:200],
                "action": "retest_recorded",
                "fields": ["retest_result", "retest_run_id"],
                "note": (
                    f"Retest {result} (run {run['run_id']}, case {execution.get('case_id')})"
                    + (f": {note}" if note else "")
                )[:2000],
            }
        ],
    )
    return _detail(account_id, project_id, pk, _get_defect(pk, defect_id, consistent=True))


# ---------------------------------------------------------------- list


def _sort_key(sort: str):
    if sort == "key":
        return lambda d: int(d.get("seq") or 0)
    if sort == "created":
        return lambda d: d.get("created_at") or ""
    return lambda d: d.get("updated_at") or ""


def list_defects(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    pk = c.project_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=50, maximum=200)
    items = c.load_all(pk, DEFECT)
    statuses = [s for s in (params.get("status") or "").split(",") if s]
    severities = [s for s in (params.get("severity") or "").split(",") if s]
    if any(s not in c.DEFECT_STATUSES for s in statuses):
        raise bad_request("Unknown status filter.", "invalid_filter")
    if any(s not in c.DEFECT_SEVERITIES for s in severities):
        raise bad_request("Unknown severity filter.", "invalid_filter")
    if statuses:
        items = [d for d in items if d.get("status") in statuses]
    if severities:
        items = [d for d in items if d.get("severity") in severities]
    if params.get("open") == "true":
        items = [d for d in items if d.get("status") in c.DEFECT_OPEN_STATUSES]
    if params.get("assignee"):
        wanted = params["assignee"].strip().lower()[:200]
        items = [d for d in items if str(d.get("assignee") or "").lower() == wanted]
    for name in ("case_id", "run_id"):
        if params.get(name):
            items = [d for d in items if d.get(name) == params[name]]
    if params.get("q"):
        q = params["q"].strip().lower()[:200]
        items = [
            d
            for d in items
            if q in str(d.get("title") or "").lower()
            or q == str(d.get("key") or "").lower()
            or q in str(d.get("description") or "").lower()
        ]
    sort = params.get("sort") or "updated"
    if sort not in ("severity", "priority", "updated", "created", "key"):
        raise bad_request("sort must be severity, priority, updated, created or key.", "invalid_sort")
    if sort in ("severity", "priority"):
        # rank ascending (critical first), most recently updated first within a rank (stable sorts)
        ranks = SEVERITY_RANK if sort == "severity" else PRIORITY_RANK
        items.sort(key=lambda d: d.get("updated_at") or "", reverse=True)
        items.sort(key=lambda d: ranks.get(d.get(sort), 9))
    else:
        items.sort(key=_sort_key(sort), reverse=sort in ("updated", "created"))
    offset = decode_offset_cursor(params.get("cursor"), c.MAX_ITEMS_LOADED)
    page = items[offset : offset + limit]
    nxt = offset + limit
    return [public_defect(d) for d in page], {
        "limit": limit,
        "next_cursor": encode_cursor("off", nxt) if nxt < len(items) else None,
    }


# ---------------------------------------------------------------- GitHub correlation (read-only)


def _repo_url(full_name: str) -> str:
    return f"{get_settings().github_web_url.rstrip('/')}/{full_name}"


def github_correlation(account_id: str, project_id: str, defect_id: str) -> dict[str, Any]:
    """Read-only view over data already synced from GitHub. Never writes to GitHub or the defect."""
    pk = c.project_pk(account_id, project_id)
    item = _get_defect(pk, defect_id)
    links: list[dict[str, Any]] = []
    signals: list[str] = []
    notes: list[str] = []
    issue_ref = parse_issue_ref(item.get("github_issue"))
    full_name = item.get("repository") or (issue_ref[0] if issue_ref else None)
    if not full_name:
        notes.append("No repository recorded on the defect (set repository or github_issue).")
        return {"repository_tracked": False, "links": [], "possible_retest_ready": False, "signals": [], "notes": notes}
    repo = find_tracked_repo(account_id, full_name)
    if not repo:
        notes.append(f"Repository {full_name} is not tracked in GitHub integration; no synced data available.")
        if issue_ref:
            links.append(
                {
                    "kind": "issue",
                    "label": f"{issue_ref[0]}#{issue_ref[1]}",
                    "url": f"{_repo_url(issue_ref[0])}/issues/{issue_ref[1]}",
                }
            )
        return {
            "repository_tracked": False,
            "links": links,
            "possible_retest_ready": False,
            "signals": [],
            "notes": notes,
        }
    rid = int(repo["repo_id"])
    repo_name = str(repo.get("full_name") or full_name)
    same_repo = lambda name: name.lower() == repo_name.lower()  # noqa: E731
    # Issue
    if issue_ref:
        if same_repo(issue_ref[0]):
            issue = store_get(account_id, rid, f"ISSUE#{num(issue_ref[1])}")
            if issue:
                links.append(
                    {
                        "kind": "issue",
                        "label": f"#{issue_ref[1]} {issue.get('title') or ''}".strip()[:300],
                        "url": safe_https(issue.get("html_url")) or f"{_repo_url(repo_name)}/issues/{issue_ref[1]}",
                        "state": issue.get("state"),
                        "updated_at": issue.get("updated_at"),
                    }
                )
            else:
                notes.append(f"Issue #{issue_ref[1]} has not been synced yet.")
        else:
            notes.append(f"Issue {issue_ref[0]}#{issue_ref[1]} is in a different repository than {repo_name}.")
    # Pull requests
    merged_prs: list[int] = []
    for ref in item.get("pull_requests") or []:
        parsed = parse_issue_ref(ref)
        if not parsed:
            continue
        if not same_repo(parsed[0]):
            notes.append(f"Pull request {parsed[0]}#{parsed[1]} is not in {repo_name}; not correlated.")
            continue
        pr = store_get(account_id, rid, f"PR#{num(parsed[1])}")
        if not pr:
            notes.append(f"Pull request #{parsed[1]} has not been synced yet.")
            continue
        merged = bool(pr.get("merged"))
        if merged:
            merged_prs.append(parsed[1])
        links.append(
            {
                "kind": "pull_request",
                "label": f"#{parsed[1]} {pr.get('title') or ''}".strip()[:300],
                "url": safe_https(pr.get("html_url")) or f"{_repo_url(repo_name)}/pull/{parsed[1]}",
                "state": "merged" if merged else pr.get("state"),
                "updated_at": pr.get("updated_at"),
            }
        )
    if not item.get("pull_requests"):
        notes.append("No pull requests linked to the defect.")
    for number in merged_prs:
        signals.append(f"Pull request #{number} is merged.")
    # Fix commit, check runs and workflow runs
    checks_green = False
    fix = item.get("fix_commit")
    if not fix:
        notes.append("No fix commit recorded; check runs cannot be correlated.")
    else:
        sha = fix
        commit = store_get(account_id, rid, f"COMMIT#{fix}") if len(fix) == 40 else None
        if len(fix) < 40:
            from github import store

            found = store.query_prefix(account_id, rid, f"COMMIT#{fix}", cap=2)
            if len(found) == 1:
                commit, sha = found[0], found[0].get("sha") or fix
            else:
                notes.append("The fix commit is abbreviated and could not be resolved to a synced commit.")
        links.append(
            {
                "kind": "commit",
                "label": f"{sha[:12]} {(commit or {}).get('message') or ''}".strip()[:300],
                "url": safe_https((commit or {}).get("html_url")) or f"{_repo_url(repo_name)}/commit/{sha}",
            }
        )
        if len(sha) == 40:
            from github import store

            checks = store.query_prefix(account_id, rid, f"CHECK#{sha}#", cap=50)
            for check in checks[:20]:
                links.append(
                    {
                        "kind": "check_run",
                        "label": str(check.get("name") or "check")[:200],
                        "url": safe_https(check.get("html_url")) or f"{_repo_url(repo_name)}/commit/{sha}",
                        "state": check.get("status"),
                        "conclusion": check.get("conclusion"),
                        "updated_at": check.get("completed_at") or check.get("started_at"),
                    }
                )
            state = store.checks_state(account_id, rid, sha)
            successes = sum(1 for ch in checks if ch.get("status") == "completed" and ch.get("conclusion") == "success")
            if state["state"] == "success" and successes:
                checks_green = True
                signals.append(f"All {state['total']} check runs on the fix commit completed successfully.")
            elif state["state"] == "unknown" and not checks:
                notes.append("No check runs have been reported for the fix commit.")
            elif state["state"] == "failure":
                notes.append(f"{state['failed']} check run(s) on the fix commit failed.")
            elif state["state"] == "pending":
                notes.append(f"{state['pending']} check run(s) on the fix commit are still running.")
            runs = [r for r in store.query_prefix(account_id, rid, "RUN#", cap=200) if r.get("head_sha") == sha]
            for run in runs[:10]:
                links.append(
                    {
                        "kind": "workflow_run",
                        "label": str(run.get("name") or "workflow run")[:200],
                        "url": safe_https(run.get("html_url")) or f"{_repo_url(repo_name)}/actions",
                        "state": run.get("status"),
                        "conclusion": run.get("conclusion"),
                        "updated_at": run.get("updated_at"),
                    }
                )
    possible = bool(merged_prs) or checks_green
    if possible:
        signals.append("A retest may be ready. The defect status is not changed automatically.")
    return {
        "repository_tracked": True,
        "links": plain(links),
        "possible_retest_ready": possible,
        "signals": signals,
        "notes": notes,
    }


def store_get(account_id: str, repo_id: int, sk: str) -> dict[str, Any] | None:
    from github import store

    return store.get_entity(account_id, repo_id, sk)


# ---------------------------------------------------------------- issue draft

_SECRET_PATTERNS = [
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,})\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bpml_[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}\b"),
    re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*\S+"),
]


def redact(text: str) -> str:
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return text


def _clip(text: Any, limit: int) -> str:
    value = redact(str(text or "").strip())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def issue_draft(account_id: str, project_id: str, defect_id: str) -> dict[str, Any]:
    pk = c.project_pk(account_id, project_id)
    item = plain(_get_defect(pk, defect_id))
    title = _clip(f"[{item['key']}] {item.get('title') or ''}", 240)
    meta = [
        f"- **Severity:** {item.get('severity')}",
        f"- **Priority:** {item.get('priority')}",
        f"- **QA status:** {item.get('status')}",
    ]
    for label, name in (
        ("Environment", "environment"),
        ("Affected version", "affected_version"),
        ("Affected commit", "affected_commit"),
        ("Repository", "repository"),
    ):
        if item.get(name):
            meta.append(f"- **{label}:** {_clip(item[name], 200)}")
    if item.get("case_id"):
        meta.append(f"- **QA test case:** {item['case_id']} (version {item.get('case_version', '?')})")
    if item.get("run_id"):
        meta.append(f"- **QA test run:** {item['run_id']}")
    sections = [f"QA defect **{item['key']}**", "", *meta]
    for heading, name, limit in (
        ("Description", "description", 4000),
        ("Steps to reproduce", "reproduction_steps", 4000),
        ("Expected behavior", "expected_behavior", 2000),
        ("Actual behavior", "actual_behavior", 2000),
    ):
        if item.get(name):
            sections += ["", f"### {heading}", "", _clip(item[name], limit)]
    if item.get("evidence_ids"):
        sections += ["", f"_{len(item['evidence_ids'])} evidence attachment(s) are available in the QA Manager._"]
    body = "\n".join(sections)[:20000]
    issue_ref = parse_issue_ref(item.get("github_issue"))
    repo = item.get("repository") or (issue_ref[0] if issue_ref else None)
    out: dict[str, Any] = {"title": title, "body": body}
    if repo and c.REPO_FULL_NAME_RE.match(repo):
        out["new_issue_url"] = f"{_repo_url(repo)}/issues/new?title={quote(title, safe='')}"
    return out


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_defects(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_route(ctx):
    ctx.require_active()
    return ok(create_defect(ctx.account_id, ctx.path("projectId"), ctx.json_body(65536), ctx.actor), status=201)


def get_route(ctx):
    pk = c.project_pk(ctx.account_id, ctx.path("projectId"))
    item = _get_defect(pk, ctx.path("defectId"))
    return ok(_detail(ctx.account_id, ctx.path("projectId"), pk, item))


def patch_route(ctx):
    ctx.require_active()
    return ok(
        update_defect(ctx.account_id, ctx.path("projectId"), ctx.path("defectId"), ctx.json_body(65536), ctx.actor)
    )


def retest_route(ctx):
    ctx.require_active()
    return ok(record_retest(ctx.account_id, ctx.path("projectId"), ctx.path("defectId"), ctx.json_body(), ctx.actor))


def github_route(ctx):
    return ok(github_correlation(ctx.account_id, ctx.path("projectId"), ctx.path("defectId")))


def issue_draft_route(ctx):
    return ok(issue_draft(ctx.account_id, ctx.path("projectId"), ctx.path("defectId")))


ROUTES = {
    "GET /v1/qa/projects/{projectId}/defects": list_route,
    "POST /v1/qa/projects/{projectId}/defects": create_route,
    "GET /v1/qa/projects/{projectId}/defects/{defectId}": get_route,
    "PATCH /v1/qa/projects/{projectId}/defects/{defectId}": patch_route,
    "POST /v1/qa/projects/{projectId}/defects/{defectId}/retest": retest_route,
    "GET /v1/qa/projects/{projectId}/defects/{defectId}/github": github_route,
    "GET /v1/qa/projects/{projectId}/defects/{defectId}/issue-draft": issue_draft_route,
}

__all__ = ["ROUTES", "TRANSITIONS", "allowed_transitions", "find_tracked_repo", "public_defect", "qa_settings"]
