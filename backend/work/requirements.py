"""Requirements Manager (v0.4): requirements, immutable versions, status workflow and traceability.

Storage (project work partition, see ``work.keys``):

* ``REQ#<requirement_id>`` — head. ``version`` is the *content* version (the number of the
  latest ``REQV`` snapshot, compared with ``expected_version``); ``revision`` is an internal
  optimistic-concurrency counter bumped by every write (content, links or status).
* ``REQV#<requirement_id>#<version:06d>`` — immutable snapshot of the content fields
  (``REQUIREMENT_CONTENT_FIELDS``), written in the same transaction as the head change.
* ``REQHIST#<requirement_id>#<ulid>`` — immutable history (created / update / transition).
* ``SEQ#req`` — atomic counter for ``REQ-<n>``.

Linked tasks are the project's tasks whose ``requirement_ids`` contain the requirement
(bounded read through ``tasks.load_tasks``).

Verification rule (``verified``): at least one linked task, every linked task that is not
cancelled/archived is ``verified``/``completed``, and — when test cases are linked — the latest
finalized QA result of each linked test case is ``passed``. Code (commits, merged pull requests,
green checks) alone never verifies a requirement, and only an authenticated user request can
make the transition.

Traceability reads only data that already exists in the platform: tasks, the synchronized
GitHub store (pull request state), automated QA reports (``AREPORT``) and the QA test cases'
latest finalized results. Nothing is written and nothing external is called.
"""

from __future__ import annotations

import re
from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity
from qa import common as qa_common
from qa.keys import AREPORT, CASE, DEFECT, qa_partition
from shared import db
from shared.errors import bad_request, conflict, not_found
from shared.ids import ulid
from shared.pagination import decode_offset_cursor, encode_cursor, parse_limit
from shared.platform_keys import acct, num
from shared.responses import ok
from shared.timeutil import now_iso

from . import common as c
from .keys import REQ, REQ_SEQ_SK, REQHIST, REQV, req_version_sk, work_partition

REQUIREMENT_PRIORITIES = tuple(p for p in c.TASK_PRIORITIES if p != "backlog")
MAX_CRITERIA = 50
MAX_LINKS = 100
MAX_REPOSITORIES = 20
MAX_TRACE_REQUIREMENTS = 500
MAX_REPORTS = 500  # newest automated reports considered for traceability
MAX_VERSIONS = 500
MAX_HISTORY = 100
CRITERION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
INACTIVE_TASK_STATUSES = frozenset({"cancelled", "archived"})
# Branch names that are integration targets, never a task's own work branch.
BASE_BRANCHES = frozenset(
    {"main", "master", "develop", "development", "dev", "staging", "production", "prod", "release", "trunk"}
)
INPUT_FIELDS = {
    "title",
    "description",
    "business_justification",
    "acceptance_criteria",
    "type",
    "priority",
    "test_case_ids",
    "defect_ids",
    "repositories",
    "expected_version",
}
LINK_FIELDS = ("test_case_ids", "defect_ids", "repositories")


# ---------------------------------------------------------------- generic helpers (also used by sibling modules)


def plain(value: Any) -> Any:
    from qa.defects import plain as _plain

    return _plain(value)


def batch_get(pk: str, sks: list[str]) -> dict[str, dict[str, Any]]:
    """Items of one partition by sort key (batches of 100). Returns ``{sk: item}``."""
    table = c.table_name()
    resource = db.dynamodb()
    out: dict[str, dict[str, Any]] = {}
    unique = list(dict.fromkeys(sks))
    for start in range(0, len(unique), 100):
        request: dict[str, Any] = {table: {"Keys": [{"pk": pk, "sk": sk} for sk in unique[start : start + 100]]}}
        for _ in range(10):
            resp = resource.batch_get_item(RequestItems=request)
            for item in resp.get("Responses", {}).get(table, []):
                out[item["sk"]] = item
            request = resp.get("UnprocessedKeys") or {}
            if not request:
                break
    return out


def update_op(
    pk: str,
    sk: str,
    *,
    sets: dict[str, Any],
    removes: list[str] | None = None,
    condition: str = "attribute_exists(sk)",
    condition_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A low-level ``Update`` for ``transact_write_items`` (values serialized here)."""
    names: dict[str, str] = {}
    vals: dict[str, Any] = dict(condition_values or {})
    parts: list[str] = []
    for idx, (key, value) in enumerate(sets.items()):
        names[f"#s{idx}"] = key
        vals[f":s{idx}"] = value
        parts.append(f"#s{idx} = :s{idx}")
    expression = "SET " + ", ".join(parts)
    if removes:
        for idx, key in enumerate(removes):
            names[f"#r{idx}"] = key
        expression += " REMOVE " + ", ".join(f"#r{idx}" for idx in range(len(removes)))
    return {
        "Update": {
            "TableName": c.table_name(),
            "Key": c.values({"pk": pk, "sk": sk}),
            "UpdateExpression": expression,
            "ConditionExpression": condition,
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": c.values(vals),
        }
    }


def put_op(item: dict[str, Any], *, new: bool = True) -> dict[str, Any]:
    op: dict[str, Any] = {"TableName": c.table_name(), "Item": c.attr(item)}
    if new:
        op["ConditionExpression"] = "attribute_not_exists(sk)"
    return {"Put": op}


def transact_or_conflict(items: list[dict[str, Any]], label: str) -> None:
    try:
        c.transact(items)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
            raise conflict(
                f"The {label} was changed by someone else. Reload and try again.", "version_conflict"
            ) from exc
        raise


def next_number(pk: str, seq_sk: str) -> int:
    resp = db.platform_table().update_item(
        Key={"pk": pk, "sk": seq_sk},
        UpdateExpression="ADD seq :one",
        ExpressionAttributeValues={":one": 1},
        ReturnValues="UPDATED_NEW",
    )
    return int(resp["Attributes"]["seq"])


def task_summary(task: dict[str, Any]) -> dict[str, Any]:
    from . import tasks

    return tasks.summary(task)


def load_project_tasks(account_id: str, project_id: str) -> list[dict[str, Any]]:
    from . import tasks

    return [t for t in tasks.load_tasks(account_id, project_id) if t.get("account_id", account_id) == account_id]


def safe_https(url: Any) -> str | None:
    return url if isinstance(url, str) and url.startswith("https://") and len(url) <= 2048 else None


# ---------------------------------------------------------------- shared evidence lookups


class ProjectData:
    """Lazily loaded, bounded project data shared by traceability, milestones and overviews.

    The caller must already have verified that the project belongs to ``account_id``.
    """

    def __init__(self, account_id: str, project_id: str) -> None:
        self.account_id = account_id
        self.project_id = project_id
        self.work_pk = work_partition(account_id, project_id)
        self.qa_pk = qa_partition(account_id, project_id)
        self._tasks: list[dict[str, Any]] | None = None
        self._repos: dict[str, dict[str, Any]] | None = None
        self._cases: dict[str, dict[str, Any]] | None = None
        self._defects: dict[str, dict[str, Any]] | None = None
        self._reports: list[dict[str, Any]] | None = None
        self._requirements: list[dict[str, Any]] | None = None
        self._prs: dict[tuple[str, int], dict[str, Any]] = {}

    def _own(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [i for i in items if i.get("account_id", self.account_id) == self.account_id]

    @property
    def tasks(self) -> list[dict[str, Any]]:
        if self._tasks is None:
            self._tasks = load_project_tasks(self.account_id, self.project_id)
        return self._tasks

    @property
    def requirements(self) -> list[dict[str, Any]]:
        if self._requirements is None:
            self._requirements = self._own(c.load_all(self.work_pk, REQ))
        return self._requirements

    @property
    def repos(self) -> dict[str, dict[str, Any]]:
        """The account's tracked, accessible repositories by lower-case full name."""
        if self._repos is None:
            self._repos = {}
            for item in c.load_all(acct(self.account_id), "REPO#", maximum=2000):
                if item.get("account_id") != self.account_id or not item.get("full_name"):
                    continue
                if item.get("tracked") and item.get("access", "active") == "active":
                    self._repos[str(item["full_name"]).lower()] = item
        return self._repos

    @property
    def cases(self) -> dict[str, dict[str, Any]]:
        if self._cases is None:
            self._cases = {i["case_id"]: i for i in self._own(c.load_all(self.qa_pk, CASE)) if i.get("case_id")}
        return self._cases

    @property
    def defects(self) -> dict[str, dict[str, Any]]:
        if self._defects is None:
            self._defects = {i["defect_id"]: i for i in self._own(c.load_all(self.qa_pk, DEFECT)) if i.get("defect_id")}
        return self._defects

    @property
    def reports(self) -> list[dict[str, Any]]:
        if self._reports is None:
            self._reports = self._own(c.load_all(self.qa_pk, AREPORT, maximum=MAX_REPORTS, forward=False))
        return self._reports

    # -- GitHub (read-only, synchronized store)

    def repo(self, full_name: str | None) -> dict[str, Any] | None:
        if not full_name:
            return None
        return self.repos.get(str(full_name).lower())

    def pull_request(self, repository: str, number: int) -> dict[str, Any]:
        """Synced state of a pull request: ``{repository, number, state, merged, …, synced}``."""
        key = (str(repository).lower(), int(number))
        if key in self._prs:
            return self._prs[key]
        out: dict[str, Any] = {"repository": repository, "number": int(number), "state": None, "merged": None}
        repo = self.repo(repository)
        if not repo:
            out["synced"] = False
            out["note"] = f"{repository} is not a tracked repository; pull request state is unknown."
        else:
            from github import store

            pr = store.get_entity(self.account_id, int(repo["repo_id"]), f"PR#{num(int(number))}")
            if not pr:
                out["synced"] = False
                out["note"] = f"{repository}#{number} has not been synchronized yet; its state is unknown."
            else:
                merged = bool(pr.get("merged"))
                out.update(
                    {
                        "title": pr.get("title"),
                        "state": "merged" if merged else pr.get("state"),
                        "merged": merged,
                        "url": safe_https(pr.get("html_url")),
                        "head_sha": pr.get("head_sha"),
                        "head_ref": pr.get("head_ref"),
                        "updated_at": pr.get("updated_at"),
                        "synced": True,
                    }
                )
        self._prs[key] = out
        return out

    def task_pull_requests(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for ref in (task.get("pull_requests") or [])[:50]:
            if isinstance(ref, dict) and ref.get("repository") and ref.get("number") is not None:
                out.append(self.pull_request(str(ref["repository"]), int(ref["number"])))
        return out

    # -- QA

    def case_result(self, case_id: str) -> str:
        """Latest finalized QA result of a test case (``not_run`` when never executed, ``missing``)."""
        case = self.cases.get(case_id)
        if not case:
            return "missing"
        result = case.get("latest_result")
        return result if result in qa_common.RESULTS else "not_run"

    def manual(self, case_ids: list[str]) -> dict[str, int]:
        out = {"passed": 0, "failed": 0, "not_run": 0}
        for case_id in case_ids:
            result = self.case_result(case_id)
            if result == "passed":
                out["passed"] += 1
            elif result in ("failed", "blocked"):
                out["failed"] += 1
            else:
                out["not_run"] += 1
        return out

    def automated(self, task: dict[str, Any]) -> dict[str, Any]:
        """Automated QA reports for the task's commits, linked PR head commits and work branches.

        Only the newest matching report per (repository, suite) counts; ``no_tests`` counts for neither.
        """
        shas: set[str] = set()
        branches: set[str] = set()
        for commit in task.get("commits") or []:
            if isinstance(commit, dict) and commit.get("sha"):
                shas.add(str(commit["sha"]).lower())
        for pr in self.task_pull_requests(task):
            if pr.get("head_sha"):
                shas.add(str(pr["head_sha"]).lower())
            if pr.get("head_ref") and pr["head_ref"] not in BASE_BRANCHES:
                branches.add(str(pr["head_ref"]))
        target = task.get("target_branch")
        if target and target not in BASE_BRANCHES:
            branches.add(str(target))
        if not shas and not branches:
            return {"passed": 0, "failed": 0, "reports": 0}

        def matches(report: dict[str, Any]) -> bool:
            sha = str(report.get("commit_sha") or "").lower()
            if sha and any(len(s) >= 7 and (sha.startswith(s) or s.startswith(sha)) for s in shas):
                return True
            return bool(report.get("branch")) and report.get("branch") in branches

        latest: dict[tuple[str, str], dict[str, Any]] = {}
        matched = 0
        for report in self.reports:  # newest first
            if not matches(report):
                continue
            matched += 1
            latest.setdefault((str(report.get("repository") or "").lower(), str(report.get("suite") or "")), report)
        passed = sum(1 for r in latest.values() if r.get("outcome") == "passed")
        failed = sum(1 for r in latest.values() if r.get("outcome") == "failed")
        return {"passed": passed, "failed": failed, "reports": matched}

    def linked_tasks(self, requirement_id: str) -> list[dict[str, Any]]:
        return [t for t in self.tasks if requirement_id in (t.get("requirement_ids") or [])]


# ---------------------------------------------------------------- public shapes


def public_requirement(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "requirement_id": item["requirement_id"],
        "project_id": item.get("project_id"),
        "number": int(item.get("number", 0)),
        "key": item.get("key"),
        "title": item.get("title"),
        "description": item.get("description"),
        "business_justification": item.get("business_justification"),
        "acceptance_criteria": plain(item.get("acceptance_criteria") or []),
        "type": item.get("type"),
        "priority": item.get("priority"),
        "status": item.get("status", "draft"),
        "version": int(item.get("version", 1)),
        "test_case_ids": list(item.get("test_case_ids") or []),
        "defect_ids": list(item.get("defect_ids") or []),
        "repositories": list(item.get("repositories") or []),
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
        "updated_at": item.get("updated_at"),
        "updated_by": item.get("updated_by"),
    }


def requirement_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "requirement_id": item["requirement_id"],
        "key": item.get("key"),
        "title": item.get("title"),
        "type": item.get("type"),
        "priority": item.get("priority"),
        "status": item.get("status", "draft"),
        "version": int(item.get("version", 1)),
    }


def public_version(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "requirement_id": item["requirement_id"],
        "version": int(item.get("version", 1)),
        "title": item.get("title"),
        "description": item.get("description"),
        "business_justification": item.get("business_justification"),
        "acceptance_criteria": plain(item.get("acceptance_criteria") or []),
        "type": item.get("type"),
        "priority": item.get("priority"),
        "created_at": item.get("created_at"),
        "created_by": item.get("created_by"),
    }


def public_history(item: dict[str, Any]) -> dict[str, Any]:
    keys = ("type", "from", "to", "reason", "fields", "version", "actor", "at")
    return {k: plain(item[k]) for k in keys if k in item}


# ---------------------------------------------------------------- validation


def _criteria(value: Any, issues: c.Issues, existing: list[dict[str, Any]] | None = None) -> list[dict] | None:
    if not isinstance(value, list) or len(value) > MAX_CRITERIA:
        issues.add("acceptance_criteria", f"must be a list of at most {MAX_CRITERIA} criteria")
        return None
    used = {str(e.get("id")) for e in existing or [] if isinstance(e, dict)}
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for idx, entry in enumerate(value):
        if isinstance(entry, str):
            entry = {"text": entry}
        if not isinstance(entry, dict) or set(entry) - {"id", "text"}:
            issues.add(f"acceptance_criteria[{idx}]", "must be an object with text (and optional id)")
            return None
        text = c.text(entry, "text", 1000, issues, required=True, multiline=True)
        if text is None:
            return None
        cid = entry.get("id")
        if cid is not None and (not isinstance(cid, str) or not CRITERION_ID_RE.match(cid) or cid in seen):
            issues.add(f"acceptance_criteria[{idx}].id", "must be a unique id of 1-32 letters, digits, _ or -")
            return None
        out.append({"id": cid or "", "text": text})
        if cid:
            seen.add(cid)
    counter = 1
    for entry in out:
        if not entry["id"]:
            while f"ac{counter}" in seen or f"ac{counter}" in used:
                counter += 1
            entry["id"] = f"ac{counter}"
            seen.add(entry["id"])
    return out


def _id_list(payload: dict, name: str, kind: str, issues: c.Issues) -> list[str]:
    value = c.string_list(payload, name, issues, max_items=MAX_LINKS, max_length=40) or []
    for idx, entry in enumerate(value):
        if not qa_common.is_id(kind, entry):
            issues.add(f"{name}[{idx}]", f"must be a {kind} id")
            return []
    return value


def _validate(payload: dict[str, Any], *, creating: bool, current: dict[str, Any] | None = None) -> dict[str, Any]:
    issues = c.Issues()
    for key in payload:
        if key not in INPUT_FIELDS:
            issues.add(key, "change status with the transition endpoint" if key == "status" else "unknown field")
    out: dict[str, Any] = {}
    if creating or "title" in payload:
        out["title"] = c.text(payload, "title", 200, issues, required=True)
    for name, limit in (("description", 10000), ("business_justification", 5000)):
        if name in payload:
            out[name] = c.text(payload, name, limit, issues, multiline=True)
    for name, allowed, default in (
        ("type", c.REQUIREMENT_TYPES, "functional"),
        ("priority", REQUIREMENT_PRIORITIES, "medium"),
    ):
        if creating or name in payload:
            if not creating and payload.get(name) in (None, ""):
                issues.add(name, "cannot be cleared")
                continue
            out[name] = c.choice(payload, name, allowed, issues, default=default if creating else None)
    if "acceptance_criteria" in payload:
        crit = _criteria(payload["acceptance_criteria"] or [], issues, (current or {}).get("acceptance_criteria"))
        out["acceptance_criteria"] = crit if crit is not None else []
    for name, kind in (("test_case_ids", "case"), ("defect_ids", "defect")):
        if name in payload:
            out[name] = _id_list(payload, name, kind, issues)
    if "repositories" in payload:
        repos = c.string_list(payload, "repositories", issues, max_items=MAX_REPOSITORIES, max_length=201) or []
        for idx, repo in enumerate(repos):
            if not c.REPO_FULL_NAME_RE.match(repo):
                issues.add(f"repositories[{idx}]", "must be a repository full name (owner/name)")
                break
        out["repositories"] = repos
    c.expected_version(payload, issues)
    issues.raise_if_any()
    return out


def check_qa_links(account_id: str, project_id: str, fields: dict[str, Any]) -> None:
    """Linked test cases / defects / plans must exist in the same project's QA data (422 otherwise)."""
    from qa.keys import PLAN

    qa_pk = qa_partition(account_id, project_id)
    issues = c.Issues()
    for name, prefix, label in (
        ("test_case_ids", CASE, "test case"),
        ("defect_ids", DEFECT, "defect"),
        ("test_plan_ids", PLAN, "test plan"),
    ):
        ids = fields.get(name) or []
        if not ids:
            continue
        found = batch_get(qa_pk, [f"{prefix}{i}" for i in ids])
        for idx, entry in enumerate(ids):
            item = found.get(f"{prefix}{entry}")
            if not item or item.get("account_id", account_id) != account_id:
                issues.add(f"{name}[{idx}]", f"{label} not found in this project")
                break
    issues.raise_if_any()


# ---------------------------------------------------------------- reads


def get_requirement_item(pk: str, requirement_id: str, *, consistent: bool = False) -> dict[str, Any]:
    c.check_id("requirement", requirement_id, "Requirement")
    return c.must_get(pk, f"{REQ}{requirement_id}", "Requirement", consistent=consistent)


def load_requirements(account_id: str, project_id: str) -> list[dict[str, Any]]:
    """Bounded, account-checked read of a project's requirement heads."""
    pk = c.work_pk(account_id, project_id)
    return [r for r in c.load_all(pk, REQ) if r.get("account_id", account_id) == account_id]


def verification_blockers(req: dict[str, Any], data: ProjectData) -> list[str]:
    """Why ``req`` cannot be verified (empty when every rule holds)."""
    blockers: list[str] = []
    linked = data.linked_tasks(req["requirement_id"])
    if not linked:
        blockers.append("No tasks are linked to this requirement; implementation alone never verifies it.")
    else:
        active = [t for t in linked if t.get("status") not in INACTIVE_TASK_STATUSES]
        if not active:
            blockers.append("Every linked task is cancelled or archived.")
        for task in active:
            if task.get("status") not in c.DONE_STATUSES:
                blockers.append(f"{task.get('key')} is {task.get('status')}; it must be verified or completed.")
    for case_id in req.get("test_case_ids") or []:
        result = data.case_result(case_id)
        if result == "passed":
            continue
        title = (data.cases.get(case_id) or {}).get("title") or case_id
        if result == "missing":
            blockers.append(f"Linked test case {case_id} no longer exists.")
        elif result == "not_run":
            blockers.append(f"Linked test case '{title}' has no finalized QA result.")
        else:
            blockers.append(f"Linked test case '{title}' latest QA result is {result}.")
    return blockers


def allowed_transitions(req: dict[str, Any], data: ProjectData) -> list[dict[str, Any]]:
    current = req.get("status", "draft")
    out = []
    for target in c.REQUIREMENT_STATUSES:
        if target not in c.REQUIREMENT_TRANSITIONS.get(current, frozenset()):
            continue
        if target == "verified":
            blockers = verification_blockers(req, data)
            out.append({"to": target, "allowed": not blockers, "reason": " ".join(blockers) or None})
        else:
            out.append({"to": target, "allowed": True, "reason": None})
    return out


def _detail(account_id: str, project_id: str, item: dict[str, Any]) -> dict[str, Any]:
    data = ProjectData(account_id, project_id)
    out = public_requirement(item)
    out["tasks"] = [task_summary(t) for t in data.linked_tasks(item["requirement_id"])]
    out["allowed_transitions"] = allowed_transitions(item, data)
    out["test_cases"] = [
        {"case_id": cid, "title": (data.cases.get(cid) or {}).get("title"), "latest_result": data.case_result(cid)}
        for cid in out["test_case_ids"]
    ]
    out["defects"] = [
        {k: data.defects[did].get(k) for k in ("defect_id", "key", "title", "status", "severity")}
        for did in out["defect_ids"]
        if did in data.defects
    ]
    history = c.load_all(data.work_pk, f"{REQHIST}{item['requirement_id']}#", maximum=MAX_HISTORY, forward=False)
    out["history"] = [public_history(h) for h in history]
    return out


# ---------------------------------------------------------------- writes


def _history(pk: str, account_id: str, project_id: str, requirement_id: str, entry: dict[str, Any]) -> dict:
    item = {
        "pk": pk,
        "sk": f"{REQHIST}{requirement_id}#{ulid()}",
        "account_id": account_id,
        "project_id": project_id,
        "requirement_id": requirement_id,
        **{k: v for k, v in entry.items() if v not in (None, "", [])},
    }
    return put_op(item)


def _snapshot(pk: str, account_id: str, project_id: str, head: dict[str, Any], actor: str, ts: str) -> dict:
    item = {
        "pk": pk,
        "sk": req_version_sk(head["requirement_id"], head["version"]),
        "account_id": account_id,
        "project_id": project_id,
        "requirement_id": head["requirement_id"],
        "version": head["version"],
        "created_at": ts,
        "created_by": actor[:200],
        **{k: head.get(k) for k in c.REQUIREMENT_CONTENT_FIELDS if head.get(k) is not None},
    }
    return put_op(item)


def create_requirement(account_id: str, project_id: str, payload: Any, actor: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    fields = _validate(payload, creating=True)
    check_qa_links(account_id, project_id, fields)
    requirement_id = c.new_id("requirement")
    number = next_number(pk, REQ_SEQ_SK)
    ts = now_iso()
    item: dict[str, Any] = {
        **{k: v for k, v in fields.items() if v is not None},
        "pk": pk,
        "sk": f"{REQ}{requirement_id}",
        "account_id": account_id,
        "project_id": project_id,
        "requirement_id": requirement_id,
        "number": number,
        "key": f"REQ-{number}",
        "status": "draft",
        "version": 1,
        "revision": 1,
        "created_at": ts,
        "created_by": actor[:200],
        "updated_at": ts,
        "updated_by": actor[:200],
    }
    for name in ("acceptance_criteria", *LINK_FIELDS):
        item.setdefault(name, [])
    transact_or_conflict(
        [
            put_op(item),
            _snapshot(pk, account_id, project_id, item, actor, ts),
            _history(
                pk,
                account_id,
                project_id,
                requirement_id,
                {"type": "created", "to": "draft", "version": 1, "actor": actor[:200], "at": ts},
            ),
        ],
        "requirement",
    )
    record_activity(
        account_id,
        type="work.requirement_created",
        title=f"Requirement {item['key']} created: {item['title']}",
        project_ids=[project_id],
        actor=actor,
        details={"requirement_id": requirement_id, "key": item["key"]},
    )
    return public_requirement(item)


def update_requirement(account_id: str, project_id: str, requirement_id: str, payload: Any, actor: str) -> dict:
    pk = c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    item = get_requirement_item(pk, requirement_id, consistent=True)
    fields = _validate(payload, creating=False, current=item)
    c.check_expected(item, payload.get("expected_version"), "requirement")
    check_qa_links(account_id, project_id, {k: v for k, v in fields.items() if k in ("test_case_ids", "defect_ids")})
    sets: dict[str, Any] = {}
    removes: list[str] = []
    changes: list[str] = []
    for key, value in fields.items():
        before = plain(item.get(key))
        if value is None:
            if before is not None:
                removes.append(key)
                changes.append(key)
        elif value != before:
            sets[key] = value
            changes.append(key)
    if not changes:
        return _detail(account_id, project_id, item)
    content_changed = any(k in c.REQUIREMENT_CONTENT_FIELDS for k in changes)
    ts = now_iso()
    version = int(item.get("version", 1))
    revision = int(item.get("revision", 1))
    new_version = version + 1 if content_changed else version
    sets.update({"updated_at": ts, "updated_by": actor[:200], "version": new_version, "revision": revision + 1})
    ops = [
        update_op(
            pk,
            item["sk"],
            sets=sets,
            removes=removes or None,
            condition="attribute_exists(sk) AND revision = :rev",
            condition_values={":rev": revision},
        )
    ]
    if content_changed:
        head = {**plain(item), **sets}
        for key in removes:
            head.pop(key, None)
        ops.append(_snapshot(pk, account_id, project_id, head, actor, ts))
    ops.append(
        _history(
            pk,
            account_id,
            project_id,
            requirement_id,
            {"type": "update", "fields": sorted(changes), "version": new_version, "actor": actor[:200], "at": ts},
        )
    )
    transact_or_conflict(ops, "requirement")
    record_activity(
        account_id,
        type="work.requirement_updated",
        title=f"Requirement {item.get('key')} updated" + (f" (version {new_version})" if content_changed else ""),
        project_ids=[project_id],
        actor=actor,
        details={"requirement_id": requirement_id, "fields": sorted(changes), "version": new_version},
    )
    return _detail(account_id, project_id, get_requirement_item(pk, requirement_id, consistent=True))


def transition_requirement(account_id: str, project_id: str, requirement_id: str, payload: Any, actor: str) -> dict:
    pk = c.work_pk(account_id, project_id)
    payload = c.body_object(payload)
    issues = c.Issues()
    for key in payload:
        if key not in ("to", "reason", "expected_version"):
            issues.add(key, "unknown field")
    target = c.choice(payload, "to", c.REQUIREMENT_STATUSES, issues, required=True)
    reason = c.text(payload, "reason", 1000, issues, multiline=True)
    c.expected_version(payload, issues)
    issues.raise_if_any()
    item = get_requirement_item(pk, requirement_id, consistent=True)
    c.check_expected(item, payload.get("expected_version"), "requirement")
    current = item.get("status", "draft")
    if target not in c.REQUIREMENT_TRANSITIONS.get(current, frozenset()):
        raise conflict(f"A requirement cannot move from {current} to {target}.", "invalid_transition")
    if target == "verified":
        blockers = verification_blockers(item, ProjectData(account_id, project_id))
        if blockers:
            raise conflict("The requirement cannot be verified yet. " + " ".join(blockers), "verification_incomplete")
    ts = now_iso()
    revision = int(item.get("revision", 1))
    transact_or_conflict(
        [
            update_op(
                pk,
                item["sk"],
                sets={
                    "status": target,
                    "status_changed_at": ts,
                    "updated_at": ts,
                    "updated_by": actor[:200],
                    "revision": revision + 1,
                },
                condition="attribute_exists(sk) AND revision = :rev",
                condition_values={":rev": revision},
            ),
            _history(
                pk,
                account_id,
                project_id,
                requirement_id,
                {"type": "transition", "from": current, "to": target, "reason": reason, "actor": actor[:200], "at": ts},
            ),
        ],
        "requirement",
    )
    record_activity(
        account_id,
        type="work.requirement_status_changed",
        title=f"Requirement {item.get('key')} moved from {current} to {target}",
        severity="success" if target == "verified" else "info",
        project_ids=[project_id],
        actor=actor,
        details={"requirement_id": requirement_id, "from": current, "to": target},
    )
    return _detail(account_id, project_id, get_requirement_item(pk, requirement_id, consistent=True))


# ---------------------------------------------------------------- list / versions


def list_requirements(account_id: str, project_id: str, params: dict[str, str]) -> tuple[list, dict]:
    pk = c.work_pk(account_id, project_id)
    limit = parse_limit(params.get("limit"), default=25, maximum=100)
    items = [r for r in c.load_all(pk, REQ) if r.get("account_id", account_id) == account_id]
    for name, allowed in (
        ("status", c.REQUIREMENT_STATUSES),
        ("type", c.REQUIREMENT_TYPES),
        ("priority", REQUIREMENT_PRIORITIES),
    ):
        wanted = [s for s in (params.get(name) or "").split(",") if s]
        if any(s not in allowed for s in wanted):
            raise bad_request(f"Unknown {name} filter.", "invalid_filter")
        if wanted:
            items = [r for r in items if r.get(name) in wanted]
    if params.get("q"):
        q = params["q"].strip().lower()[:200]
        items = [
            r
            for r in items
            if q in str(r.get("title") or "").lower()
            or q == str(r.get("key") or "").lower()
            or q in str(r.get("description") or "").lower()
        ]
    sort = params.get("sort") or "number"
    if sort not in ("number", "-number", "-updated_at", "priority", "status"):
        raise bad_request("sort must be number, -number, -updated_at, priority or status.", "invalid_sort")
    if sort == "priority":
        rank = {p: i for i, p in enumerate(REQUIREMENT_PRIORITIES)}
        items.sort(key=lambda r: (rank.get(r.get("priority"), 9), int(r.get("number", 0))))
    elif sort == "status":
        rank = {s: i for i, s in enumerate(c.REQUIREMENT_STATUSES)}
        items.sort(key=lambda r: (rank.get(r.get("status"), 99), int(r.get("number", 0))))
    elif sort == "-updated_at":
        items.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    else:
        items.sort(key=lambda r: int(r.get("number", 0)), reverse=sort == "-number")
    offset = decode_offset_cursor(params.get("cursor"), c.MAX_ITEMS_LOADED)
    page = items[offset : offset + limit]
    nxt = offset + limit
    return [public_requirement(r) for r in page], {
        "limit": limit,
        "next_cursor": encode_cursor("off", nxt) if nxt < len(items) else None,
    }


def list_versions(account_id: str, project_id: str, requirement_id: str) -> list[dict[str, Any]]:
    pk = c.work_pk(account_id, project_id)
    get_requirement_item(pk, requirement_id)
    items = c.load_all(pk, f"{REQV}{requirement_id}#", maximum=MAX_VERSIONS, forward=False)
    return [public_version(v) for v in items]


def get_version(account_id: str, project_id: str, requirement_id: str, raw_version: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    get_requirement_item(pk, requirement_id)
    if not isinstance(raw_version, str) or not raw_version.isdigit() or len(raw_version) > 6 or int(raw_version) < 1:
        raise not_found("Requirement version not found.")
    item = c.get_item(pk, req_version_sk(requirement_id, int(raw_version)))
    if not item:
        raise not_found("Requirement version not found.")
    return public_version(item)


# ---------------------------------------------------------------- traceability


def _task_explanation(task: dict[str, Any], prs: list[dict], automated: dict, manual: dict) -> str:
    parts = [f"{task.get('key')} is {task.get('status')}"]
    if prs:
        merged = sum(1 for pr in prs if pr.get("merged"))
        unknown = sum(1 for pr in prs if not pr.get("synced"))
        parts.append(
            f"{merged} of {len(prs)} linked pull request(s) merged"
            + (f" ({unknown} with unknown state)" if unknown else "")
        )
    else:
        parts.append("no linked pull requests")
    if automated["reports"]:
        parts.append(f"latest automated reports per suite: {automated['passed']} passed, {automated['failed']} failed")
    else:
        parts.append("no automated reports matched its commits or branches")
    if sum(manual.values()):
        parts.append(f"manual QA: {manual['passed']} passed, {manual['failed']} failed, {manual['not_run']} not run")
    return "; ".join(parts) + "."


def trace(req: dict[str, Any], data: ProjectData) -> dict[str, Any]:
    """Requirement → tasks → pull requests → automated results → manual QA → verdict (read-only)."""
    explanation: list[str] = []
    linked = data.linked_tasks(req["requirement_id"])
    rows = []
    failing = False
    for task in linked:
        prs = data.task_pull_requests(task)
        automated = data.automated(task)
        manual = data.manual(list(task.get("test_case_ids") or []))
        rows.append(
            {
                "task": task_summary(task),
                "pull_requests": [
                    {k: pr.get(k) for k in ("repository", "number", "title", "state", "merged", "url", "synced")}
                    for pr in prs
                ],
                "automated": automated,
                "manual": manual,
                "verified": task.get("status") in c.DONE_STATUSES,
            }
        )
        explanation.append(_task_explanation(task, prs, automated, manual))
        if task.get("status") not in INACTIVE_TASK_STATUSES and (
            task.get("status") == "qa_failed" or automated["failed"] or manual["failed"]
        ):
            failing = True
    test_cases = []
    for case_id in req.get("test_case_ids") or []:
        result = data.case_result(case_id)
        title = (data.cases.get(case_id) or {}).get("title") or case_id
        test_cases.append({"case_id": case_id, "title": title, "latest_result": result})
        if result in ("failed", "blocked"):
            failing = True
    defect_ids = list(
        dict.fromkeys([*(req.get("defect_ids") or []), *(d for t in linked for d in t.get("defect_ids") or [])])
    )
    open_defects = closed_defects = 0
    for did in defect_ids:
        defect = data.defects.get(did)
        if defect is None:
            continue
        if defect.get("status") in qa_common.DEFECT_OPEN_STATUSES:
            open_defects += 1
        else:
            closed_defects += 1
    blockers = verification_blockers(req, data)
    active = [t for t in linked if t.get("status") not in INACTIVE_TASK_STATUSES]
    if not linked:
        verdict = "not_started"
        explanation.insert(0, "No tasks are linked; code alone never verifies a requirement.")
    elif not active:
        verdict = "unknown"
    elif failing or open_defects:
        verdict = "failing"
    elif not blockers:
        verdict = "verified"
    elif all(t.get("status") in ("backlog", "planning", "ready_for_development") for t in active):
        verdict = "not_started"
    else:
        verdict = "in_progress"
    if test_cases:
        passed = sum(1 for t in test_cases if t["latest_result"] == "passed")
        explanation.append(f"{passed} of {len(test_cases)} linked test case(s) have a passing latest QA result.")
    else:
        explanation.append("No test cases are linked to the requirement; verification relies on its tasks.")
    if open_defects:
        explanation.append(f"{open_defects} linked defect(s) are still open.")
    if blockers and linked:
        explanation.append("Not verifiable yet: " + " ".join(blockers))
    elif not blockers:
        explanation.append("Every verification rule holds: linked tasks are verified/completed and linked tests pass.")
    if req.get("status") == "verified" and blockers:
        explanation.append(
            "The requirement is marked verified, but the current evidence no longer satisfies every rule."
        )
    return {
        "requirement": requirement_summary(req),
        "tasks": rows,
        "test_cases": test_cases,
        "defects": {"open": open_defects, "closed": closed_defects},
        "verdict": verdict,
        "explanation": explanation,
    }


def requirement_trace(account_id: str, project_id: str, requirement_id: str) -> dict[str, Any]:
    pk = c.work_pk(account_id, project_id)
    item = get_requirement_item(pk, requirement_id)
    return trace(item, ProjectData(account_id, project_id))


def traceability_matrix(account_id: str, project_id: str, params: dict[str, str]) -> dict[str, Any]:
    c.work_pk(account_id, project_id)
    data = ProjectData(account_id, project_id)
    items = data.requirements
    if params.get("include_archived") != "true":
        items = [r for r in items if r.get("status") != "archived"]
    items = sorted(items, key=lambda r: int(r.get("number", 0)))
    return {
        "items": [trace(r, data) for r in items[:MAX_TRACE_REQUIREMENTS]],
        "truncated": len(items) > MAX_TRACE_REQUIREMENTS,
    }


# ---------------------------------------------------------------- routes


def list_route(ctx):
    items, pagination = list_requirements(ctx.account_id, ctx.path("projectId"), ctx.params)
    return ok({"items": items}, pagination=pagination)


def create_route(ctx):
    ctx.require_active()
    return ok(create_requirement(ctx.account_id, ctx.path("projectId"), ctx.json_body(65536), ctx.actor), status=201)


def get_route(ctx):
    pk = c.work_pk(ctx.account_id, ctx.path("projectId"))
    item = get_requirement_item(pk, ctx.path("requirementId"))
    return ok(_detail(ctx.account_id, ctx.path("projectId"), item))


def patch_route(ctx):
    ctx.require_active()
    return ok(
        update_requirement(
            ctx.account_id, ctx.path("projectId"), ctx.path("requirementId"), ctx.json_body(65536), ctx.actor
        )
    )


def transition_route(ctx):
    ctx.require_active()
    return ok(
        transition_requirement(
            ctx.account_id, ctx.path("projectId"), ctx.path("requirementId"), ctx.json_body(), ctx.actor
        )
    )


def versions_route(ctx):
    return ok({"items": list_versions(ctx.account_id, ctx.path("projectId"), ctx.path("requirementId"))})


def version_route(ctx):
    return ok(get_version(ctx.account_id, ctx.path("projectId"), ctx.path("requirementId"), ctx.path("version")))


def trace_route(ctx):
    return ok(requirement_trace(ctx.account_id, ctx.path("projectId"), ctx.path("requirementId")))


def matrix_route(ctx):
    return ok(traceability_matrix(ctx.account_id, ctx.path("projectId"), ctx.params))


_P = "/v1/projects/{projectId}"
ROUTES = {
    f"GET {_P}/requirements": list_route,
    f"POST {_P}/requirements": create_route,
    f"GET {_P}/requirements/{{requirementId}}": get_route,
    f"PATCH {_P}/requirements/{{requirementId}}": patch_route,
    f"POST {_P}/requirements/{{requirementId}}/transition": transition_route,
    f"GET {_P}/requirements/{{requirementId}}/versions": versions_route,
    f"GET {_P}/requirements/{{requirementId}}/versions/{{version}}": version_route,
    f"GET {_P}/requirements/{{requirementId}}/traceability": trace_route,
    f"GET {_P}/traceability": matrix_route,
}

__all__ = [
    "ROUTES",
    "ProjectData",
    "batch_get",
    "check_qa_links",
    "load_requirements",
    "public_requirement",
    "requirement_summary",
    "trace",
    "verification_blockers",
]
