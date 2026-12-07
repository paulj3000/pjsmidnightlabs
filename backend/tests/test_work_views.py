"""Task Manager saved views: create/list/delete, validation, limit and isolation."""

from __future__ import annotations

import pytest
from work_helpers import create_project, work

from work import views
from work.common import new_id


def create(pid, sub="user-a", **body):
    payload = {"name": "My blocked tasks", "filters": {"status": "blocked"}, **body}
    return work("POST", "/task-views", pid, sub, body=payload)


def test_create_list_delete(aws):
    pid = create_project()
    status, body = create(pid, sort="-priority", layout="board", filters={"status": "blocked", "blocked": True})
    assert status == 201, body
    view = body["data"]
    assert view["view_id"].startswith("tvw_") and view["layout"] == "board" and view["sort"] == "-priority"
    assert view["filters"] == {"status": "blocked", "blocked": "true"}
    create(pid, name="Agent work", filters={"assigned_agent_id": "agt_" + "a" * 32})
    status, body = work("GET", "/task-views", pid)
    assert status == 200 and [v["name"] for v in body["data"]["items"]] == ["Agent work", "My blocked tasks"]
    status, body = work("DELETE", "/task-views/{viewId}", pid, params={"viewId": view["view_id"]})
    assert status == 200 and body["data"] == {"deleted": True}
    assert [v["name"] for v in work("GET", "/task-views", pid)[1]["data"]["items"]] == ["Agent work"]
    assert work("DELETE", "/task-views/{viewId}", pid, params={"viewId": view["view_id"]})[0] == 404
    assert work("DELETE", "/task-views/{viewId}", pid, params={"viewId": "junk"})[0] == 404


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"name": ""}, "name"),
        ({"filters": {"owner": "x"}}, "filters.owner"),
        ({"filters": {"status": ["a"]}}, "filters.status"),
        ({"filters": "status=blocked"}, "filters"),
        ({"sort": "title"}, "sort"),
        ({"layout": "gantt"}, "layout"),
        ({"columns": []}, "columns"),
    ],
)
def test_validation(aws, body, field):
    pid = create_project()
    status, resp = create(pid, **body)
    assert status == 422, resp
    assert field in [d["field"] for d in resp["error"]["details"]]


def test_view_limit(aws, monkeypatch):
    monkeypatch.setattr(views, "MAX_VIEWS", 2)
    pid = create_project()
    assert create(pid)[0] == 201 and create(pid)[0] == 201
    status, body = create(pid)
    assert status == 409 and body["error"]["code"] == "view_limit_reached"


def test_cross_account_isolation(aws):
    pid = create_project()
    view_id = create(pid)[1]["data"]["view_id"]
    create_project("user-b", name="B")
    assert work("GET", "/task-views", pid, "user-b")[0] == 404
    assert create(pid, "user-b")[0] == 404
    assert work("DELETE", "/task-views/{viewId}", pid, "user-b", params={"viewId": view_id})[0] == 404
    assert work("DELETE", "/task-views/{viewId}", pid, params={"viewId": new_id("view")})[0] == 404
    assert len(work("GET", "/task-views", pid)[1]["data"]["items"]) == 1
