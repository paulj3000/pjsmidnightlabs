from __future__ import annotations

import csv
import io
import json

import pytest
from qa_helpers import create_case, create_project, qa

from backend_helpers import dash
from shared.pagination import encode_cursor


def get_case(pid, cid, sub="user-a"):
    return qa("GET", "/cases/{caseId}", pid, sub, params={"caseId": cid})


def patch_case(pid, cid, body, sub="user-a"):
    return qa("PATCH", "/cases/{caseId}", pid, sub, params={"caseId": cid}, body=body)


def test_create_case_writes_version_one(aws):
    pid = create_project()
    case = create_case(
        pid,
        description="Basic login",
        tags=["auth", "smoke"],
        github_issues=["acme/app#12", "https://github.com/acme/app/issues/13"],
        repositories=["acme/app"],
        source_paths=["backend/auth/**"],
        estimated_minutes=5,
        metadata={"area": "auth"},
    )
    assert case["case_id"].startswith("tc_")
    assert case["current_version"] == 1 and case["version"] == 1 and case["status"] == "active"
    assert case["priority"] == "medium" and case["test_type"] == "manual"
    assert [s["index"] for s in case["steps"]] == [1, 2]
    assert case["requirements"] == []
    status, body = qa("GET", "/cases/{caseId}/versions", pid, params={"caseId": case["case_id"]})
    assert status == 200 and [v["version"] for v in body["data"]["items"]] == [1]
    status, body = qa(
        "GET", "/cases/{caseId}/versions/{version}", pid, params={"caseId": case["case_id"], "version": "1"}
    )
    assert status == 200 and body["data"]["title"] == "Login works"
    assert (
        qa("GET", "/cases/{caseId}/versions/{version}", pid, params={"caseId": case["case_id"], "version": "2"})[0]
        == 404
    )


def test_content_change_creates_new_version_metadata_does_not(aws):
    pid = create_project()
    case = create_case(pid)
    cid = case["case_id"]
    status, body = patch_case(pid, cid, {"metadata": {"k": "v"}, "requirements": ["REQ-1"], "expected_version": 1})
    assert status == 200, body
    assert body["data"]["version"] == 2 and body["data"]["current_version"] == 1
    status, body = patch_case(
        pid, cid, {"steps": [{"instruction": "Only step"}], "change_note": "simplified", "expected_version": 2}
    )
    assert status == 200, body
    assert body["data"]["version"] == 3 and body["data"]["current_version"] == 2
    assert body["data"]["steps"] == [{"index": 1, "instruction": "Only step"}]
    versions = qa("GET", "/cases/{caseId}/versions", pid, params={"caseId": cid})[1]["data"]["items"]
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[0]["change_note"] == "simplified" and len(versions[1]["steps"]) == 2
    # No-op update does not bump anything.
    status, body = patch_case(pid, cid, {"title": "Login works"})
    assert body["data"]["version"] == 3
    # Stale version.
    status, body = patch_case(pid, cid, {"title": "New", "expected_version": 2})
    assert status == 409 and body["error"]["code"] == "version_conflict"


def test_clear_optional_field(aws):
    pid = create_project()
    cid = create_case(pid, description="x", feature="Auth")["case_id"]
    status, body = patch_case(pid, cid, {"description": None, "feature": ""})
    assert status == 200 and "description" not in body["data"] and "feature" not in body["data"]
    assert body["data"]["current_version"] == 2


@pytest.mark.parametrize(
    "payload,field",
    [
        ({}, "title"),
        ({"title": "x" * 201}, "title"),
        ({"title": "t", "priority": "urgent"}, "priority"),
        ({"title": "t", "test_type": "magic"}, "test_type"),
        ({"title": "t", "steps": [{"instruction": ""}]}, "steps[0].instruction"),
        ({"title": "t", "steps": [{"instruction": "x" * 2001}]}, "steps[0].instruction"),
        ({"title": "t", "steps": [{"instruction": "a", "expected_result": "x" * 2001}]}, "steps[0].expected_result"),
        ({"title": "t", "steps": [{"instruction": "a"}] * 101}, "steps"),
        ({"title": "t", "tags": ["bad tag"]}, "tags[0]"),
        ({"title": "t", "tags": [f"t{i}" for i in range(31)]}, "tags"),
        ({"title": "t", "source_paths": ["bad path with spaces"]}, "source_paths[0]"),
        ({"title": "t", "github_issues": ["not-an-issue"]}, "github_issues[0]"),
        ({"title": "t", "github_issues": ["https://evil.example/acme/app/issues/1"]}, "github_issues[0]"),
        ({"title": "t", "repositories": ["noslash"]}, "repositories[0]"),
        ({"title": "t", "estimated_minutes": -1}, "estimated_minutes"),
        ({"title": "t", "account_id": "acct_x"}, "account_id"),
        ({"title": "t\x00"}, "title"),
    ],
)
def test_validation(aws, payload, field):
    pid = create_project()
    status, body = qa("POST", "/cases", pid, body=payload)
    assert status == 422, body
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_list_filters_sort_and_cursor(aws):
    pid = create_project()
    a = create_case(pid, title="Alpha checkout", priority="low", tags=["pay"], feature="Checkout")
    b = create_case(pid, title="Beta login", priority="critical", test_type="smoke", description="Uses SSO")
    c = create_case(pid, title="Gamma", tags=["PAY", "x"])
    qa("POST", "/cases/{caseId}/archive", pid, params={"caseId": c["case_id"]})

    def ids(params):
        status, body = qa("GET", "/cases", pid, query=params)
        assert status == 200, body
        return [i["case_id"] for i in body["data"]["items"]]

    assert set(ids({})) == {a["case_id"], b["case_id"]}
    assert ids({"status": "archived"}) == [c["case_id"]]
    assert ids({"q": "sso"}) == [b["case_id"]]
    assert ids({"tag": "pay"}) == [a["case_id"]]
    assert ids({"tag": "pay", "status": "all", "sort": "title"}) == [a["case_id"], c["case_id"]]
    assert ids({"test_type": "smoke"}) == [b["case_id"]]
    assert ids({"priority": "low"}) == [a["case_id"]]
    assert ids({"feature": "checkout"}) == [a["case_id"]]
    assert ids({"sort": "priority"}) == [b["case_id"], a["case_id"]]
    status, body = qa("GET", "/cases", pid, query={"sort": "title", "limit": "1"})
    assert [i["case_id"] for i in body["data"]["items"]] == [a["case_id"]]
    cursor = body["pagination"]["next_cursor"]
    status, body = qa("GET", "/cases", pid, query={"sort": "title", "limit": "1", "cursor": cursor})
    assert [i["case_id"] for i in body["data"]["items"]] == [b["case_id"]]
    assert body["pagination"]["next_cursor"] is None
    # Tampered cursors are rejected.
    for bad in ("garbage", encode_cursor("off", 99999), encode_cursor("off", -1), encode_cursor("msg", 1)):
        status, body = qa("GET", "/cases", pid, query={"cursor": bad})
        assert status == 400 and body["error"]["code"] == "invalid_cursor"
    assert qa("GET", "/cases", pid, query={"sort": "nope"})[0] == 422


def test_archive_blocks_edits_and_is_audited(aws):
    pid = create_project()
    cid = create_case(pid)["case_id"]
    status, body = qa("POST", "/cases/{caseId}/archive", pid, params={"caseId": cid})
    assert status == 200 and body["data"]["status"] == "archived"
    status, body = patch_case(pid, cid, {"title": "x"})
    assert status == 409 and body["error"]["code"] == "case_archived"
    audit = dash("GET /v1/audit")[1]["data"]["items"]
    assert any(a["action"] == "qa.case_archived" for a in audit)


def test_import_json_with_partial_success(aws):
    pid = create_project()
    existing = create_case(pid, title="Old title")
    content = json.dumps(
        {
            "cases": [
                {"title": "Imported one", "steps": [{"instruction": "Do it"}], "tags": ["imp"]},
                {"title": ""},
                {"case_id": existing["case_id"], "title": "New title"},
                {"case_id": "tc_" + "0" * 26, "title": "Ghost"},
                "not an object",
                {"title": "Bad prio", "priority": "nope"},
            ]
        }
    )
    status, body = qa("POST", "/cases/import", pid, body={"format": "json", "content": content})
    assert status == 200, body
    result = body["data"]
    assert result["created"] == 1 and result["updated"] == 1 and result["skipped"] == 4
    assert {e["row"] for e in result["errors"]} == {2, 4, 5, 6}
    assert existing["case_id"] in result["case_ids"]
    updated = get_case(pid, existing["case_id"])[1]["data"]
    assert updated["title"] == "New title" and updated["current_version"] == 2
    audit = dash("GET /v1/audit")[1]["data"]["items"]
    assert any(a["action"] == "qa.cases_imported" for a in audit)


def test_import_rejects_bad_payloads(aws):
    pid = create_project()
    assert qa("POST", "/cases/import", pid, body={"format": "xml", "content": "x"})[0] == 422
    assert qa("POST", "/cases/import", pid, body={"format": "json", "content": "{nope"})[0] == 422
    too_many = json.dumps([{"title": f"c{i}"} for i in range(1001)])
    status, _body = qa("POST", "/cases/import", pid, body={"format": "json", "content": too_many})
    assert status == 422
    huge = "x" * (1_048_576 + 10)
    status, _body = qa("POST", "/cases/import", pid, body={"format": "json", "content": huge})
    assert status == 413


def test_import_csv(aws):
    pid = create_project()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["title", "steps", "tags", "priority", "estimated_minutes", "test_type", "unknown_col"])
    writer.writerow(["CSV case", "Open app => App opens\nClick go => Done", "a;b", "high", "7", "smoke", "zzz"])
    writer.writerow(["JSON steps", '[{"instruction": "One", "expected_result": "Ok"}, "Two"]', "", "", "", "", ""])
    writer.writerow(["", "", "", "", "", "", ""])
    writer.writerow(["Bad minutes", "", "", "", "abc", "", ""])
    writer.writerow(["'=SUM(A1)", "", "", "", "", "", ""])
    status, body = qa("POST", "/cases/import", pid, body={"format": "csv", "content": buffer.getvalue()})
    assert status == 200, body
    result = body["data"]
    assert result["created"] == 3 and result["skipped"] == 2, result
    assert {e["row"] for e in result["errors"]} == {3, 4}
    cases = {c["title"]: c for c in qa("GET", "/cases", pid)[1]["data"]["items"]}
    first = cases["CSV case"]
    assert first["steps"] == [
        {"index": 1, "instruction": "Open app", "expected_result": "App opens"},
        {"index": 2, "instruction": "Click go", "expected_result": "Done"},
    ]
    assert first["tags"] == ["a", "b"] and first["priority"] == "high" and first["estimated_minutes"] == 7
    assert [s["instruction"] for s in cases["JSON steps"]["steps"]] == ["One", "Two"]
    assert "=SUM(A1)" in cases  # escaped formula cell is unescaped on import (stored as plain text)


def test_export_json_and_csv_with_formula_escaping(aws):
    pid = create_project()
    create_case(pid, title='=HYPERLINK("http://evil")', tags=["t1"], description="+cmd")
    create_case(pid, title="Normal", steps=[{"instruction": "Line\nbreak", "expected_result": "ok"}])
    archived = create_case(pid, title="Archived one")
    qa("POST", "/cases/{caseId}/archive", pid, params={"caseId": archived["case_id"]})
    status, body = qa("GET", "/cases/export", pid, query={"format": "json"})
    assert status == 200, body
    data = body["data"]
    assert data["format"] == "json" and data["count"] == 2 and data["filename"].endswith(".json")
    exported = json.loads(data["content"])["cases"]
    assert {c["title"] for c in exported} == {'=HYPERLINK("http://evil")', "Normal"}
    status, body = qa("GET", "/cases/export", pid, query={"format": "csv"})
    data = body["data"]
    assert data["format"] == "csv" and data["count"] == 2
    rows = list(csv.DictReader(io.StringIO(data["content"])))
    titles = {r["title"] for r in rows}
    assert '\'=HYPERLINK("http://evil")' in titles
    evil = next(r for r in rows if r["title"].startswith("'="))
    assert evil["description"] == "'+cmd"
    for row in rows:
        for value in row.values():
            assert not value or value[0] not in "=+-@\t\r"
    normal = next(r for r in rows if r["title"] == "Normal")
    assert json.loads(normal["steps"]) == [{"instruction": "Line\nbreak", "expected_result": "ok"}]
    assert qa("GET", "/cases/export", pid, query={"format": "xlsx"})[0] == 400
    # Round trip: re-import the CSV export updates (no-op) the same cases.
    status, body = qa("POST", "/cases/import", pid, body={"format": "csv", "content": data["content"]})
    assert status == 200 and body["data"]["created"] == 0 and body["data"]["errors"] == [], body


def test_isolation(aws):
    pid = create_project()
    cid = create_case(pid)["case_id"]
    pid_b = create_project("user-b", "B project")
    assert get_case(pid, cid, "user-b")[0] == 404
    assert patch_case(pid, cid, {"title": "hijack"}, "user-b")[0] == 404
    assert qa("GET", "/cases", pid, "user-b")[0] == 404
    assert qa("GET", "/cases/{caseId}/versions", pid, "user-b", params={"caseId": cid})[0] == 404
    assert qa("POST", "/cases/{caseId}/archive", pid, "user-b", params={"caseId": cid})[0] == 404
    assert qa("GET", "/cases/export", pid, "user-b")[0] == 404
    # Case ids from account A are unknown in B's own project.
    assert get_case(pid_b, cid, "user-b")[0] == 404
    content = json.dumps([{"case_id": cid, "title": "steal"}])
    status, body = qa("POST", "/cases/import", pid_b, "user-b", body={"format": "json", "content": content})
    assert status == 200 and body["data"]["updated"] == 0 and body["data"]["errors"]
    assert get_case(pid, cid)[1]["data"]["title"] == "Login works"
    assert get_case(pid, "tc_bad")[0] == 404
