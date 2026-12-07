"""Dashboard routes for automated QA reports, including account isolation."""

import time

import pytest
from qa_report_helpers import process_qa, report, setup_tenant, submit

from backend_helpers import dash

BASE = "/v1/qa/projects/{projectId}/automated"


@pytest.fixture
def tenant(aws):
    return setup_tenant()


def send(tenant, aws, **fields):
    time.sleep(0.002)  # report ids are time-ordered at millisecond resolution
    status, data, _ = submit(tenant["key"], report(**fields))
    assert status == 202, data
    assert process_qa(aws) == {"batchItemFailures": []}
    return data["report_id"]


def get(route, tenant, sub=None, query=None, **path):
    return dash(
        f"GET {BASE}{route}",
        sub or tenant["sub"],
        path_params={"projectId": tenant["project_id"], **path},
        query=query,
    )


def test_list_newest_first_with_filters_and_pagination(aws, tenant):
    first = send(tenant, aws, suite="unit", branch="main", environment="dev")
    second = send(tenant, aws, suite="e2e", branch="main", results=[{"name": "a", "status": "passed"}])
    third = send(tenant, aws, suite="unit", branch="feature/x", commit_sha="abcdef1")
    status, body = get("/reports", tenant)
    assert status == 200 and [r["report_id"] for r in body["data"]["items"]] == [third, second, first]
    assert get("/reports", tenant, query={"suite": "unit"})[1]["data"]["items"][0]["report_id"] == third
    assert [r["report_id"] for r in get("/reports", tenant, query={"outcome": "passed"})[1]["data"]["items"]] == [
        second
    ]
    assert [r["report_id"] for r in get("/reports", tenant, query={"environment": "dev"})[1]["data"]["items"]] == [
        first
    ]
    assert [r["report_id"] for r in get("/reports", tenant, query={"commit_sha": "abcdef1"})[1]["data"]["items"]] == [
        third
    ]
    # Pagination
    status, page1 = get("/reports", tenant, query={"limit": "2"})
    cursor = page1["pagination"]["next_cursor"]
    assert len(page1["data"]["items"]) == 2 and cursor
    status, page2 = get("/reports", tenant, query={"limit": "2", "cursor": cursor})
    assert [r["report_id"] for r in page2["data"]["items"]] == [first] and page2["pagination"]["next_cursor"] is None
    assert get("/reports", tenant, query={"outcome": "green"})[0] == 400
    assert get("/reports", tenant, query={"cursor": "garbage"})[0] == 400


def test_detail_and_results(aws, tenant):
    rid = send(tenant, aws)
    status, body = get("/reports/{reportId}", tenant, reportId=rid)
    assert status == 200 and body["data"]["suites"][0]["totals"]["failed"] == 1
    status, body = get("/reports/{reportId}/results", tenant, reportId=rid, query={"status": "failed"})
    assert status == 200
    [failed] = body["data"]["items"]
    assert failed == {"index": 1, "suite": "unit", "name": "test_b", "status": "failed", "message": "assert False"}
    status, body = get("/reports/{reportId}/results", tenant, reportId=rid, query={"limit": "1"})
    assert len(body["data"]["items"]) == 1 and body["pagination"]["next_cursor"]
    nxt = get("/reports/{reportId}/results", tenant, reportId=rid, query={"cursor": body["pagination"]["next_cursor"]})[
        1
    ]
    assert [r["index"] for r in nxt["data"]["items"]] == [1, 2]
    assert get("/reports/{reportId}/results", tenant, reportId=rid, query={"status": "bogus"})[0] == 400
    assert get("/reports/{reportId}", tenant, reportId="aqr_" + "0" * 26)[0] == 404
    assert get("/reports/{reportId}", tenant, reportId="not-an-id")[0] == 404


def test_summary_groups_by_suite_and_branch_with_trend(aws, tenant):
    send(tenant, aws, suite="unit", branch="main")
    newest = send(tenant, aws, suite="unit", branch="main", results=[{"name": "a", "status": "passed"}])
    send(tenant, aws, suite="unit", branch="dev")
    status, body = get("/summary", tenant)
    assert status == 200
    entries = {(e["suite"], e.get("branch")): e for e in body["data"]["items"]}
    main = entries[("unit", "main")]
    assert main["latest"]["report_id"] == newest and [t["outcome"] for t in main["trend"]] == ["passed", "failed"]
    assert len(entries) == 2
    status, body = get("/summary", tenant, query={"branch": "dev"})
    assert [e["branch"] for e in body["data"]["items"]] == ["dev"]


def test_account_isolation(aws, tenant):
    rid = send(tenant, aws)
    setup_tenant("user-b", "b@example.com")
    for route, extra in (
        ("/reports", {}),
        ("/reports/{reportId}", {"reportId": rid}),
        ("/reports/{reportId}/results", {"reportId": rid}),
        ("/summary", {}),
    ):
        status, _ = get(route, tenant, sub="user-b", **extra)
        assert status == 404, route
