"""QA Manager regression: glob translation, rules, deterministic recommendations, GitHub files, decisions."""

from __future__ import annotations

import urllib.parse

import pytest

from backend_helpers import dash, process_github
from qa.common import new_id
from qa.keys import qa_partition
from qa.regression import glob_match, glob_to_regex
from shared import db

INST = 3003
REPO_ID = 777001
FEAT_SHA = "b" * 40
BASE = "/v1/qa/projects/{projectId}/regression"


# ---------------------------------------------------------------- helpers


def account_id(sub: str = "user-a") -> str:
    from accounts.service import find_account_id_for_user

    dash("GET /v1/account", sub)
    return find_account_id_for_user(sub)


def make_project(sub: str = "user-a", name: str = "Game") -> str:
    status, body = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, body
    return body["data"]["project_id"]


def put_case(sub: str, project_id: str, title: str, **fields) -> str:
    case_id = new_id("case")
    item = {
        "pk": qa_partition(account_id(sub), project_id),
        "sk": f"CASE#{case_id}",
        "account_id": account_id(sub),
        "project_id": project_id,
        "case_id": case_id,
        "title": title,
        "priority": fields.pop("priority", "medium"),
        "test_type": fields.pop("test_type", "manual"),
        "status": fields.pop("status", "active"),
        "tags": fields.pop("tags", []),
        "source_paths": fields.pop("source_paths", []),
        "repositories": fields.pop("repositories", []),
        "current_version": 1,
        "version": 1,
        **fields,
    }
    db.platform_table().put_item(Item=item)
    return case_id


def put_plan(sub: str, project_id: str, name: str, subsystem: str, case_ids: list[str]) -> str:
    plan_id = new_id("plan")
    pk = qa_partition(account_id(sub), project_id)
    table = db.platform_table()
    table.put_item(
        Item={
            "pk": pk,
            "sk": f"PLAN#{plan_id}",
            "account_id": account_id(sub),
            "project_id": project_id,
            "plan_id": plan_id,
            "name": name,
            "subsystem": subsystem,
            "status": "ready",
            "version": 1,
        }
    )
    for pos, cid in enumerate(case_ids, 1):
        table.put_item(
            Item={"pk": pk, "sk": f"PLANCASE#{plan_id}#{cid}", "plan_id": plan_id, "case_id": cid, "position": pos}
        )
    return plan_id


def rule(project_id: str, sub: str = "user-a", expect: int = 201, **fields):
    payload = {"name": "QA backend", "file_patterns": ["backend/qa/**"], **fields}
    status, body = dash(f"POST {BASE}/rules", sub, path_params={"projectId": project_id}, body=payload)
    assert status == expect, body
    return body["data"] if status < 300 else body


def recommend(project_id: str, sub: str = "user-a", expect: int = 201, **payload):
    status, body = dash(f"POST {BASE}/recommendations", sub, path_params={"projectId": project_id}, body=payload)
    assert status == expect, body
    return body["data"] if status < 300 else body


def decide(project_id: str, rec_id: str, sub: str = "user-a", **payload):
    return dash(
        f"POST {BASE}/recommendations/{{recId}}/decision",
        sub,
        path_params={"projectId": project_id, "recId": rec_id},
        body=payload,
    )


# ---------------------------------------------------------------- glob translator


@pytest.mark.parametrize(
    "pattern,path,expected",
    [
        ("backend/qa/**", "backend/qa/plans.py", True),
        ("backend/qa/**", "backend/qa/sub/deep/x.py", True),
        ("backend/qa/**", "backend/qaz/x.py", False),
        ("backend/qa/**", "frontend/backend/qa/x.py", False),
        ("backend/*.py", "backend/app.py", True),
        ("backend/*.py", "backend/qa/app.py", False),
        ("**/test_*.py", "test_a.py", True),
        ("**/test_*.py", "backend/tests/test_a.py", True),
        ("src/**/index.ts", "src/index.ts", True),
        ("src/**/index.ts", "src/a/b/index.ts", True),
        ("src/**/index.ts", "src/a/b/index.tsx", False),
        ("*.tsx", "frontend/src/App.tsx", True),
        ("*.tsx", "App.tsx", True),
        ("*.tsx", "App.ts", False),
        ("/*.md", "README.md", True),
        ("/*.md", "docs/README.md", False),
        ("file?.txt", "file1.txt", True),
        ("file?.txt", "file12.txt", False),
        ("a?b", "a/b", False),
        ("a/*", "a/b/c", False),
        ("backend/qa", "backend/qa/plans.py", True),
        ("backend/qa", "backend/qa", True),
        ("backend/qa", "backend/qa_old/x.py", False),
        ("docs/", "docs/a/b.md", True),
        ("src/[ab].ts", "src/a.ts", True),
        ("src/[!ab].ts", "src/a.ts", False),
        ("src/[!ab].ts", "src/c.ts", True),
        ("src/*.{ts,tsx}", "src/x.tsx", True),
        ("src/*.{ts,tsx}", "src/x.js", False),
        ("backend/**.py", "backend/a/b.py", True),
        ("a.b", "axb", False),
        ("a+b/c", "a+b/c", True),
    ],
)
def test_glob_semantics(pattern, path, expected):
    assert glob_match(pattern, path) is expected, glob_to_regex(pattern)


@pytest.mark.parametrize("bad", ["src/[ab", "src/{a,b", "src/{a,{b}}", "[/]"])
def test_invalid_globs_raise(bad):
    with pytest.raises(ValueError):
        glob_to_regex(bad)


# ---------------------------------------------------------------- rules


def test_rule_crud_versioning_and_audit(aws):
    pid = make_project()
    created = rule(pid, description="Backend QA", repositories=["acme/web"], tags=["qa"])
    assert created["rule_id"].startswith("rrl_") and created["version"] == 1 and created["enabled"] is True
    assert created["project_id"] == pid and "account_id" not in created and "pk" not in created
    status, body = dash(f"GET {BASE}/rules", path_params={"projectId": pid})
    assert status == 200 and [r["rule_id"] for r in body["data"]["items"]] == [created["rule_id"]]

    path = {"projectId": pid, "ruleId": created["rule_id"]}
    status, body = dash(
        f"PATCH {BASE}/rules/{{ruleId}}", path_params=path, body={"enabled": False, "expected_version": 1}
    )
    assert status == 200 and body["data"]["enabled"] is False and body["data"]["version"] == 2
    status, body = dash(f"PATCH {BASE}/rules/{{ruleId}}", path_params=path, body={"name": "x", "expected_version": 1})
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, body = dash(f"PATCH {BASE}/rules/{{ruleId}}", path_params=path, body={"description": ""})
    assert status == 200 and "description" not in body["data"]

    status, body = dash(f"DELETE {BASE}/rules/{{ruleId}}", path_params=path)
    assert status == 200 and body["data"] == {"deleted": True}
    status, body = dash(f"GET {BASE}/rules", path_params={"projectId": pid})
    assert body["data"]["items"] == []
    status, _ = dash(f"DELETE {BASE}/rules/{{ruleId}}", path_params=path)
    assert status == 404
    _, audit = dash("GET /v1/audit")
    actions = [e["action"] for e in audit["data"]["items"]]
    assert "qa.regression_rule_created" in actions and "qa.regression_rule_deleted" in actions


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"file_patterns": ["a/**"]}, "name"),
        ({"name": "r"}, "file_patterns"),
        ({"name": "r", "file_patterns": []}, "file_patterns"),
        ({"name": "r", "file_patterns": ["src/[ab"]}, "file_patterns[0]"),
        ({"name": "r", "file_patterns": ["has space/*"]}, "file_patterns[0]"),
        ({"name": "r", "file_patterns": ["a/**"], "repositories": ["not a repo"]}, "repositories[0]"),
        ({"name": "r", "file_patterns": ["a/**"], "case_ids": ["tc_" + "0" * 26]}, "case_ids[0]"),
        (
            {"name": "r", "file_patterns": ["a/**"], "depends_on_rule_ids": ["rrl_" + "0" * 26]},
            "depends_on_rule_ids[0]",
        ),
        ({"name": "r", "file_patterns": ["a/**"], "enabled": "yes"}, "enabled"),
        ({"name": "r", "file_patterns": ["a/**"], "account_id": "x"}, "account_id"),
    ],
)
def test_rule_validation(aws, payload, field):
    pid = make_project()
    status, body = dash(f"POST {BASE}/rules", path_params={"projectId": pid}, body=payload)
    assert status == 422, body
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_rule_dependencies_reject_self_cycles_and_deep_chains(aws):
    pid = make_project()
    a = rule(pid, name="A")
    b = rule(pid, name="B", depends_on_rule_ids=[a["rule_id"]])
    path = {"projectId": pid, "ruleId": a["rule_id"]}
    status, body = dash(
        f"PATCH {BASE}/rules/{{ruleId}}", path_params=path, body={"depends_on_rule_ids": [a["rule_id"]]}
    )
    assert status == 422
    status, body = dash(
        f"PATCH {BASE}/rules/{{ruleId}}", path_params=path, body={"depends_on_rule_ids": [b["rule_id"]]}
    )
    assert status == 422 and "cycle" in body["error"]["details"][0]["issue"]
    chain = [a]
    for i in range(5):
        chain.append(rule(pid, name=f"C{i}", depends_on_rule_ids=[chain[-1]["rule_id"]]))
    body = rule(pid, name="too deep", expect=422, depends_on_rule_ids=[chain[-1]["rule_id"]])
    assert "deeper" in body["error"]["details"][0]["issue"]


def test_rule_limit(aws, monkeypatch):
    from qa import regression

    monkeypatch.setattr(regression, "MAX_RULES", 2)
    pid = make_project()
    rule(pid, name="1")
    rule(pid, name="2")
    body = rule(pid, name="3", expect=409)
    assert body["error"]["code"] == "rule_limit_reached"


def test_rules_and_recommendations_are_account_isolated(aws):
    pid = make_project()
    created = rule(pid)
    rec = recommend(pid, changed_files=["backend/qa/plans.py"])
    for route, params, payload in [
        (f"GET {BASE}/rules", {"projectId": pid}, None),
        (f"POST {BASE}/rules", {"projectId": pid}, {"name": "x", "file_patterns": ["a"]}),
        (f"PATCH {BASE}/rules/{{ruleId}}", {"projectId": pid, "ruleId": created["rule_id"]}, {"name": "x"}),
        (f"DELETE {BASE}/rules/{{ruleId}}", {"projectId": pid, "ruleId": created["rule_id"]}, None),
        (f"GET {BASE}/recommendations", {"projectId": pid}, None),
        (f"POST {BASE}/recommendations", {"projectId": pid}, {"changed_files": ["a"]}),
        (f"GET {BASE}/recommendations/{{recId}}", {"projectId": pid, "recId": rec["recommendation_id"]}, None),
        (
            f"POST {BASE}/recommendations/{{recId}}/decision",
            {"projectId": pid, "recId": rec["recommendation_id"]},
            {"decision": "reject"},
        ),
    ]:
        status, _ = dash(route, "user-b", path_params=params, body=payload)
        assert status == 404, route
    # Account B's own project with the same ids still sees nothing of A.
    pid_b = make_project("user-b")
    status, body = dash(
        f"GET {BASE}/recommendations/{{recId}}",
        "user-b",
        path_params={"projectId": pid_b, "recId": rec["recommendation_id"]},
    )
    assert status == 404
    status, body = dash(f"GET {BASE}/rules", "user-b", path_params={"projectId": pid_b})
    assert body["data"]["items"] == []
    status, body = dash(
        f"PATCH {BASE}/rules/{{ruleId}}",
        "user-b",
        path_params={"projectId": pid_b, "ruleId": created["rule_id"]},
        body={},
    )
    assert status == 404
    # A's data is untouched.
    status, body = dash(f"GET {BASE}/rules", path_params={"projectId": pid})
    assert [r["name"] for r in body["data"]["items"]] == ["QA backend"]


# ---------------------------------------------------------------- recommendations (manual)


def test_manual_recommendation_matches_rules_and_source_paths(aws):
    pid = make_project()
    explicit = put_case("user-a", pid, "Explicit case", priority="low")
    by_feature = put_case("user-a", pid, "Feature case", feature="Plans")
    by_tag = put_case("user-a", pid, "Tag case", tags=["checkout"], priority="critical")
    in_plan = put_case("user-a", pid, "Plan case")
    by_path = put_case("user-a", pid, "Path case", source_paths=["frontend/src/**/*.tsx"])
    other_repo = put_case("user-a", pid, "Other repo case", source_paths=["frontend/**"], repositories=["acme/api"])
    unrelated = put_case("user-a", pid, "Unrelated", feature="Billing", tags=["billing"])
    archived = put_case("user-a", pid, "Archived", feature="Plans", status="archived")
    put_plan("user-a", pid, "Core plan", "Core", [in_plan])

    dep = rule(pid, name="Shared", file_patterns=["nothing/**"], subsystems=["core"])
    main = rule(
        pid,
        name="QA backend",
        case_ids=[explicit],
        features=["plans"],
        tags=["checkout"],
        depends_on_rule_ids=[dep["rule_id"]],
    )
    rule(pid, name="API only", file_patterns=["backend/**"], repositories=["acme/api"], case_ids=[unrelated])
    rule(pid, name="Disabled", file_patterns=["**"], enabled=False, case_ids=[unrelated])

    rec = recommend(
        pid,
        repository="acme/web",
        changed_files=["backend/qa/plans.py", "./frontend/src/pages/Qa.tsx", "README.md", "backend/qa/plans.py"],
    )
    assert rec["changed_files_source"] == "manual" and rec["coverage_complete"] is True
    assert rec["changed_files"] == ["backend/qa/plans.py", "frontend/src/pages/Qa.tsx", "README.md"]
    assert rec["status"] == "proposed" and rec["recommendation_id"].startswith("rrc_")
    assert set(rec["matched_rule_ids"]) == {main["rule_id"], dep["rule_id"]}
    by_id = {c["case_id"]: c for c in rec["cases"]}
    assert set(by_id) == {explicit, by_feature, by_tag, in_plan, by_path}
    assert other_repo not in by_id and unrelated not in by_id and archived not in by_id
    assert rec["cases"][0]["case_id"] == by_tag  # critical first
    assert any('Rule "QA backend" matched backend/qa/plans.py' in r for r in by_id[explicit]["reasons"])
    assert any("via dependency of rule" in r and "Core" in r for r in by_id[in_plan]["reasons"])
    assert by_id[by_path]["reasons"] == ["Case source path frontend/src/**/*.tsx matches frontend/src/pages/Qa.tsx"]
    text = " ".join(rec["explanation"])
    assert "provided manually" in text
    assert "1 changed files are not covered by any rule or case source path: README.md" in text
    assert "deterministic" in text

    status, body = dash(f"GET {BASE}/recommendations", path_params={"projectId": pid})
    assert status == 200 and body["data"]["items"][0]["recommendation_id"] == rec["recommendation_id"]
    status, body = dash(
        f"GET {BASE}/recommendations/{{recId}}", path_params={"projectId": pid, "recId": rec["recommendation_id"]}
    )
    assert status == 200 and body["data"]["cases"] == rec["cases"]
    _, activity = dash("GET /v1/activity")
    assert "qa.regression_recommended" in [e["type"] for e in activity["data"]["items"]]


@pytest.mark.parametrize(
    "payload,field",
    [
        ({}, "changed_files"),
        ({"pull_number": 1}, "repository"),
        ({"repository": "bad repo", "pull_number": 1}, "repository"),
        ({"repository": "a/b", "commit_sha": "xyz"}, "commit_sha"),
        ({"changed_files": "a.py"}, "changed_files"),
        ({"changed_files": ["ok", "bad\u0000"]}, "changed_files[1]"),
        ({"changed_files": ["x"] * 3001}, "changed_files"),
        ({"changed_files": ["a"], "extra": 1}, "extra"),
    ],
)
def test_recommendation_validation(aws, payload, field):
    pid = make_project()
    body = recommend(pid, expect=422, **payload)
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_github_unavailable_marks_coverage_incomplete(aws):
    pid = make_project()
    case_id = put_case("user-a", pid, "Path case", source_paths=["src/**"])
    rec = recommend(pid, repository="acme/web", pull_number=4)
    assert rec["changed_files_source"] == "none" and rec["coverage_complete"] is False
    assert rec["changed_files"] == [] and rec["cases"] == []
    text = " ".join(rec["explanation"])
    assert "Changed-file information was unavailable, so regression coverage cannot be fully determined." in text
    assert "not configured" in text
    # Manual files are used as a fallback but coverage stays incomplete.
    rec = recommend(pid, repository="acme/web", pull_number=4, changed_files=["src/a.py"])
    assert rec["changed_files_source"] == "manual" and rec["coverage_complete"] is False
    assert [c["case_id"] for c in rec["cases"]] == [case_id]


# ---------------------------------------------------------------- recommendations (GitHub)


@pytest.fixture
def tracked(aws, github_app):
    from github import service as github_service

    github_app.add_installation(INST, "acme", codes=("code-r",))
    github_app.add_repo(INST, REPO_ID, "acme/web")
    _, body = dash("GET /v1/github")
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(body["data"]["install_url"]).query)["state"][0]
    status, body = dash(
        "POST /v1/github/installations", body={"code": "code-r", "state": state, "installation_id": INST}
    )
    assert status == 201, body
    status, body = dash("POST /v1/github/repositories", body={"repo_ids": [str(REPO_ID)]})
    assert status == 202, body
    process_github(aws)
    assert github_service.get_repository_item(account_id(), REPO_ID)["tracked"]
    return github_app


def test_recommendation_from_pull_request_files(tracked):
    pid = make_project()
    case_id = put_case("user-a", pid, "QA case")
    rule(pid, case_ids=[case_id], repositories=["acme/web"])
    tracked.set_pull_files("acme/web", 1, ["backend/qa/runs.py", "docs/x.md"])
    before = len(tracked.calls)
    rec = recommend(pid, repository="acme/web", pull_number=1)
    assert rec["changed_files_source"] == "github_pull_request" and rec["coverage_complete"] is True
    assert rec["changed_files"] == ["backend/qa/runs.py", "docs/x.md"]
    assert rec["commit_sha"] == FEAT_SHA and rec["base_sha"] == "a" * 40 and rec["pull_number"] == 1
    assert [c["case_id"] for c in rec["cases"]] == [case_id]
    assert "pull request acme/web#1 (2 files)" in rec["explanation"][0]
    # Read-only: every call made for the recommendation was a GET (plus the token exchange).
    new_calls = tracked.calls[before:]
    assert all(m == "GET" or p.endswith("/access_tokens") for m, p in new_calls)
    assert ("GET", "/repos/acme/web/pulls/1/files") in new_calls


def test_pull_request_file_cap_marks_coverage_incomplete(tracked, monkeypatch):
    from qa import github_files

    monkeypatch.setattr(github_files, "PULL_FILES_CAP", 3)
    pid = make_project()
    tracked.set_pull_files("acme/web", 1, [f"src/f{i}.py" for i in range(5)])
    rec = recommend(pid, repository="acme/web", pull_number=1)
    assert rec["changed_files_source"] == "github_pull_request" and rec["coverage_complete"] is False
    assert len(rec["changed_files"]) == 3
    assert any("at most 3 files" in line for line in rec["explanation"])


def test_recommendation_from_commit_files(tracked):
    pid = make_project()
    case_id = put_case("user-a", pid, "Login case", source_paths=["frontend/login/"])
    tracked.set_commit_files("acme/web", FEAT_SHA, ["frontend/login/Form.tsx"], parent="c" * 40)
    rec = recommend(pid, repository="ACME/web", commit_sha=FEAT_SHA.upper())
    assert rec["changed_files_source"] == "github_commit" and rec["coverage_complete"] is True
    assert rec["repository"] == "acme/web" and rec["commit_sha"] == FEAT_SHA and rec["base_sha"] == "c" * 40
    assert [c["case_id"] for c in rec["cases"]] == [case_id]


def test_commit_at_github_file_limit_is_incomplete(tracked):
    pid = make_project()
    tracked.set_commit_files("acme/web", FEAT_SHA, [f"f{i}.py" for i in range(300)])
    rec = recommend(pid, repository="acme/web", commit_sha=FEAT_SHA)
    assert rec["coverage_complete"] is False and len(rec["changed_files"]) == 300


def test_untracked_repo_and_github_errors_are_unavailable(tracked):
    pid = make_project()
    rec = recommend(pid, repository="acme/other", pull_number=1)
    assert rec["changed_files_source"] == "none" and rec["coverage_complete"] is False
    assert any("not tracked" in line for line in rec["explanation"])
    tracked.fail_status = 502
    rec = recommend(pid, repository="acme/web", commit_sha=FEAT_SHA, changed_files=["x.py"])
    assert rec["changed_files_source"] == "manual" and rec["coverage_complete"] is False
    assert any("Changed-file information was unavailable" in line for line in rec["explanation"])
    tracked.fail_status = None
    rec = recommend(pid, repository="acme/web", pull_number=99)  # unknown PR
    assert rec["changed_files_source"] == "none" and rec["coverage_complete"] is False


# ---------------------------------------------------------------- decisions


def test_approval_creates_plan_and_second_decision_conflicts(aws):
    pid = make_project()
    a = put_case("user-a", pid, "A", source_paths=["src/**"])
    b = put_case("user-a", pid, "B", source_paths=["src/**"])
    rec = recommend(pid, repository="acme/web", changed_files=["src/x.py"])
    assert {c["case_id"] for c in rec["cases"]} == {a, b}

    status, body = decide(pid, rec["recommendation_id"], decision="approve", case_ids=["tc_" + "1" * 26])
    assert status == 422
    status, body = decide(pid, rec["recommendation_id"], decision="maybe")
    assert status == 422

    status, body = decide(
        pid, rec["recommendation_id"], decision="approve", case_ids=[b], plan_name="Hotfix regression"
    )
    assert status == 200, body
    data = body["data"]
    assert data["status"] == "approved" and data["plan_id"].startswith("tpl_")
    assert data["decided_by"] == "user-a" and data["decided_at"]

    pk = qa_partition(account_id(), pid)
    plan = db.platform_table().get_item(Key={"pk": pk, "sk": f"PLAN#{data['plan_id']}"})["Item"]
    assert plan["name"] == "Hotfix regression" and plan["status"] == "ready"
    assert plan["recommendation_id"] == rec["recommendation_id"] and plan["project_id"] == pid
    assert plan["account_id"] == account_id()
    link = db.platform_table().get_item(Key={"pk": pk, "sk": f"PLANCASE#{data['plan_id']}#{b}"}).get("Item")
    assert link and int(link["position"]) == 1
    assert not db.platform_table().get_item(Key={"pk": pk, "sk": f"PLANCASE#{data['plan_id']}#{a}"}).get("Item")

    status, body = decide(pid, rec["recommendation_id"], decision="reject")
    assert status == 409 and body["error"]["code"] == "recommendation_decided"
    status, body = decide(pid, rec["recommendation_id"], decision="approve")
    assert status == 409
    _, audit = dash("GET /v1/audit")
    assert "qa.regression_approved" in [e["action"] for e in audit["data"]["items"]]


def test_reject_records_decision(aws):
    pid = make_project()
    rec = recommend(pid, changed_files=["a.py"])
    status, body = decide(pid, rec["recommendation_id"], decision="reject", note="Not needed")
    assert status == 200 and body["data"]["status"] == "rejected" and "plan_id" not in body["data"]
    status, body = decide(pid, rec["recommendation_id"], decision="reject")
    assert status == 409
    _, audit = dash("GET /v1/audit")
    assert "qa.regression_rejected" in [e["action"] for e in audit["data"]["items"]]


def test_approve_without_cases_is_rejected(aws):
    pid = make_project()
    rec = recommend(pid, changed_files=["a.py"])
    status, _ = decide(pid, rec["recommendation_id"], decision="approve")
    assert status == 422
    # Still proposed: a later decision is possible.
    status, _body = decide(pid, rec["recommendation_id"], decision="reject")
    assert status == 200
